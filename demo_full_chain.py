"""Full-chain demo: description -> ideas -> Layer Router -> domain agents -> conflict.

Run: python demo_full_chain.py

Requires DEDICATED_API_KEY / DEDICATED_BASE_URL in .env. Writes a complete
JSON trace to full_chain_demo.log without printing the API key.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from concept_platform.agents import (
    AgentDefinition,
    AgentExecutor,
    AgentRegistry,
    ProviderAdapter,
    ProviderRegistry,
    ProviderResponse,
)
from concept_platform.artifacts import LocalArtifactStore
from concept_platform.concept_briefing import (
    DESCRIPTION_AGENT_ID,
    DESCRIPTION_AGENT_VERSION,
    IDEA_AGENT_ID,
    IDEA_AGENT_VERSION,
    ConceptDescription,
    DescriptionInput,
    DescriptionService,
    IdeaInput,
    IdeaProposal,
    IdeaService,
    _idea_brief,
)
from concept_platform.layer_agents import (
    HttpProviderAdapter,
    RAGHit,
    create_layer_agent_node,
)
from concept_platform.rule_checks import (
    ConflictCheckService,
    ConflictRuleEngine,
    make_conflict_check_node,
)
from concept_platform.runtime_config import API_KEY, BASE_URL, LAYER_MODEL_ID
from concept_platform.state import NodeStatus, RunState

MODEL_VERSION = "layer-model-v1"
PROVIDER_ID = "deepseek"
RUN_ID = "run-full-chain"
MANIFEST = "sha256:demo"

CONCEPT = (
    "概念A：轻量城市通勤舱面向一线城市高频短途出行，强调短前后悬与长轴距带来的空间感受，"
    "外观以低风阻水滴形轮廓、隐藏式门把手和主动进气格栅形成简洁气质。车身结构侧重钢铝混合与可维修性，"
    "座舱采用二加一布局并保留少量物理按键以保证盲操作安全。动力与热管理围绕城市通勤的快充便利性和"
    "冬季续航稳定性展开；底盘需在城市低速工况下优化滤振与转向响应并保留机械冗余。"
    "工程上需在轻量化、风阻、碰撞安全、底盘舒适性与成本之间给出文字性权衡建议，"
    "关键结论应来自冻结概念或检索证据，不得凭空设定数值目标。"
)

HITS = (
    RAGHit(
        "ev-body-01",
        "demo-project",
        "v1",
        "sha256:demo",
        "低风阻轮廓与轻量化骨架的权衡：优先保证碰撞传力通道与可维修性。",
        domain="body",
    ),
    RAGHit(
        "ev-chassis-01",
        "demo-project",
        "v1",
        "sha256:demo",
        "城市工况底盘建议：强调低速滤振与转向响应，保留机械冗余。",
        domain="chassis",
    ),
)

DESCRIPTION_INSTRUCTION = """你是整车概念阶段的详细描述 Agent。
目标：把用户的一句话概念扩展为一份可被下游领域 Agent 使用的完整概念描述文档。
硬性要求：
1. 只输出一个 JSON 对象，字段严格服从 schema，不要附加解释文字。
2. project_id、concept_id、concept_version、context_manifest_hash 必须逐字复制 task_context。
3. 没有冻结证据时 status 使用 assumption；status 只能取 supported、assumption、unknown、blocked（小写）；
   evidence_class 只能取 VERIFIED、INFERRED、ASSUMED、UNKNOWN；
   evidence_refs、model_refs、assumptions、risks、questions 可以为空数组。
4. 不得编造实测值、法规值或竞品数据；无来源的数值只能以方向性区间描述，并标 evidence_class=ASSUMED。
5. architecture_decisions 至少 2 条；每条 choice/rationale/tradeoff 写清工程后果，rejected_alternatives 至少 1 条。
6. vehicle_level_targets 至少 3 条；target_text 必须同时说明指标、工况与单位口径，baseline 写“冻结概念”或“待确认”。
7. domain_briefs 至少 3 条，domain_id 只能取 body、chassis、energy、interior、drive、ee、thermal、adas；
   scope、required_decisions、interfaces、constraints 必须具体到本领域对象，不得空泛。
8. validation_plan 至少 1 条，说明后续需要什么仿真、试验或冻结数据来关闭假设。
9. 所有字符串长度必须满足 schema 的 minLength；不要输出 schema 之外的字段。
"""

IDEA_INSTRUCTION = """你是概念阶段的创意方案 Agent。
目标：基于已冻结的详细描述，生成 task_input.idea_budget 个彼此可区分、可独立选择的整车概念方向。
硬性要求：
1. 只输出一个 JSON 对象，字段严格服从 schema。
2. project_id、concept_id、concept_version、context_manifest_hash 逐字复制 task_context；
   description_ref 与 description_version 逐字复制 task_input。
3. 没有冻结证据时 status 使用 assumption；status 只能取 supported、assumption、unknown、blocked（小写）；
   evidence_class 只能取 VERIFIED、INFERRED、ASSUMED、UNKNOWN；evidence_refs、model_refs 保持空数组。
4. 每个 idea 的 detailed_description 至少 200 字，必须写清布置、结构、动力/热管理、座舱与底盘之间的选择；
   design_principle、benefits、tradeoffs、risks、validation_items 都要具体，不得只写口号。
5. 每个 idea 至少 2 条 architecture_decisions，每条包含 choice、rationale、tradeoff、rejected_alternatives。
6. 每个 idea 至少 3 条 domain_focus，domain_id 只能取 body、chassis、energy、interior、drive、ee、thermal、adas。
7. 每个 idea 至少 2 条 target_deltas；无来源时写方向性目标并标 evidence_class=ASSUMED；
   target_text 说明指标、工况与单位口径，baseline 写“冻结概念”或“待确认”。
8. 不同 idea 必须在核心工程取向上明显不同，不能只是同一方案换标题。
9. 所有字符串长度必须满足 schema 的 minLength；不要输出 schema 之外的字段。
"""


class DemoRAG:
    def __init__(self, events: list[dict[str, Any]]) -> None:
        self.events = events

    def retrieve(
        self, query: str, *, top_k: int = 5, domain: str | None = None
    ) -> tuple[RAGHit, ...]:
        hits = tuple(hit for hit in HITS if domain is None or hit.domain == domain)[:top_k]
        self.events.append(
            {
                "stage": "rag",
                "domain": domain or "all",
                "hits": [hit.evidence_id for hit in hits],
            }
        )
        return hits


class TracingAdapter:
    def __init__(self, inner: ProviderAdapter, events: list[dict[str, Any]]) -> None:
        self.inner = inner
        self.events = events

    async def complete(self, request):
        print(f"[llm] {request.agent_id} ...", flush=True)
        started = time.monotonic()
        try:
            response = await self.inner.complete(request)
        except Exception as exc:
            elapsed = time.monotonic() - started
            print(f"[llm] {request.agent_id} FAILED in {elapsed:.1f}s: {exc}", flush=True)
            self.events.append(
                {
                    "stage": "model_error",
                    "agent_id": request.agent_id,
                    "elapsed_seconds": round(elapsed, 1),
                    "error": str(exc),
                }
            )
            raise
        elapsed = time.monotonic() - started
        print(f"[llm] {request.agent_id} done in {elapsed:.1f}s", flush=True)
        self.events.append(
            {
                "stage": "model_output",
                "agent_id": request.agent_id,
                "elapsed_seconds": round(elapsed, 1),
                "structured_output": response.structured_output,
            }
        )
        return response


def _front_executor(adapter: ProviderAdapter) -> AgentExecutor:
    agents = AgentRegistry()
    agents.register(
        AgentDefinition(
            agent_id=DESCRIPTION_AGENT_ID,
            version=DESCRIPTION_AGENT_VERSION,
            input_schema=DescriptionInput,
            output_schema=ConceptDescription,
            prompt_template_version="description-prompt-v1",
            system_instruction=DESCRIPTION_INSTRUCTION,
            provider_id=PROVIDER_ID,
            model_id=LAYER_MODEL_ID,
            model_version=MODEL_VERSION,
            context_scope=frozenset({"brief", "description", "idea"}),
            token_budget=8000,
            timeout_seconds=180,
        )
    )
    agents.register(
        AgentDefinition(
            agent_id=IDEA_AGENT_ID,
            version=IDEA_AGENT_VERSION,
            input_schema=IdeaInput,
            output_schema=IdeaProposal,
            prompt_template_version="idea-prompt-v1",
            system_instruction=IDEA_INSTRUCTION,
            provider_id=PROVIDER_ID,
            model_id=LAYER_MODEL_ID,
            model_version=MODEL_VERSION,
            context_scope=frozenset({"brief", "description", "idea"}),
            token_budget=8000,
            timeout_seconds=180,
        )
    )
    providers = ProviderRegistry()
    providers.register(PROVIDER_ID, LAYER_MODEL_ID, MODEL_VERSION, adapter)
    return AgentExecutor(agents, providers)


def _initial_state() -> RunState:
    return {
        "run_id": RUN_ID,
        "brief_version": "brief-v1",
        "context_manifest_hash": MANIFEST,
        "node_status": {},
        "coverage": {
            "project_id": "demo-project",
            "concept_id": "demo-concept",
            "user_input": CONCEPT,
            "brief_context": [],
        },
        "result_ids": [],
        "approval_version": None,
        "pending_writes": [],
    }


def _merge(state: RunState, patch: dict[str, Any]) -> None:
    state["node_status"].update(patch.get("node_status") or {})
    state["coverage"].update(patch.get("coverage") or {})
    for result_id in patch.get("result_ids") or ():
        if result_id not in state["result_ids"]:
            state["result_ids"].append(result_id)


async def run_demo() -> dict[str, Any]:
    events: list[dict[str, Any]] = []
    store = LocalArtifactStore(ROOT / "demo_full_chain_artifacts")
    adapter = TracingAdapter(
        HttpProviderAdapter(
            api_key=API_KEY,
            base_url=BASE_URL,
            model_id=LAYER_MODEL_ID,
            model_version=MODEL_VERSION,
            timeout_seconds=300.0,
        ),
        events,
    )
    state = _initial_state()

    description_service = DescriptionService(
        executor=_front_executor(adapter),
        artifact_store=store,
        rag=None,
        agent_version=DESCRIPTION_AGENT_VERSION,
    )
    description = await description_service.generate(state, CONCEPT)
    state["node_status"]["description_agent"] = description.status
    if description.artifact_ref is None:
        return {"state": state, "events": events, "description": None, "ideas": None}
    state["coverage"].update(
        {
            "description_ref": description.artifact_ref,
            "description_confirmed_ref": description.artifact_ref,
            "description_version": description.description_version,
        }
    )
    description_payload = await description_service.load_description(description.artifact_ref)

    idea_service = IdeaService(
        executor=_front_executor(adapter),
        artifact_store=store,
        agent_version=IDEA_AGENT_VERSION,
        idea_budget=2,
    )
    ideas = await idea_service.generate(state)
    state["node_status"]["idea_agent"] = ideas.status
    if not ideas.idea_refs:
        return {
            "state": state,
            "events": events,
            "description": description_payload,
            "ideas": None,
        }
    state["coverage"]["idea_refs"] = list(ideas.idea_refs)
    state["coverage"]["idea_portfolio_ref"] = ideas.portfolio_ref

    idea_payloads = [await idea_service.load_idea(ref) for ref in ideas.idea_refs]
    selected = idea_payloads[0]
    state["coverage"]["selected_idea_ref"] = ideas.idea_refs[0]
    state["coverage"]["selected_idea_version"] = selected["idea_version"]
    state["coverage"]["selected_idea"] = selected["idea"]
    state["coverage"]["selected_concept"] = _idea_brief(selected)
    state["node_status"]["idea_selection"] = NodeStatus.SUPPORTED

    layer_node = create_layer_agent_node(
        adapter=adapter,
        provider_id=PROVIDER_ID,
        model_id=LAYER_MODEL_ID,
        model_version=MODEL_VERSION,
        rag=DemoRAG(events),
    )
    layer_patch = await layer_node(state)
    _merge(state, layer_patch)
    initial_layer_status = state["node_status"]["layer_agent"]

    conflict_node = make_conflict_check_node(
        ConflictCheckService(
            engine=ConflictRuleEngine.from_file(),
            artifact_store=store,
        )
    )
    conflicts: list[dict[str, Any]] = []
    layer_rounds = 1
    for _ in range(4):
        conflict_patch = await conflict_node(state)
        _merge(state, conflict_patch)
        report_ref = state["coverage"].get("conflict_report_ref")
        if isinstance(report_ref, str):
            conflicts.append(await store.get_json(report_ref))
        if state["coverage"].get("conflict_decision") != "REGENERATE":
            break
        print("[flow] conflict feedback -> targeted layer regeneration", flush=True)
        layer_patch = await layer_node(state)
        _merge(state, layer_patch)
        layer_rounds += 1

    return {
        "state": state,
        "events": events,
        "description": description_payload,
        "ideas": idea_payloads,
        "conflicts": conflicts,
        "initial_layer_status": initial_layer_status,
        "layer_rounds": layer_rounds,
    }


def _pretty(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def _write_log(run: dict[str, Any]) -> None:
    state = run["state"]
    sections = ["=== 全链路真实输出：description -> idea -> layer -> conflict ===", "", "[1] 用户概念", CONCEPT]

    description = run.get("description")
    if description:
        sections.extend(
            [
                "",
                "[2] Description 完整文档",
                _pretty(description["document"]),
                "",
                "[3] Description 版本",
                _pretty(
                    {
                        "description_version": description["description_version"],
                        "agent_version": description.get("agent_version"),
                        "model_version": description.get("model_version"),
                    }
                ),
            ]
        )
    else:
        sections.extend(["", "[2] Description 未产出", _pretty(state["coverage"])])

    ideas = run.get("ideas") or []
    for index, payload in enumerate(ideas, start=1):
        sections.extend(["", f"[4.{index}] Idea 完整方案", _pretty(payload["idea"])])
    if state["coverage"].get("selected_idea"):
        sections.extend(["[5] 自动选中的 Idea（演示用第一个）", _pretty(state["coverage"]["selected_idea"])])

    outputs = {
        event["agent_id"]: event
        for event in run["events"]
        if event["stage"] == "model_output"
    }
    router = outputs.get("layer_router")
    sections.extend(["", "[6] Layer Router 输出", _pretty(router["structured_output"] if router else {"status": "not_called"})])

    trace = state["coverage"].get("layer_agent_trace") or {}
    sections.extend(["", "[7] Layer 子 Agent 结果"])
    for call in trace.get("tool_calls") or []:
        domain = call.get("tool_name")
        result = (trace.get("tool_results") or {}).get(domain)
        sections.extend(
            [
                "",
                f"[7.{domain}] {call.get('arguments', {}).get('focus', '')}",
                _pretty(result or {"status": call.get("status")}),
            ]
        )

    sections.extend(["", "[8] 冲突检查往返"])
    for index, report in enumerate(run.get("conflicts") or [], start=1):
        sections.extend(
            [
                "",
                f"[8.{index}] conflict round {report.get('round')}",
                _pretty(report.get("report")),
            ]
        )

    sections.extend(
        [
            "",
            "[9] 最终状态",
            _pretty(
                {
                    "layer_rounds": run.get("layer_rounds"),
                    "initial_layer_status": run.get("initial_layer_status"),
                    "node_status": state["node_status"],
                    "layer_agent_tool_calls": state["coverage"].get("layer_agent_tool_calls"),
                    "conflict_decision": state["coverage"].get("conflict_decision"),
                    "conflict_round": state["coverage"].get("conflict_round"),
                    "conflict_targets": state["coverage"].get("conflict_targets"),
                    "conflict_summary": state["coverage"].get("conflict_summary"),
                    "conflict_next_actions": state["coverage"].get("conflict_next_actions"),
                }
            ),
        ]
    )
    (ROOT / "full_chain_demo.log").write_text("\n".join(sections) + "\n", encoding="utf-8")


def main() -> None:
    if not API_KEY or not BASE_URL or "REPLACE_WITH" in API_KEY:
        print("DEDICATED_API_KEY / DEDICATED_BASE_URL are not configured in .env.")
        raise SystemExit(1)
    run = asyncio.run(run_demo())
    _write_log(run)
    print("wrote full_chain_demo.log")
    print(
        json.dumps(
            {
                "node_status": run["state"]["node_status"],
                "conflict_decision": run["state"]["coverage"].get("conflict_decision"),
                "conflict_rounds": len(run.get("conflicts") or []),
                "layer_rounds": run.get("layer_rounds"),
            },
            ensure_ascii=False,
            default=str,
        )
    )


if __name__ == "__main__":
    main()
