"""Local web demo server for the multi-concept LangGraph orchestrator.

Runs the deterministic orchestrator (Send fan-out -> per-concept chain ->
human interrupt) with real agents configured in .env. A mock fallback is
available via WEB_DEMO_MOCK=1 for offline use.

Run:  python web_demo.py
Open: http://localhost:8000
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

WEB_DIR = ROOT / "web"
USE_MOCK = os.environ.get("WEB_DEMO_MOCK", "").strip().lower() in {"1", "true", "yes"}

# Multi-concept orchestrator sessions: thread_id -> compiled graph
_ORCHESTRATOR_GRAPHS: dict[str, Any] = {}

# New sequential flow sessions: thread_id -> {graph, store, manifest, config}
_NEW_FLOW_SESSIONS: dict[str, dict[str, Any]] = {}
NEW_FLOW_ARTIFACT_DIR = ROOT / "web_newflow_artifacts"


def _newflow_mock_overrides(store, manifest: str, idea_budget: int):
    from concept_platform.agents import MockProvider, ProviderResponse
    from concept_platform.concept_briefing import (
        DESCRIPTION_AGENT_ID,
        IDEA_AGENT_ID,
        ConceptDescription,
        DescriptionInput,
        IdeaInput,
        IdeaProposal,
        DescriptionService,
        IdeaService,
        make_description_confirmation_node,
        make_description_node,
        make_idea_node,
        make_idea_selection_node,
    )
    from concept_platform.layer_agents import create_layer_agent_node
    from concept_platform.rule_checks import (
        ConflictCheckService,
        ConflictRuleEngine,
        make_conflict_check_node,
    )
    from demo_fixtures import (
        DOMAINS,
        StubRAG,
        base_proposal,
        description_payload,
        domain_output,
        executor,
        one_idea,
        router_output,
    )

    project_id = "web-project"
    concept_id = "web-concept"

    def scoped(payload: dict[str, Any]) -> dict[str, Any]:
        value = dict(payload)
        value.update(
            project_id=project_id,
            concept_id=concept_id,
            concept_version="brief-v1",
            context_manifest_hash=manifest,
        )
        return value

    class FiveIdeaAdapter:
        async def complete(self, request):
            payload = {
                **base_proposal(),
                "description_ref": request.task_input["description_ref"],
                "description_version": request.task_input["description_version"],
                "ideas": [one_idea(f"idea-{i + 1}") for i in range(idea_budget)],
            }
            for key in ("project_id", "concept_id", "concept_version", "context_manifest_hash"):
                payload[key] = request.task_context[key]
            return ProviderResponse(structured_output=payload, model_version="mock-v1")

    description_service = DescriptionService(
        executor=executor(
            DESCRIPTION_AGENT_ID, "description-v1", DescriptionInput,
            ConceptDescription, scoped(description_payload()),
        ),
        artifact_store=store, rag=StubRAG(manifest, "web-project"),
        agent_id=DESCRIPTION_AGENT_ID, agent_version="description-v1",
    )
    idea_service = IdeaService(
        executor=executor(
            IDEA_AGENT_ID, "idea-v1", IdeaInput, IdeaProposal,
            adapter=FiveIdeaAdapter(),
        ),
        artifact_store=store,
        agent_id=IDEA_AGENT_ID, agent_version="idea-v1",
        idea_budget=idea_budget,
    )
    # Wave order: body+ee, cabin, powertrain, chassis, adas. The router is not
    # called again on regeneration; body and chassis are re-run in that order.
    wave_order = ("body", "ee", "cabin", "powertrain", "chassis", "adas")
    responses = [ProviderResponse(structured_output=scoped(router_output()), model_version="mock-v1")]
    responses.extend(
        ProviderResponse(
            structured_output=scoped(domain_output(domain)), model_version="mock-v1"
        )
        for domain in wave_order
    )
    responses.append(
        ProviderResponse(
            structured_output=scoped(domain_output("body", 2900)), model_version="mock-v1"
        )
    )
    responses.append(
        ProviderResponse(
            structured_output=scoped(domain_output("chassis", 2900)), model_version="mock-v1"
        )
    )
    return {
        "description_agent": make_description_node(description_service),
        "description_confirmation": make_description_confirmation_node(description_service),
        "idea_agent": make_idea_node(idea_service),
        "idea_selection": make_idea_selection_node(idea_service),
        "layer_agent": create_layer_agent_node(
            adapter=MockProvider(responses), model_version="mock-v1"
        ),
        "conflict_check": make_conflict_check_node(
            ConflictCheckService(engine=ConflictRuleEngine.from_file(), artifact_store=store)
        ),
    }


def _build_newflow_graph(store, manifest: str, idea_budget: int):
    from langgraph.checkpoint.memory import InMemorySaver
    from concept_platform.graph import build_graph

    if USE_MOCK:
        overrides = _newflow_mock_overrides(store, manifest, idea_budget)
    else:
        from concept_platform.real_flow import build_real_overrides

        overrides = build_real_overrides(
            artifact_store=store,
            context_manifest_hash=manifest,
            project_id="web-project",
            idea_budget=idea_budget,
        )
    return build_graph(checkpointer=InMemorySaver(), node_overrides=overrides)


async def _newflow_payload(result: dict[str, Any], session: dict[str, Any]) -> dict[str, Any]:
    store = session["store"]
    coverage = result.get("coverage") or {}

    async def load(ref: str | None) -> dict[str, Any] | None:
        if not ref:
            return None
        try:
            return await store.get_json(ref)
        except Exception:
            return None

    description = await load(coverage.get("description_ref"))
    ideas = []
    for ref in coverage.get("idea_refs") or ():
        loaded = await load(ref)
        if loaded:
            ideas.append(loaded)
    conflict = await load(coverage.get("conflict_report_ref"))
    conflict_report = conflict.get("report") if conflict else None
    unknown_evaluations = [
        item
        for item in (conflict_report or {}).get("evaluations", ())
        if item.get("decision") == "UNKNOWN"
    ]
    missing_all = sorted({
        name
        for item in unknown_evaluations
        for name in item.get("missing_inputs") or ()
    })
    missing_by_domain: dict[str, int] = {}
    for name in missing_all:
        prefix = name.partition(".")[0]
        missing_by_domain[prefix] = missing_by_domain.get(prefix, 0) + 1

    from concept_platform.rule_checks import core_rule_inputs_by_domain

    required_subjects = {
        name for names in core_rule_inputs_by_domain().values() for name in names
    }
    claimed_values = set((conflict_report or {}).get("evaluated_claims") or {})
    layer_trace = coverage.get("layer_agent_trace") or {}
    claims_read = sum(
        len((tool_result.get("assessment") or {}).get("claims") or ())
        for tool_result in (layer_trace.get("tool_results") or {}).values()
        if isinstance(tool_result, dict)
    )
    interrupts = result.get("__interrupt__") or ()
    interrupt_value = interrupts[0].value if interrupts else None
    return {
        "mode": "mock" if USE_MOCK else "real",
        "thread_id": session["thread_id"],
        "kind": interrupt_value.get("kind") if interrupt_value else None,
        "options": (
            [{"idea_ref": item["idea_ref"], "idea_id": item["idea_id"], "title": item["title"]}
             for item in interrupt_value.get("ideas", ())]
            if interrupt_value and interrupt_value.get("kind") == "idea_selection"
            else []
        ),
        "node_status": {
            key: value.value if hasattr(value, "value") else str(value)
            for key, value in (result.get("node_status") or {}).items()
        },
        "description": description.get("document") if description else None,
        "description_ref": coverage.get("description_ref"),
        "ideas": [item.get("idea") for item in ideas if item],
        "selected_idea": coverage.get("selected_idea"),
        "layer_trace": coverage.get("layer_agent_trace") or {},
        "conflict": (
            {
                "decision": conflict_report.get("decision"),
                "round": conflict.get("round"),
                "summary": conflict_report.get("summary"),
                "next_actions": conflict_report.get("next_actions"),
                "affected_domains": conflict_report.get("affected_domains"),
                "unaffected_domains": conflict_report.get("unaffected_domains"),
                "conflicts": conflict_report.get("conflicts"),
                "material_evaluations": [
                    item for item in conflict_report.get("evaluations", ())
                    if item.get("decision") != "UNKNOWN"
                ],
                "unknown_count": (conflict_report.get("summary") or {}).get(
                    "UNKNOWN", len(unknown_evaluations)
                ),
                "claims_read": claims_read,
                "rule_inputs_required": len(required_subjects),
                "rule_inputs_hit": len(required_subjects & claimed_values),
                "missing_inputs": missing_all[:8],
                "missing_by_domain": missing_by_domain,
                "sample_unknowns": [
                    {
                        "rule_id": item.get("rule_id"),
                        "title": item.get("title") or item.get("subject"),
                        "reason": item.get("reason"),
                        "missing_inputs": list(item.get("missing_inputs") or ())[:3],
                    }
                    for item in unknown_evaluations[:6]
                ],
            }
            if conflict_report
            else None
        ),
        "artifact_dir": str(NEW_FLOW_ARTIFACT_DIR),
        "error": coverage.get("description_error") or coverage.get("idea_error"),
    }


def _handle_newflow(self, path: str) -> None:
    from langgraph.types import Command

    try:
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length) or b"{}")
        if path == "/api/newflow/start":
            text = str(payload.get("text") or "").strip()
            if not text:
                self._send_json(400, {"error": "text is required"})
                return
            budget = max(2, min(8, int(payload.get("idea_budget", 5))))
            thread_id = f"newflow-{int(time.time() * 1000)}"
            manifest = f"sha256:web-{thread_id}"
            from concept_platform.artifacts import LocalArtifactStore

            store = LocalArtifactStore(NEW_FLOW_ARTIFACT_DIR)
            graph = _build_newflow_graph(store, manifest, budget)
            config = {"configurable": {"thread_id": thread_id}}
            session = {
                "graph": graph, "store": store, "config": config, "thread_id": thread_id
            }
            _NEW_FLOW_SESSIONS[thread_id] = session
            from concept_platform.state import RunState

            initial: RunState = {
                "run_id": thread_id,
                "brief_version": "brief-v1",
                "context_manifest_hash": manifest,
                "node_status": {},
                "coverage": {
                    "project_id": "web-project",
                    "concept_id": "web-concept",
                    "user_input": text,
                    "vehicle_class": "suv",
                    "variant": "progressive",
                },
                "result_ids": [],
                "approval_version": None,
                "pending_writes": [],
            }
            result = asyncio.run(graph.ainvoke(initial, config))
            self._send_json(200, asyncio.run(_newflow_payload(result, session)))
            return

        thread_id = str(payload.get("thread_id") or "")
        session = _NEW_FLOW_SESSIONS.get(thread_id)
        if session is None:
            self._send_json(404, {"error": "Unknown thread_id"})
            return
        resume = payload.get("resume")
        if not isinstance(resume, dict):
            self._send_json(400, {"error": "resume object is required"})
            return
        result = asyncio.run(
            session["graph"].ainvoke(Command(resume=resume), session["config"])
        )
        self._send_json(200, asyncio.run(_newflow_payload(result, session)))
    except Exception as exc:
        import traceback

        traceback.print_exc()
        self._send_json(500, {"error": f"{type(exc).__name__}: {exc}"[:600]})


def _wrap_studio_agent(node, node_key: str, base: dict[str, Any], coverage_fn):
    """Adapt a studio node to the orchestrator contract: read state, write state."""
    async def run(state):
        patch = await node({
            "run_id": base["run_id"],
            "brief_version": state["brief_version"],
            "context_manifest_hash": state["context_manifest_hash"],
            "node_status": {},
            "coverage": coverage_fn(state),
            "result_ids": [], "approval_version": None, "pending_writes": [],
        })
        return {
            "status": patch["node_status"][node_key],
            "result_ids": patch.get("result_ids", []),
            "coverage": patch.get("coverage", {}),
        }
    return run


def _build_orchestrator():
    """Build the 5-concept orchestrator with real agents, or mocks for offline use."""
    from langgraph.checkpoint.memory import InMemorySaver
    from concept_platform.concept_orchestrator import build_concept_orchestrator
    from concept_platform.state import NodeStatus

    if USE_MOCK:
        def agent(name):
            async def run(state):
                return {"status": NodeStatus.SUPPORTED,
                        "result_ids": [f"mock:{name}:{state['concept_id']}"]}
            return run

        layer, prop, reality = (agent("layer"), agent("property"), agent("reality"))
        conflict = agent("conflict")
    else:
        from concept_platform.artifacts import LocalArtifactStore
        from concept_platform.runtime_config import _layer_adapter, _property_adapter
        from concept_platform.layer_agents import create_layer_agent_node
        from concept_platform.property_agent import create_property_agent_node
        from concept_platform.demo_reality import build_demo_reality_check_node
        from concept_platform.rule_checks import (
            ConflictCheckService,
            ConflictRuleEngine,
            make_conflict_check_node,
        )

        base = _default_state()
        layer_node = create_layer_agent_node(
            adapter=_layer_adapter(), claim_contract_repair=True
        )
        prop_node = create_property_agent_node(adapter=_property_adapter(), property_id="mass")
        reality_node = build_demo_reality_check_node()
        conflict_node = make_conflict_check_node(
            ConflictCheckService(
                engine=ConflictRuleEngine.from_file(),
                artifact_store=LocalArtifactStore(ROOT / "web_demo_artifacts"),
            )
        )

        layer = _wrap_studio_agent(
            layer_node, "layer_agent", base,
            lambda state: {
                **dict(state.get("coverage") or {}),
                "selected_concept": state["text"],
                "errors": [],
            },
        )
        # Conflict and property read prior stage output from state.coverage.
        conflict = _wrap_studio_agent(
            conflict_node, "conflict_check", base,
            lambda state: dict(state.get("coverage") or {}),
        )
        prop = _wrap_studio_agent(
            prop_node, "property_agent", base,
            lambda state: dict(state.get("coverage") or {}),
        )
        reality = _wrap_studio_agent(reality_node, "reality_check", base, lambda state: {})

    return build_concept_orchestrator(
        layer_agent=layer, property_agent=prop, reality_agent=reality,
        conflict_agent=conflict,
        checkpointer=InMemorySaver(),
    )


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if hasattr(value, "value") and hasattr(value, "__str__") and type(value).__module__ != "builtins":
        return value.value if isinstance(getattr(value, "value"), str) else str(value)
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _default_state() -> dict[str, Any]:
    """Load the demo state only to reuse its run_id when adapting studio nodes."""
    state = json.loads((ROOT / "studio_input.json").read_text(encoding="utf-8"))
    state.setdefault("run_id", "orch-run")
    return state


class DemoHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[web-demo] {self.address_string()} - {fmt % args}")

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status: int, payload: Any) -> None:
        self._send(
            status,
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            "application/json; charset=utf-8",
        )

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._send(200, (WEB_DIR / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif path == "/new_flow":
            self._send(200, (WEB_DIR / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/llm-check":
            self._handle_llm_check()
        elif path == "/api/orchestrator/info":
            self._send_json(200, {
                "mock": USE_MOCK,
                "node_order": [
                    "layer_agent",
                    "conflict_check",
                    "property_agent",
                    "reality_check",
                ],
                "selection": "post_evaluation_human_gate",
                "capabilities": [
                    "Send fan-out",
                    "reducer aggregation",
                    "targeted conflict regeneration",
                    "checkpoint",
                    "interrupt",
                ],
            })
        else:
            self._send_json(404, {"error": "not found"})

    def _handle_llm_check(self) -> None:
        """Make one minimal real LLM call to verify the API configured in .env."""
        if USE_MOCK:
            self._send_json(200, {
                "ok": True, "mock": True,
                "model": "mock", "message": "Mock 模式：未调用真实 API。",
            })
            return
        try:
            from concept_platform.runtime_config import API_KEY, BASE_URL, LAYER_MODEL_ID
            from concept_platform.layer_agents import HttpProviderAdapter
            from concept_platform.agents import ProviderRequest

            adapter = HttpProviderAdapter(
                api_key=API_KEY, base_url=BASE_URL,
                model_id=LAYER_MODEL_ID, model_version="connectivity-check",
            )
            request = ProviderRequest(
                provider_id="web-demo", model_id=LAYER_MODEL_ID, model_version="connectivity-check",
                agent_id="connectivity-check", agent_version="1", prompt_template_version="1",
                system_instruction='只输出一个 JSON 对象：{"status":"ok"}。不要输出其他内容。',
                task_input={"check": "connectivity"}, task_context={},
                output_schema={"type": "object", "properties": {"status": {"type": "string"}}},
                tool_allowlist=(), token_budget=512,
            )
            async def call_with_retry(attempts: int = 3):
                last = None
                for _ in range(attempts):
                    try:
                        return await adapter.complete(request)
                    except Exception as exc:
                        last = exc
                raise last  # type: ignore[misc]

            start = time.monotonic()
            response = asyncio.run(call_with_retry())
            elapsed = round(time.monotonic() - start, 2)
            self._send_json(200, {
                "ok": True, "mock": False, "model": LAYER_MODEL_ID,
                "base_url": BASE_URL, "elapsed_sec": elapsed,
                "response": response.structured_output,
                "message": "真实 LLM 连接正常。",
            })
        except Exception as exc:
            self._send_json(200, {
                "ok": False, "mock": False,
                "error": f"{type(exc).__name__}: {exc}"[:300],
                "message": "真实 LLM 连接失败，请检查 .env 中的 API 凭据与网络。",
            })

    def _handle_orchestrate(self, path: str) -> None:
        from langgraph.types import Command
        from concept_platform.concept_orchestrator import initial_state

        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length) or b"{}")

            if path == "/api/orchestrate":
                concepts = [str(c).strip() for c in payload.get("concepts", []) if str(c).strip()]
                if not concepts[:1] or len(concepts) > 10:
                    self._send_json(400, {"error": "Provide 1-10 concepts"})
                    return
                thread_id = f"orch-{int(time.time() * 1000)}"
                graph = _build_orchestrator()
                _ORCHESTRATOR_GRAPHS[thread_id] = graph
                state = initial_state(
                    run_id=f"orch-run-{thread_id}",
                    brief_version="brief-v1",
                    context_manifest_hash="sha256:demo",
                    concepts=concepts,
                )
                start = time.monotonic()
                result = asyncio.run(graph.ainvoke(state, {"configurable": {"thread_id": thread_id}}))
                elapsed = round(time.monotonic() - start, 1)
                interrupt_value = result.get("__interrupt__", [None])[0]
                portfolio = _jsonable(result.get("concept_portfolio", {}))
                self._send_json(200, {
                    "thread_id": thread_id,
                    "mode": "mock" if USE_MOCK else "real",
                    "elapsed_sec": elapsed,
                    "portfolio": portfolio,
                    "options": interrupt_value.value["options"] if interrupt_value else [],
                    "kind": interrupt_value.value["kind"] if interrupt_value else None,
                })
                return

            thread_id = str(payload.get("thread_id") or "")
            concept_id = str(payload.get("concept_id") or "")
            graph = _ORCHESTRATOR_GRAPHS.get(thread_id)
            if graph is None:
                self._send_json(404, {"error": "Unknown thread_id"})
                return
            if not concept_id:
                self._send_json(400, {"error": "concept_id is required"})
                return
            result = asyncio.run(graph.ainvoke(
                Command(resume={"concept_id": concept_id, "action": "select"}),
                {"configurable": {"thread_id": thread_id}},
            ))
            self._send_json(200, {
                "selection": _jsonable(result.get("selection", {})),
                "portfolio": _jsonable(result.get("concept_portfolio", {})),
            })
        except Exception as exc:
            self._send_json(500, {"error": f"{type(exc).__name__}: {exc}"})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path in ("/api/orchestrate", "/api/orchestrate/select"):
            self._handle_orchestrate(path)
            return
        if path in ("/api/newflow/start", "/api/newflow/resume"):
            _handle_newflow(self, path)
            return
        self._send_json(404, {"error": "not found"})


def main() -> None:
    port = int(os.environ.get("WEB_DEMO_PORT", "8000"))
    mode = "MOCK" if USE_MOCK else "REAL (LLM via .env)"
    server = ThreadingHTTPServer(("0.0.0.0", port), DemoHandler)
    print(f"Web demo [{mode}] ready at http://localhost:{port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
