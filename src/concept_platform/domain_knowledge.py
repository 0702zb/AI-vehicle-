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
            "前悬 800–950 mm；后悬 900–1100 mm",
            "满载最小离地间隙 轿车 120–150 mm；SUV 160–210 mm",
            "Cd 轿车 0.22–0.30；SUV 0.28–0.34",
            "正面投影面积 轿车 2.1–2.4 m²；SUV 2.6–3.0 m²",
            "BIW 扭转刚度 20000–50000 N·m/deg",
            "一阶扭转模态 35–45 Hz；一阶弯曲模态 40–55 Hz",
            "前舱溃缩长度 500–900 mm",
        ),
        interfaces=(
            "chassis: 轮距、轮胎规格、悬架硬点、轮跳包络",
            "energy: 电池包包络、安装点、密封与底部防护",
            "thermal: 前舱散热负荷、进风面积、风道与出风",
            "adas: 传感器安装区、FOV 遮挡、清洁与加热需求",
            "interior: 门洞、顶棚、玻璃与座椅固定点",
            "ee: 线束主干路径、过孔与维修断开位置",
        ),
        self_checks=(
            "法规条目只写检查项，不输出合规结论",
            "每个数值带 ASSUMED/INFERRED 与单位、口径",
            "声明电池包底部防护需求但不代替能量域结论",
            "轮罩与轮胎包络间隙按动态工况表达",
            "Cd 与前端进风面积作为权衡而非单点结论",
            "质量影响按部件分解，避免重复计重",
        ),
        rule_ids=(
            "RULE-PKG-101/102/103/104",
            "RULE-SAF-101",
            "RULE-PKG-111/112/113/114",
            "RULE-AERO-121",
            "RULE-INT-121/151",
        ),
        standards=("SAE J1100", "UN R26/R11/R46/R48", "GB 11566/15086/9656", "FMVSS 216a"),
    ),
    "interior": DomainDetail(
        domain_id="interior",
        chinese_name="座舱与用户体验",
        responsibility=(
            "座椅约束、H 点/坐姿/踏板/方向盘、进出便利性、视野、HMI、储物与行李空间、驻车场景、"
            "内饰安全与 VOC。"
        ),
        parameter_bands=(
            "H30 轿车 220–320 mm；SUV 280–380 mm",
            "H61 前排头部空间 ≥950 mm",
            "W3 肩部空间 1400–1500 mm；W31 臀部空间 1200–1350 mm",
            "坐垫长度 480–520 mm；靠背角 20–27°",
            "中控屏 12–17 inch",
            "行李厢 轿车 350–500 L；SUV 450–650 L",
        ),
        interfaces=(
            "body: 门洞、顶棚、玻璃、座椅固定点",
            "energy: 地板抬升、中央通道、包体凸起",
            "chassis: 前围、踏板、前轮心与地板倾角",
            "thermal: HVAC 体积、风道、出风口与除霜",
            "ee: 座舱算力、屏幕供电与网络",
            "adas: DMS 安装区与眼椭圆覆盖",
        ),
        self_checks=(
            "H30/H61 必须带地板高度假设",
            "2+1 布局对后排空间的影响必须声明",
            "座舱功耗给出量级与来源",
            "HVAC 需求转化为布置与风量需求",
            "保留最少物理按键与接管提示",
            "行李容积说明测量口径",
        ),
        rule_ids=(
            "RULE-PKG-201/202/241",
            "RULE-PKG-211/141/231",
            "RULE-INT-211/212/221",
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
            "轴距 2650–3050 mm；轮距 1500–1650 mm",
            "EV 质心高度 450–550 mm",
            "轴荷 45/55–55/45 %",
            "悬架行程 前 70–100 mm；后 80–110 mm",
            "转向传动比 13–17:1",
            "转弯半径 5–6.5 m",
            "轮胎滚阻系数 0.006–0.012",
        ),
        interfaces=(
            "body: 轮罩、轮跳包络、悬架塔与副车架硬点",
            "energy: 电池质量、位置、安装点与防护",
            "drive: 峰值扭矩、转速、传动比与悬置包络",
            "thermal: 制动冷却与轮罩气流",
            "ee/adas: EPS/ESC/EPB 控制、纵横控制请求与冗余",
            "mass: 整备质量、GVW 与轴荷",
        ),
        self_checks=(
            "与冻结外廓和轴距保持一致",
            "提交轮跳与转向包络",
            "轮胎负荷能力按 GVW 校核",
            "回收失效时保留制动回退",
            "L3 声明需转向/制动冗余",
            "轴荷与 GVW 口径明确",
        ),
        rule_ids=(
            "RULE-PKG-111/112/114",
            "RULE-PWR-301/311/312",
            "RULE-FACT-301",
            "RULE-INT-311/321",
            "RULE-THM-311",
        ),
        standards=("UN R13-H/R79/R63", "GB 7063", "FMVSS 105/126"),
    ),
    "drive": DomainDetail(
        domain_id="drive",
        chinese_name="动力",
        responsibility=(
            "电机、逆变器、减速器、电驱桥、四驱/扭矩矢量、动力性、电驱效率、NVH、悬置接口、"
            "热损耗与扭矩安全。"
        ),
        parameter_bands=(
            "峰值功率 100–350 kW",
            "持续功率为峰值的 40–60 %",
            "峰值扭矩 200–500 N·m",
            "最高转速 16000–20000 rpm；基速 4000–6000 rpm",
            "减速比 8–12:1",
            "峰值效率 95–97 %；循环平均效率 88–93 %",
        ),
        interfaces=(
            "energy: 峰值放电功率、电压平台、持续功率与 C-rate",
            "mass: 整备质量、GVW 与驱动轴荷",
            "body: 前后舱电驱包络与悬置点",
            "chassis: 半轴、差速器、轮胎附着与悬置",
            "thermal: 冷却能力与温度窗口",
            "ee/adas: 逆变器控制、HVIL 与纵向扭矩请求",
        ),
        self_checks=(
            "电池功率闭合且电压平台唯一",
            "轮端扭矩与附着极限同时成立",
            "持续功率与热负荷匹配",
            "循环效率口径与能耗模型一致",
            "不宣称电池、结构或热系统结论",
        ),
        rule_ids=(
            "RULE-PWR-401/402/311/312",
            "RULE-THM-401",
            "RULE-FACT-401",
            "RULE-PKG-151/311",
            "RULE-INT-411/421",
        ),
        standards=("ISO 26262", "ISO 21448", "UN R100"),
    ),
    "energy": DomainDetail(
        domain_id="energy",
        chinese_name="能量与充电",
        responsibility=(
            "电池系统、高压架构、OBC/DC 快充、能量管理、可用能量与续航、热接口、热扩散防护、"
            "碰撞断电、底部防护、包体安装与密封。"
        ),
        parameter_bands=(
            "可用能量 40–120 kWh；可用窗口 90–96 %",
            "包体质量 300–800 kg",
            "质量能量密度 140–220 Wh/kg；体积能量密度 250–400 Wh/L",
            "包体高度 100–170 mm",
            "电压平台 350–400 V 或 600–800 V",
            "峰值快充功率 50–150 kW 或 200–350 kW",
        ),
        interfaces=(
            "body: 地板下包络、离地间隙、安装点、防护与充电口",
            "chassis: 轴荷目标、安装硬点与副车架空间",
            "drive: 峰值电功率、电压平台与效率地图",
            "thermal: 冷却加热能力、温度窗与快充热管理",
            "ee: BMS 通信、充电控制、OBC/DC-DC 与 12V",
            "mass: 包体质量确认与轴荷",
        ),
        self_checks=(
            "续航口径与工况明确",
            "电压平台唯一",
            "离地间隙按满载口径",
            "快充区间按 10–80% 表达",
            "法规只写风险与检查项",
            "冷却需求量化并避免重复计重",
        ),
        rule_ids=(
            "RULE-PKG-101/102",
            "RULE-SAF-101",
            "RULE-THM-501/502",
            "RULE-REG-501",
            "RULE-PWR-401/402",
            "RULE-INT-511",
            "RULE-PWR-511",
        ),
        standards=("GB 38031", "UN R100", "GB/T 27930", "ISO 15118"),
    ),
    "ee": DomainDetail(
        domain_id="ee",
        chinese_name="电子电气与软件",
        responsibility=(
            "E/E 架构、车载网络、电源分配、计算平台、软件平台、OTA 与诊断、功能安全/SOTIF 接口、"
            "网络安全、线束拓扑与质量、传感器/执行器接口。"
        ),
        parameter_bands=(
            "ECU 数量 70–100 向 20–40 收敛",
            "区域控制器 4–6 个；HPC 1–2 个",
            "CAN FD 2 Mbit/s",
            "车载以太网 100M/1G/10G bit/s",
            "链路带宽余量 ≥30 %",
            "线控执行时延 ≤10 ms",
            "线束质量 20–40 kg",
        ),
        interfaces=(
            "adas: 传感器清单、数据率、算力与冗余",
            "chassis: 线控接口、时延与安全状态",
            "drive: 电驱控制与扭矩安全",
            "energy: HV→12V、充电通信与 BMS",
            "thermal: 热执行器与传感器接口",
            "body: 灯光、门锁、雨刮负载与维修可达性",
        ),
        self_checks=(
            "带宽预算保留 30% 余量",
            "L3 声明覆盖电源/通信/执行冗余",
            "静态电流有核算口径",
            "线束质量与 mass 贡献一致",
            "只输出安全需求，不宣称合规",
        ),
        rule_ids=(
            "RULE-INT-701/311/411/421/511",
            "RULE-PWR-511",
            "RULE-FACT-101",
            "RULE-VEH-811",
        ),
        standards=("ISO 26262", "ISO/SAE 21434", "UN R155/R156"),
    ),
    "thermal": DomainDetail(
        domain_id="thermal",
        chinese_name="热管理",
        responsibility=(
            "电池/电驱/HVAC/充电热管理、热泵/PTC/余热回收、冷却液回路、热策略边界、"
            "热仿真与测试需求。"
        ),
        parameter_bands=(
            "电芯工作窗口 15–35 °C；包内温差 ≤5 K",
            "座舱制冷 5–8 kW",
            "PTC 制热 4–6 kW；热泵 COP 2–3",
            "散热器能力 10–30 kW",
            "冷却液流量 10–30 L/min",
            "逆变器结温上限 150–175 °C",
        ),
        interfaces=(
            "energy: 电池热负荷、温度窗与热扩散防护",
            "drive: 电机/逆变器损耗与冷却边界",
            "ee: OBC/DC-DC/域控热负荷与控制",
            "body: 前端开口、格栅、底部气流与隔热",
            "interior: HVAC 风量、出风温度与除霜",
            "chassis: 制动热负荷与轮边空间",
        ),
        self_checks=(
            "每个热负荷声明带工况与来源",
            "温度窗引用 energy 输入",
            "低温衰减与续航影响明确",
            "前端风量需求量化",
            "热扩散只写抑制与验证",
            "单点失效与维修性声明",
        ),
        rule_ids=(
            "RULE-THM-501/502/401/311",
            "RULE-PKG-121",
            "RULE-INT-121",
            "RULE-PWR-401",
        ),
        standards=("GB 38031", "ISO 26262", "SAE J1517"),
    ),
    "adas": DomainDetail(
        domain_id="adas",
        chinese_name="智驾与自动驾驶",
        responsibility=(
            "L0–L3/泊车功能、传感器套件、感知融合需求、规划控制边界、ODD、人机共驾、冗余概念、"
            "DSSAD、法规检查项与 SOTIF。"
        ),
        parameter_bands=(
            "前视摄像头 8MP / 120–150°；帧率 30–60 fps",
            "前向雷达 77/79 GHz / 200–300 m",
            "激光雷达 150–250 m",
            "算力 L2 10–100 TOPS；L2+ 100–300；L3 300–500+",
            "计算功耗 50–300 W",
            "感知到执行时延 ≤100 ms",
            "L3 ODD 速度 60–130 km/h",
        ),
        interfaces=(
            "ee: 算力、带宽、电源冗余与 OTA 安全",
            "chassis: 线控转向/制动、响应与冗余",
            "drive: 扭矩请求与响应",
            "body: 传感器安装、FOV 与清洁",
            "interior: HMI、DMS 与接管提示",
            "thermal/energy: 加热/散热预算与功耗对续航影响",
        ),
        self_checks=(
            "等级、ODD、MRM 与冗余闭环",
            "360° 覆盖与失效降级说明",
            "算力、带宽与功耗余量",
            "纵横控制接口定义",
            "法规只写检查项",
            "传感器加热与散热需求移交",
        ),
        rule_ids=(
            "RULE-INT-311/321/421",
            "RULE-PWR-701/INT-701",
            "RULE-REG-701/321",
            "RULE-THM-711",
            "RULE-VEH-811",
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
