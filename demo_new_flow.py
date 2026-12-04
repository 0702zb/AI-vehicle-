"""Interactive demo of the new backend flow with human review at every interrupt.

Run:
  python demo_new_flow.py            # interactive: confirm description, select one of 5 ideas
  python demo_new_flow.py --auto     # non-interactive smoke run

Artifacts are written to ./demo_artifacts so every step can be inspected as JSON.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402
from langgraph.types import Command  # noqa: E402

from concept_platform.agents import MockProvider, ProviderResponse  # noqa: E402
from concept_platform.artifacts import LocalArtifactStore  # noqa: E402
from concept_platform.concept_briefing import (  # noqa: E402
    DESCRIPTION_AGENT_ID,
    IDEA_AGENT_ID,
    ConceptDescription,
    DescriptionInput,
    DescriptionService,
    IdeaInput,
    IdeaProposal,
    IdeaService,
    make_description_confirmation_node,
    make_description_node,
    make_idea_node,
    make_idea_selection_node,
)
from concept_platform.graph import build_graph  # noqa: E402
from concept_platform.layer_agents import create_layer_agent_node  # noqa: E402
from concept_platform.rule_checks import (  # noqa: E402
    ConflictCheckService,
    ConflictRuleEngine,
    make_conflict_check_node,
)
from concept_platform.state import RunState  # noqa: E402
from demo_fixtures import (  # noqa: E402
    CONCEPT,
    DOMAINS,
    MANIFEST,
    MIRA_SENTENCES,
    PROJECT,
    StubRAG,
    base_proposal,
    description_payload,
    domain_output,
    executor,
    one_idea,
    router_output,
)

ARTIFACT_DIR = ROOT / "demo_artifacts"


class FiveIdeaAdapter:
    """Produces five detailed ideas for one frozen description."""

    def __init__(self, count: int = 5) -> None:
        self.count = count

    async def complete(self, request):
        payload = {
            **base_proposal(),
            "description_ref": request.task_input["description_ref"],
            "description_version": request.task_input["description_version"],
            "ideas": [one_idea(f"idea-{index + 1}") for index in range(self.count)],
        }
        return ProviderResponse(structured_output=payload, model_version="mock-v1")


def _json(title: str, value: Any) -> None:
    print(f"\n===== {title} =====")
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str))


def _print_description(artifact: dict[str, Any]) -> None:
    document = artifact["document"]
    _json(
        "STEP 1 - DESCRIPTION",
        {
            "artifact_ref": artifact.get("description_version"),
            "title": document["document_title"],
            "positioning": document["positioning"],
            "design_thesis": document["design_thesis"],
            "architecture_decisions": document["architecture_decisions"],
            "vehicle_level_targets": document["vehicle_level_targets"],
            "domain_briefs": document["domain_briefs"],
            "validation_plan": document["validation_plan"],
        },
    )


def _print_ideas(artifacts: list[dict[str, Any]]) -> None:
    for index, artifact in enumerate(artifacts, start=1):
        idea = artifact["idea"]
        _json(
            f"STEP 2 - IDEA {index}/{len(artifacts)} [{idea['idea_id']}]",
            {
                "title": idea["title"],
                "design_principle": idea["design_principle"],
                "detailed_description": idea["detailed_description"],
                "architecture_decisions": idea["architecture_decisions"],
                "domain_focus": idea["domain_focus"],
                "target_deltas": idea["target_deltas"],
                "differentiators": idea["differentiators"],
                "benefits": idea["benefits"],
                "tradeoffs": idea["tradeoffs"],
                "risks": idea["risks"],
                "validation_items": idea["validation_items"],
            },
        )


def _print_layers(trace: dict[str, Any]) -> None:
    if trace.get("handoff_waves"):
        _json(
            "STEP 3 - LAYER WAVES",
            {
                "handoff_waves": trace.get("handoff_waves"),
                "frozen_handoffs": trace.get("frozen_handoffs"),
                "duplicate_tool_calls": trace.get("duplicate_tool_calls"),
                "truncated_handoffs": trace.get("truncated_handoffs"),
            },
        )
    for domain, result in (trace.get("tool_results") or {}).items():
        _json(
            f"STEP 3 - LAYER [{domain}]",
            {
                "summary": result.get("summary"),
                "assessment": result.get("assessment"),
                "rag_context": result.get("rag_context"),
            },
        )


def _print_conflict(report: dict[str, Any]) -> None:
    payload = report["report"]
    _json(
        "STEP 4 - CONFLICT CHECK",
        {
            "rule_version": payload["rule_version"],
            "decision": payload["decision"],
            "round": report["round"],
            "summary": payload["summary"],
            "next_actions": payload["next_actions"],
            "affected_domains": payload["affected_domains"],
            "unaffected_domains": payload["unaffected_domains"],
            "conflicts": payload["conflicts"],
        },
    )
    material = [
        item
        for item in payload["evaluations"]
        if item["decision"] != "UNKNOWN"
    ]
    _json("STEP 4 - NON-UNKNOWN RULE EVALUATIONS", material)


async def _ask(prompt: str, auto_value: str, auto: bool) -> str:
    if auto:
        print(f"{prompt}{auto_value} (--auto)")
        return auto_value
    return await asyncio.to_thread(input, prompt)


async def run(auto: bool) -> None:
    store = LocalArtifactStore(ARTIFACT_DIR)
    rag = StubRAG()

    description_service = DescriptionService(
        executor=executor(
            DESCRIPTION_AGENT_ID,
            "description-v1",
            DescriptionInput,
            ConceptDescription,
            description_payload(),
        ),
        artifact_store=store,
        rag=rag,
    )
    idea_service = IdeaService(
        executor=executor(
            IDEA_AGENT_ID,
            "idea-v1",
            IdeaInput,
            IdeaProposal,
            adapter=FiveIdeaAdapter(count=5),
        ),
        artifact_store=store,
        idea_budget=5,
    )

    # Wave order: body+ee, cabin, powertrain, chassis, adas. The router is not
    # called again on regeneration; body and chassis are re-run in that order.
    wave_order = ("body", "ee", "cabin", "powertrain", "chassis", "adas")
    layer_responses = [
        ProviderResponse(structured_output=router_output(), model_version="mock-v1")
    ]
    layer_responses.extend(
        ProviderResponse(structured_output=domain_output(domain), model_version="mock-v1")
        for domain in wave_order
    )
    layer_responses.append(
        ProviderResponse(structured_output=domain_output("body", 2900), model_version="mock-v1")
    )
    layer_responses.append(
        ProviderResponse(structured_output=domain_output("chassis", 2900), model_version="mock-v1")
    )

    engine = ConflictRuleEngine.from_file()
    base_conflict_check = make_conflict_check_node(
        ConflictCheckService(engine=engine, artifact_store=store)
    )

    async def traced_conflict_check(state: RunState) -> dict[str, Any]:
        patch = await base_conflict_check(state)
        coverage = patch.get("coverage", {})
        print(
            f"\n[conflict] round={coverage.get('conflict_round')} "
            f"decision={coverage.get('conflict_decision')} "
            f"targets={coverage.get('conflict_targets')}"
        )
        return patch

    graph = build_graph(
        checkpointer=InMemorySaver(),
        node_overrides={
            "description_agent": make_description_node(description_service),
            "description_confirmation": make_description_confirmation_node(description_service),
            "idea_agent": make_idea_node(idea_service),
            "idea_selection": make_idea_selection_node(idea_service),
            "layer_agent": create_layer_agent_node(
                adapter=MockProvider(layer_responses), model_version="mock-v1"
            ),
            "conflict_check": traced_conflict_check,
        },
    )
    config = {"configurable": {"thread_id": f"demo-new-flow-{int(time.time())}"}}
    initial: RunState = {
        "run_id": "demo-new-flow",
        "brief_version": "brief-v1",
        "context_manifest_hash": MANIFEST,
        "node_status": {},
        "coverage": {
            "project_id": PROJECT,
            "concept_id": CONCEPT,
            "user_input": MIRA_SENTENCES,
            "vehicle_class": "suv",
            "variant": "progressive",
        },
        "result_ids": [],
        "approval_version": None,
        "pending_writes": [],
    }

    _json("STEP 0 - MIRA SOURCE SENTENCES", MIRA_SENTENCES)
    state = await graph.ainvoke(initial, config)

    while "__interrupt__" in state:
        kind = state["__interrupt__"][0].value["kind"]
        if kind == "description_confirmation":
            artifact = await store.get_json(state["coverage"]["description_ref"])
            _print_description(artifact)
            answer = await _ask("确认该 description？输入 y 继续，其它输入中止：", "y", auto)
            if answer.strip().lower() != "y":
                print("用户中止：description 未确认。")
                return
            state = await graph.ainvoke(Command(resume={"action": "confirm"}), config)
            continue
        if kind == "idea_selection":
            refs = state["coverage"]["idea_refs"]
            artifacts = [await store.get_json(ref) for ref in refs]
            _print_ideas(artifacts)
            choice = await _ask(f"请选择 1-{len(artifacts)} 中的一个 Idea：", "1", auto)
            try:
                index = int(choice.strip()) - 1
            except ValueError:
                print("无效选择，已中止。")
                return
            if index < 0 or index >= len(artifacts):
                print("选择越界，已中止。")
                return
            idea_id = artifacts[index]["idea"]["idea_id"]
            state = await graph.ainvoke(Command(resume={"idea_id": idea_id}), config)
            continue
        raise RuntimeError(f"Unhandled interrupt kind: {kind}")

    _print_layers(state["coverage"].get("layer_agent_trace") or {})
    report = await store.get_json(state["coverage"]["conflict_report_ref"])
    _print_conflict(report)
    _json(
        "ARTIFACT REFS",
        {
            "description": state["coverage"].get("description_ref"),
            "idea_portfolio": state["coverage"].get("idea_portfolio_ref"),
            "selected_idea": state["coverage"].get("selected_idea_ref"),
            "conflict_report": state["coverage"].get("conflict_report_ref"),
            "artifact_dir": str(ARTIFACT_DIR),
        },
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--auto", action="store_true", help="Auto confirm description and select idea 1.")
    args = parser.parse_args()
    asyncio.run(run(auto=args.auto))


if __name__ == "__main__":
    main()
