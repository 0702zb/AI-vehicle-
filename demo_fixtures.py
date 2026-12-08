"""Shared deterministic fixtures for the interactive demo (no pytest dependency)."""

from __future__ import annotations

from typing import Any

from concept_platform.agents import (
    AgentDefinition,
    AgentExecutor,
    AgentRegistry,
    MockProvider,
    ProviderRegistry,
    ProviderResponse,
)
from concept_platform.concept_briefing import RetrievedEvidence

MANIFEST = "sha256:demo-new-flow"
PROJECT = "demo-project"
CONCEPT = "demo-concept"
DOMAINS = ("body", "powertrain", "cabin", "chassis", "adas", "ee")

MIRA_SENTENCES = (
    "面向一线城市高频短途通勤的纯电紧凑 SUV，强调短前后悬与长轴距带来的座舱空间感。"
    "外观采用低风阻水滴形轮廓、隐藏式门把手与主动进气格栅，但需保留碰撞传力通道与维修可达性。"
    "座舱采用 2+1 布局，保留少量物理按键，关注 H30/H61 人体工学与上下车便利性。"
    "动力系统为单电机后驱加可选四驱，电压平台需与电池和高压附件保持一致，并控制成本增量。"
    "电池包布置在地板下，需同时满足满载离地间隙、底部防护、快充倍率与热管理冷却能力。"
    "电子电气架构采用区域控制器，预留 30% 骨干网带宽余量，并给出 L2+ 功能的冗余需求。"
    "热管理需覆盖冬季续航衰减、电芯温差与前端进风面积，法规只输出检查项不输出合规结论。"
)


def base_proposal() -> dict[str, Any]:
    return {
        "project_id": PROJECT,
        "concept_id": CONCEPT,
        "concept_version": "brief-v1",
        "context_manifest_hash": MANIFEST,
        "status": "assumption",
        "summary": "Detailed concept-stage engineering statement.",
        "evidence_refs": [],
        "model_refs": [],
        "assumptions": ["All numbers are concept-stage assumptions pending registered tools."],
        "risks": ["Deterministic validation is still required."],
        "questions": [],
    }


def design_decision(key: str) -> dict[str, Any]:
    return {
        "decision_id": key,
        "choice": (
            f"{key} 采用以座舱空间与碰撞传力通道共同优先的总体布置方向，"
            "前悬短、轴距长，并为电池包与热管理预留连续的地板下空间。"
        ),
        "rationale": (
            f"{key} 的取舍依据是把整车长度优先分配给乘员舱和电池包，"
            "同时保留前舱溃缩区与后部碰撞吸能路径；质量与成本变化以分部件方式声明，"
            "目前仍属于概念阶段假设，等待注册工具验证。"
        ),
        "tradeoff": (
            f"{key} 放弃了部分造型自由和行李厢纵向余量，以换取更长的轴距、"
            "更低的地板高度和更清晰的高压部件维修通道。"
        ),
        "rejected_alternatives": ["长前悬方案：座舱利用率下降，且前舱质量增加。"],
        "evidence_class": "ASSUMED",
        "source_ids": [],
    }


def vehicle_target(key: str) -> dict[str, Any]:
    return {
        "target_id": key,
        "metric": key,
        "target_text": (
            f"{key} 目标采用满载工况与冻结概念基线进行描述，"
            "需在当前布置方案下同时满足空间、质量与热管理边界。"
        ),
        "baseline": "frozen brief",
        "unit": "mm",
        "evidence_class": "ASSUMED",
        "source_ids": [],
    }


def description_payload() -> dict[str, Any]:
    return {
        **base_proposal(),
        "document_title": "Compact electric SUV concept description",
        "positioning": (
            "面向一线城市通勤与周末近郊出行的紧凑型纯电 SUV，用户重视后排乘坐空间、"
            "上下车便利性和冬季续航稳定性。整车尺寸控制在城市停车友好的范围内，"
            "通过短前后悬和长轴距提升座舱利用率，同时保留可接受的尾部装载能力。"
        ),
        "design_thesis": (
            "本方案把乘员舱空间、碰撞传力路径和地板下电池包布置作为共同的设计主线："
            "车身负责建立连续的传力结构与维修接口，座舱负责把人体工学和视野需求转化为硬点，"
            "能量与热管理负责把电池包高度、离地间隙和冷却需求变成可核查的布置边界，"
            "电子电气与智驾在这些边界内定义算力、网络和冗余需求，"
            "所有数值均为概念阶段假设，需由注册工具进一步验证。"
        ),
        "architecture_decisions": [design_decision("D1"), design_decision("D2")],
        "vehicle_level_targets": [vehicle_target("T1"), vehicle_target("T2"), vehicle_target("T3")],
        "domain_briefs": [
            {
                "domain_id": domain,
                "scope": (
                    f"{domain} 领域负责本域架构决策、硬点边界与本域工程取舍，"
                    "只输出可在本域内验证的假设，并明确需要其他领域提供的接口需求。"
                ),
                "required_decisions": ["State the architecture decision and its rationale."],
                "interfaces": ["Declare interface needs without claiming other domains' results."],
                "constraints": ["Do not output unverified engineering results."],
                "evidence_class": "ASSUMED",
            }
            for domain in DOMAINS
        ],
        "validation_plan": ["Check package hard points with a registered tool."],
    }


def one_idea(idea_id: str) -> dict[str, Any]:
    return {
        "idea_id": idea_id,
        "title": f"Urban package-first electric SUV: {idea_id}",
        "design_principle": (
            "以座舱空间与碰撞安全为共同约束，先锁定轴距、地板高度和前后悬，"
            "再让造型、电驱、热管理和智驾传感器在已确定的硬点内完成各自的方案取舍。"
            "该原则要求每个领域在提出自身方案时同时说明对其他领域的接口需求和本域的验证边界，"
            "不允许把尚未验证的工程结果写成结论，所有关键数值均需标注概念阶段属性。"
        ),
        "detailed_description": (
            "该方向采用短前后悬、长轴距和地板下电池包的组合。"
            "车身在前后分别保留可验证的溃缩通道与维修接口，座舱把 H 点、"
            "腿部空间和进出便利性转化为布置边界；底盘围绕长轴距给出轴荷与轮跳包络，"
            "电驱以单一电压平台为前提给出功率和冷却需求；能量域负责电池包高度、"
            "离地间隙与快充热负荷；电子电气为区域控制器和骨干网保留带宽余量；"
            "热管理把冬季续航衰减、电芯温差与前端进风面积作为可核查指标；"
            "智驾则把等级、ODD、算力、传感器清洁与接管提示写成接口需求。"
            "所有数值均为概念阶段假设，不替代注册工具的工程结论。"
        ),
        "architecture_decisions": [design_decision("I1"), design_decision("I2")],
        "domain_focus": [
            {
                "domain_id": domain,
                "focus": (
                    f"{domain} 需要在本域内锁定架构方向、硬点边界和一项主要工程取舍，"
                    "并把与其他领域的依赖写成接口需求而不是结论。"
                ),
                "required_decisions": ["State the in-domain decision and rationale."],
                "handoff_expectations": ["Provide one directional property impact."],
            }
            for domain in DOMAINS
        ],
        "target_deltas": [vehicle_target("V1"), vehicle_target("V2")],
        "differentiators": ["Short overhang package.", "Integrated thermal strategy."],
        "benefits": ["Cabin room advantage."],
        "tradeoffs": ["Battery thickness versus floor height."],
        "risks": ["Package assumption needs registered check."],
        "validation_items": ["Run package and mass tools."],
        "evidence_refs": [],
        "model_refs": [],
    }


class StubRAG:
    def __init__(self, manifest_hash: str = MANIFEST, project_id: str = PROJECT) -> None:
        self.calls = 0
        self.manifest_hash = manifest_hash
        self.project_id = project_id

    def retrieve(self, query: str, *, top_k: int = 8) -> tuple[RetrievedEvidence, ...]:
        self.calls += 1
        return (
            RetrievedEvidence(
                evidence_id="ev-package",
                project_id=self.project_id,
                version="v1",
                context_manifest_hash=self.manifest_hash,
                text="短前后悬与长轴距的座舱空间权衡。",
                domain="body",
            ),
            RetrievedEvidence(
                evidence_id="ev-thermal",
                project_id=self.project_id,
                version="v1",
                context_manifest_hash=self.manifest_hash,
                text="电池包厚度与满载离地间隙的共同约束。",
                domain="powertrain",
            ),
        )


def layer_claim(domain: str, subject: str, value: Any) -> dict[str, Any]:
    if "_kwh_100km" in subject:
        unit = "kWh/100km"
    elif "_kwh" in subject:
        unit = "kWh"
    elif "_kw" in subject:
        unit = "kW"
    elif "_gbps" in subject:
        unit = "Gbps"
    elif "_tops" in subject:
        unit = "TOPS"
    elif "_mm" in subject:
        unit = "mm"
    elif "_v" in subject:
        unit = "V"
    elif subject.endswith("_l"):
        unit = "L"
    else:
        unit = ""
    return {
        "subject": subject,
        "value": value,
        "unit": unit,
        "baseline": "GVW" if subject.endswith("_gvw") else "concept",
        "evidence_class": "ASSUMED",
        "confidence": "LOW",
        "statement": f"{subject} is an ASSUMED concept-stage value from the {domain} domain.",
    }


#: One demo value per vehicle KPI (docs/agent-knowledge/vehicle-kpis.yaml).
#: ``None`` marks the wheelbase pair, which the caller overrides to stage the
#: body/chassis conflict and its regeneration.
KPI_DEMO_VALUES: dict[str, tuple[tuple[str, Any], ...]] = {
    "body": (
        ("body.wheelbase_mm", None),
        ("body.overall_width_mm", 1890),
        ("body.overall_height_mm", 1620),
        ("body.cd", 0.30),
        ("body.min_ground_clearance_mm_gvw", 160),
    ),
    "cabin": (
        ("cabin.h30_mm", 300),
        ("cabin.h61_mm", 1000),
        ("cabin.luggage_volume_l", 480),
    ),
    "powertrain": (
        ("powertrain.drive_peak_power_kw", 160),
        ("powertrain.energy_usable_kwh", 60),
        ("powertrain.energy_consumption_kwh_100km", 15.5),
        ("powertrain.energy_pack_bottom_clearance_mm_gvw", 170),
        ("powertrain.hv_platform_v", 400),
    ),
    "chassis": (
        ("chassis.wheelbase_mm", None),
        ("chassis.tire_outer_y_mm", 940),
        ("chassis.steering_redundancy_defined", True),
        ("chassis.braking_redundancy_defined", True),
    ),
    "adas": (
        ("adas.automation_level", "L2+"),
        ("adas.required_compute_tops", 120),
        ("adas.sensor_raw_bandwidth_gbps", 2.5),
    ),
    "ee": (
        ("ee.network_bandwidth_gbps", 10),
        ("ee.adas_compute_tops", 150),
        ("ee.hv_platform_v", 400),
        ("ee.power_redundancy_defined", True),
    ),
}


def domain_output(domain: str, wheelbase: int | None = None) -> dict[str, Any]:
    claims: list[dict[str, Any]] = []
    for subject, value in KPI_DEMO_VALUES.get(domain, ()):
        if value is None:
            value = wheelbase or (2900 if domain == "body" else 2800)
        claims.append(layer_claim(domain, subject, value))
    return {
        **base_proposal(),
        "layer_id": domain,
        "domain": domain,
        "summary": (
            f"{domain} architecture report: the chosen design is described with its affected "
            "hardware and one in-domain engineering trade-off. All values are ASSUMED."
        ),
        "property_impacts": [
            {
                "property_id": "package_space",
                "description": f"{domain} hands off one package impact.",
                "engineering_implications": "Needs deterministic package verification.",
                "evidence_class": "ASSUMED",
                "source_ids": [],
                "confidence": "LOW",
            }
        ],
        "claims": claims,
        "overall_assessment": "FEASIBLE_WITH_CONDITIONS",
    }


def router_output() -> dict[str, Any]:
    return {
        **base_proposal(),
        "reasoning": "The concept touches every registered domain, so all six tools are called.",
        "tool_calls": [
            {"tool_name": domain, "arguments": {"focus": f"{domain} architecture and tradeoff"}}
            for domain in DOMAINS
        ],
    }


def executor(
    agent_id: str,
    version: str,
    input_schema,
    output_schema,
    response: dict[str, Any] | None = None,
    adapter=None,
) -> AgentExecutor:
    agents = AgentRegistry()
    agents.register(
        AgentDefinition(
            agent_id=agent_id,
            version=version,
            input_schema=input_schema,
            output_schema=output_schema,
            prompt_template_version="demo-v1",
            system_instruction="Produce a complete concept-stage engineering document.",
            provider_id="mock",
            model_id=f"{agent_id}-mock",
            model_version="mock-v1",
            context_scope=frozenset({"brief", "description", "idea"}),
        )
    )
    providers = ProviderRegistry()
    selected = adapter or MockProvider(
        [ProviderResponse(structured_output=response, model_version="mock-v1")]
    )
    providers.register("mock", f"{agent_id}-mock", "mock-v1", selected)
    return AgentExecutor(agents, providers)
