"""Detailed concept-stage domain knowledge extracted from docs/agent-knowledge.

These packs are injection material, not engineering results. Every numeric band is
an ASSUMED concept-stage range and must be marked as such by the domain agent.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DomainDetail:
    domain_id: str
    chinese_name: str
    responsibility: str
    parameter_bands: tuple[str, ...]
    interfaces: tuple[str, ...]
    self_checks: tuple[str, ...]
    rule_ids: tuple[str, ...]
    standards: tuple[str, ...]


DOMAIN_DETAILS: dict[str, DomainDetail] = {
    "body": DomainDetail(
        domain_id="body",
        chinese_name="车身与外饰",
        responsibility=(
            "BIW、开闭件、外饰、玻璃密封、碰撞传力结构、车身硬点、外廓与气动外形、可维修性结构。"
        ),
        parameter_bands=(
            "轴距 2650–3050 mm（轿车/SUV）",
            "整车宽度 轿车 1750–1900 mm；SUV 1850–2000 mm",
            "整车高度 轿车 1400–1550 mm；SUV 1550–1750 mm",
            "满载最小离地间隙 轿车 120–150 mm；SUV 160–210 mm",
            "Cd 轿车 0.22–0.30；SUV 0.28–0.34",
        ),
        interfaces=(
            "chassis: 轮距、轮胎规格、悬架硬点、轮跳包络",
            "powertrain: 电池包包络、安装点、密封与底部防护",
            "powertrain: 前舱散热负荷、进风面积、风道与出风",
            "adas: 传感器安装区、FOV 遮挡、清洁与加热需求",
            "cabin: 门洞、顶棚、玻璃与座椅固定点",
            "ee: 线束主干路径、过孔与维修断开位置",
        ),
        self_checks=(
            "claims 只声明契约中的 5 项车身关键指标，其余内容写进 summary",
            "法规条目只写检查项，不输出合规结论",
            "每个取值给单位、口径与 ASSUMED 证据属性",
            "声明电池包底部防护需求但不代替能量域结论",
            "Cd 与前端进风面积作为权衡而非单点结论",
        ),
        rule_ids=(
            "RULE-PKG-114（轴距一致性）",
            "RULE-PKG-113（轮胎外缘与车宽）",
            "RULE-PKG-102（电池包满载离地）",
            "RULE-PKG-242（H30+H61+头部余量 ≤ 车高）",
            "RULE-AERO-101（Cd 车型经验带）",
        ),
        standards=("SAE J1100", "UN R26/R11/R46/R48", "GB 11566/15086/9656", "FMVSS 216a"),
    ),
    "cabin": DomainDetail(
        domain_id="cabin",
        chinese_name="座舱与用户体验",
        responsibility=(
            "座椅约束、H 点/坐姿/踏板/方向盘、进出便利性、视野、HMI、储物与行李空间、驻车场景、"
            "内饰安全与 VOC。"
        ),
        parameter_bands=(
            "H30 轿车 220–320 mm；SUV 280–380 mm",
            "H61 前排头部空间 ≥950 mm（沿 8° 后倾线）",
            "行李厢 轿车 350–500 L；SUV 450–650 L（ISO 3832 口径）",
        ),
        interfaces=(
            "body: 门洞、顶棚、玻璃与座椅固定点",
            "powertrain: 地板抬升、中央通道、包体凸起",
            "chassis: 前围、踏板、前轮心与地板倾角",
            "powertrain: HVAC 体积、风道、出风口与除霜",
            "ee: 座舱算力、屏幕供电与网络",
            "adas: DMS 安装区与眼椭圆覆盖",
        ),
        self_checks=(
            "claims 只声明契约中的 3 项座舱关键指标，其余内容写进 summary",
            "H30/H61 必须带地板高度或测量口径假设",
            "2+1 布局对后排空间的影响用文字声明，不新增数值指标",
            "座舱功耗、风量等细碎数值不得作为 claim 输出",
            "行李容积说明测量口径（ISO 3832 / VDA）",
        ),
        rule_ids=(
            "RULE-PKG-201（H30 车型经验带）",
            "RULE-PKG-241（H61 ≥ 950 mm）",
            "RULE-PKG-242（H30+H61+头部余量 ≤ 车高）",
            "RULE-CAB-101（行李厢容积经验带）",
        ),
        standards=("SAE J1100/J826/J941", "GB 11555", "FMVSS 103"),
    ),
    "chassis": DomainDetail(
        domain_id="chassis",
        chinese_name="底盘",
        responsibility=(
            "悬架、转向、制动、轮胎车轮、副车架、悬置、车辆动力学、K&C 与耐久目标。"
        ),
        parameter_bands=(
            "轴距必须与车身冻结值一致（容差 ±5 mm）",
            "轮胎外缘半宽 ≤ 整车宽度一半",
            "L3 及以上须声明转向与制动冗余",
        ),
        interfaces=(
            "body: 轮罩、轮跳包络、悬架塔与副车架硬点",
            "powertrain: 电池质量、位置、安装点与防护",
            "powertrain: 峰值扭矩、转速、传动比与悬置包络",
            "powertrain: 制动冷却与轮罩气流",
            "ee/adas: EPS/ESC/EPB 控制、纵横控制请求与冗余",
            "mass: 整备质量、GVW 与轴荷",
        ),
        self_checks=(
            "claims 只声明契约中的 4 项底盘关键指标，其余内容写进 summary",
            "与冻结外廓和轴距保持一致，不得自行改轴距",
            "轮跳与转向包络用文字交接到 property_impacts",
            "L3 声明需转向/制动冗余为 true",
            "轴荷与 GVW 口径明确",
        ),
        rule_ids=(
            "RULE-PKG-114（轴距一致性）",
            "RULE-PKG-113（轮胎外缘与车宽）",
            "RULE-INT-311（L3 冗余声明）",
        ),
        standards=("UN R13-H/R79/R63", "GB 7063", "FMVSS 105/126"),
    ),
    "powertrain": DomainDetail(
        domain_id="powertrain",
        chinese_name="动力总成（电驱/电池/热管理）",
        responsibility=(
            "电机、逆变器、减速器、电驱桥与扭矩矢量；电池系统、高压架构、充电与能量管理；"
            "电池/电驱/HVAC/充电热管理与冷却回路；动力性、效率、热负荷与质量接口。"
        ),
        parameter_bands=(
            "电驱峰值功率 100–350 kW",
            "可用能量 40–120 kWh（可用窗口 90–96 %）",
            "CLTC 综合能耗 轿车 11–16；SUV 13–19 kWh/100km",
            "电池包底部离地按 GVW 口径，须 ≥ 车身满载离地",
            "电压平台 400 V 或 800 V 二选一",
        ),
        interfaces=(
            "body: 电驱包络、电池包包络、安装点、密封、底部防护与前端进风",
            "chassis: 电池质量分布、安装硬点、半轴/差速器扭矩与制动冷却",
            "ee: 逆变器控制、HVIL、BMS 通信、充电控制与 OBC/DC-DC",
            "adas: 扭矩请求接口、传感器加热与散热预算",
            "cabin: 地板抬升、HVAC 体积、风道与除霜",
            "mass: 包体质量、整备质量、GVW 与轴荷",
        ),
        self_checks=(
            "claims 只声明契约中的 5 项动力关键指标，其余内容写进 summary",
            "电池功率闭合且电压平台与 EE 侧一致（400 V 或 800 V）",
            "离地间隙按满载口径，法规只写风险与检查项",
            "持续功率、热负荷等细碎数值不得作为 claim 输出",
            "峰值功率与可用能量之比不得超出 8C 峰值放电假设",
        ),
        rule_ids=(
            "RULE-PKG-102（电池包满载离地）",
            "RULE-PWR-402（高压平台一致性）",
            "RULE-PWR-403（功率/能量 ≤ 8C）",
            "RULE-PWR-404（CLTC 能耗车型经验带）",
        ),
        standards=("GB 38031", "UN R100", "GB/T 27930", "ISO 15118", "ISO 26262"),
    ),
    "ee": DomainDetail(
        domain_id="ee",
        chinese_name="电子电气与软件",
        responsibility=(
            "E/E 架构、车载网络、电源分配、计算平台、软件平台、OTA 与诊断、功能安全/SOTIF 接口、"
            "网络安全、线束拓扑与质量、传感器/执行器接口。"
        ),
        parameter_bands=(
            "车载以太网骨干 1G/10G bit/s，规则按 70% 可用余量校核",
            "智驾计算平台算力须 ≥ 智驾域算力需求",
            "高压平台电压须与动力平台一致（容差 ±5 V）",
            "L3 及以上须声明供电冗余",
        ),
        interfaces=(
            "adas: 传感器清单、数据率、算力与冗余",
            "chassis: 线控接口、时延与安全状态",
            "powertrain: 电驱控制、扭矩安全与 HVIL",
            "powertrain: HV→12V、充电通信、BMS 与 OBC/DC-DC",
            "powertrain: 热执行器与传感器接口",
            "body: 灯光、门锁、雨刮负载与维修可达性",
        ),
        self_checks=(
            "claims 只声明契约中的 4 项 E/E 关键指标，其余内容写进 summary",
            "带宽预算保留 30% 余量",
            "L3 声明覆盖电源/通信冗余",
            "静态电流、线束质量等细碎数值不得作为 claim 输出",
            "只输出安全需求，不宣称合规",
        ),
        rule_ids=(
            "RULE-INT-701（带宽 70% ≥ 传感器带宽）",
            "RULE-PWR-701（平台算力 ≥ 智驾需求）",
            "RULE-PWR-402（高压平台一致性）",
            "RULE-INT-311（L3 供电冗余声明）",
        ),
        standards=("ISO 26262", "ISO/SAE 21434", "UN R155/R156"),
    ),
    "adas": DomainDetail(
        domain_id="adas",
        chinese_name="智驾与自动驾驶",
        responsibility=(
            "L0–L3/泊车功能、传感器套件、感知融合需求、规划控制边界、ODD、人机共驾、冗余概念、"
            "DSSAD、法规检查项与 SOTIF。"
        ),
        parameter_bands=(
            "算力 L2 10–100 TOPS；L2+ 100–300；L3 300–500+",
            "传感器原始带宽为摄像头/雷达/激光雷达合计（Gbps）",
            "等级文本按 L2 / L2+ / L3 声明",
        ),
        interfaces=(
            "ee: 算力、带宽、电源冗余与 OTA 安全",
            "chassis: 线控转向/制动、响应与冗余",
            "powertrain: 扭矩请求与响应",
            "body: 传感器安装、FOV 与清洁",
            "cabin: HMI、DMS 与接管提示",
            "powertrain: 加热/散热预算与功耗对续航影响",
        ),
        self_checks=(
            "claims 只声明契约中的 3 项智驾关键指标，其余内容写进 summary",
            "等级、ODD、MRM 与冗余闭环在 summary 中说明",
            "算力与带宽需求要和 E/E 平台的预算可比",
            "传感器功耗、时延等细碎数值不得作为 claim 输出",
            "法规只写检查项",
        ),
        rule_ids=(
            "RULE-INT-311（L3 冗余声明）",
            "RULE-PWR-701（平台算力 ≥ 智驾需求）",
            "RULE-INT-701（带宽 70% ≥ 传感器带宽）",
        ),
        standards=("ISO 21448", "ISO 26262", "UN R157", "UN R155"),
    ),
}


def render_domain_detail(domain_id: str) -> str:
    """Render concept-stage reference data for one domain worker."""

    detail = DOMAIN_DETAILS[domain_id]
    return "\n".join(
        (
            f"Detailed knowledge pack: {detail.chinese_name} / {detail.domain_id}",
            f"responsibility: {detail.responsibility}",
            "parameter_bands (ASSUMED concept ranges, never conclusions):",
            *(f"  - {item}" for item in detail.parameter_bands),
            "interface_contract (declare needs only; do not claim other domains' results):",
            *(f"  - {item}" for item in detail.interfaces),
            "self_checks:",
            *(f"  - {item}" for item in detail.self_checks),
            "related_rule_ids: " + ", ".join(detail.rule_ids),
            "standards: " + ", ".join(detail.standards),
        )
    )
