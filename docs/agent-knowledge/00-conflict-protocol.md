# 00 跨域冲突协议（所有 Layer / Property Agent 共用）

> 适用：8 个技术层 Agent 并发输出 `LayerAssessment` 之后，由编排器统一执行的冲突检测、冲突报告、
> 定向再生与收敛判定。设计原则与规格一致：**Python 控制流程，LLM 生成与推理，工程工具计算，
> 专家最终批准**。Agent 只负责声明与重述，冲突的判定权在确定性规则引擎。

---

## 1. 目标与非目标

目标：

1. 并发扇出后，用同一套规则检查所有领域输出之间的**事实矛盾、空间干涉、预算超限、假设断裂、
   法规风险、接口缺失、成熟度时序、未决权衡**。
2. 对每个冲突给出**可审计、可复现的冲突原因**：谁与谁、关于哪个量、各自声明值、违反哪条规则、
   偏差多少、后果是什么、要求谁改什么。
3. 只让**受影响的领域**再生，未冲突领域的输出冻结，保证成本可控、轮次有界。

非目标：

- 不让 LLM 自行决定冲突是否成立（判定是纯规则）。
- 不让 LLM 做注册工程指标的计算（质量/续航/热平衡等由确定性工具输出）。
- 不追求"消灭所有分歧"：工程权衡（C8）必须被记录成决策，而不是靠循环消除。

---

## 2. 冲突分类（C1–C10）

| 类别 | 代码 | 定义 | 典型例子 | 处理方式 |
|---|---|---|---|---|
| 事实矛盾 | `C1_FACT_CONTRADICTION` | 同一共享事实被两个域声明为超出容差的不同值 | body 声称轴距 2900 mm，chassis 声称 2800 mm | 确定谁是所有者；非所有者改为引用或删除声明 |
| 包络干涉 | `C2_PACKAGE_INTERFERENCE` | 两个域的空间包络重叠或最小间隙不足 | 电池包顶面高于地板目标；轮跳包络超出轮罩 | 给出间隙校核；一方或双方重述布置方案 |
| 预算超限 | `C3_BUDGET_OVERFLOW` | 各域增量之和超出车辆级预算 | 质量增量 +6%，目标 +3%；热负荷 > 散热能力 | 按优先级削减；或申请预算变更（决策记录） |
| 依赖假设不成立 | `C4_DEPENDENCY_MISMATCH` | A 域方案成立依赖 B 域的假设，B 未提供或给出相反值 | thermal 假设 4C 快充，energy 只支持 2.5C | 对齐假设账本；不成立时重述方案 |
| 法规/安全冲突 | `C5_REGULATORY_SAFETY` | 违反法规、准入、功能安全或热失控安全硬约束 | L3 宣称无制动冗余；电池包无热扩散证据 | 不可磋商；直接 BLOCKER，必要时升级 |
| 接口缺失 | `C6_INTERFACE_GAP` | 需要的硬点、端口、风道、带宽、安装空间未定义 | 车身无 e-axle 悬置点；EE 无传感器带宽预算 | 补接口或重述接口依赖 |
| 成熟度时序 | `C7_MATURITY_TIMING` | TRL/长周期项与 SOP、变体政策不匹配 | bold 变体用 TRL 3 固态电池，SOP 2028 | 按变体政策降级/换方案或写入风险接受 |
| 未决权衡 | `C8_TRADEOFF_UNRESOLVED` | 双方均可行但物理上互斥，缺决策 | 低 Cd 诉求 vs 散热进风面积；低坐姿 vs 电池厚度 | **不循环**：生成 Trade-off Record，升级决策 |
| 单位/口径不一致 | `C9_UNIT_BASELINE` | 单位、基准、测试循环不一致 | mm vs m；整备 vs 满载；CLTC vs WLTP | 归一化后重检；仍不一致则 C1 |
| 复用/成本矛盾 | `C10_REUSE_COST_INCONSISTENCY` | 模块复用/新增声明与成本、COP 结论矛盾 | body 声称门板沿用，cost 按全新模具计 | 以模块主数据为准，重述 COP/成本 |

**严重度定义**（写进 `severity` 字段）：

| 严重度 | 判定 | 对流程的影响 |
|---|---|---|
| `BLOCKER` | 法规/安全/物理不可能；或 C3 超限 > 10% | 必须再生；两轮未决升级专家 |
| `MAJOR` | C3 超限 3–10%；关键硬点/接口不可行；C4 关键假设断裂 | 必须再生；一轮未决降级处理并保留 |
| `MINOR` | C3 超限 0–3%；口径偏差；可用标注解决 | 可仲裁说明后放行（属性 CONDITIONAL） |
| `INFO` | 叙述不一致、无量化影响 | 仅记录审计日志 |

默认容差（可在 `conflict_rules.yaml` 按规则覆盖）：

- 共享事实数值：±2%（尺寸类 ±5 mm）
- 包络最小静态间隙：8 mm；动态（轮跳/转向/载荷）间隙：10 mm
- 质量预算：目标 +3% 内为 MINOR，+3~10% 为 MAJOR，>10% 为 BLOCKER
- 能耗/续航：假设偏差 ±3% 触发核对；续航低于目标 2% 内 MINOR
- 成本/MEK：±2% 核对；超 5% MAJOR；超 10% BLOCKER（按项目配置）
- 热：峰值负荷超出散热能力 0–5% MINOR，5–15% MAJOR，>15% BLOCKER

---

## 3. 通用冲突意识（注入每个领域 Agent）

每个子 Agent 在返回前自检：

1. 我声明了哪些**共享事实**？这些事实的所有者是不是我（§4）？不是则只能写"引用/依赖"，
   不得写成独立结论。
2. 我的方案依赖哪些**外部假设**（电压平台、充电倍率、Cd 值、质量目标、热负荷、带宽、法规清单）？
   是否在 `summary` 或 `property_impacts` 中显式列出？缺失依赖 = 未来 C4。
3. 我的数值是否自带**单位与口径**（mm/kW/kWh/Nm/%；整备/满载；可用/总能量）？
4. 我是否与其他域共享了**同一个物理空间**（轮罩、前舱、地板下、顶棚、仪表板、后端）？
   是否给出最小间隙方向？
5. 我是否在承诺**法规/安全结论**？概念阶段只能输出"检查项/证据需求"，不能输出"合规"。
6. 我是否把**权衡**写成了结论？含糊的"兼顾"是 C8 的温床；必须写清取舍方向与代价。

禁止行为（与 §4 单一事实所有者表一致）：假设其它域的结果、改写或推断上游未交接的数值、
替其它域做结论、把上游交接值当作 evidence 引用、编造数值目标。

允许行为：消费上游在本轮 handoff 中显式交接的数值，并在 claims 中以 `upstream:<上游 subject>`
标明来源；上游未交接的域一律按 UNKNOWN 处理，不得自行补齐。该引用只是"转述所有者已声明的值"，
不构成对上游的结论背书。转述必须原值转述（数值不得改写），且只允许一跳：写成
`upstream:upstream:...` 等于让中间域二次交接同一事实，而它并无该事实的所有权。

---

## 4. 单一事实所有者表（Single Source of Truth）

| 共享事实 | 所有者 domain_id | 允许他人使用的方式 |
|---|---|---|
| 整车外廓、轴距、轮距、前后悬、最小离地间隙（空/满载） | `body`（前提冻结后） | 引用冻结值；chassis/energy 可提出约束需求 |
| 上车体 H 点、H30 坐高、头部/肩部/肘部空间、座椅行程 | `interior` | 引用；body 提供结构可行域 |
| 悬架硬点、轮胎规格、轮距/轴距实现、转弯半径 | `chassis` | 车身/能量引用为硬点输入 |
| 电池可用能量、额定电压平台、峰值充放电功率、电芯化学 | `energy` | 其它域只能引用，不得改写 |
| 电机峰值/持续功率、扭矩、传动比、效率假设 | `drive` | energy 据此校核放电功率；thermal 据此校核热负荷 |
| 计算平台、网络拓扑、带宽预算、12V/48V 负载预算 | `ee` | adas 引用算力/带宽；thermal 引用热耗 |
| 热负荷清单、散热能力、冷却回路温度窗 | `thermal` | 各域只提交负荷，不宣称散热结论 |
| 传感器套件、自动化等级、ODD、冗余策略 | `adas` | ee/body/chassis 引用为约束 |
| 整备质量、轴荷分配、质量增量汇总 | 属性 `mass`（由工具输出） | 各域只提交增量，不汇总 |
| CdA、滚阻、传动效率、热管理能耗等能耗因子 | 分别 body/chassis/drive/thermal 提交，属性 `efficiency_range` 汇总 | 汇总结果以确定性工具为准 |
| MEK、成本增量、投资、COP | 属性 `cost_mek` / `investment` / `cop` | 各域只提交成本增量与模块复用声明 |
| 法规目标市场与版本 | Brief 前提 | 所有域引用同一清单 |

**判定原则：**

- 非所有者声明与所有者不一致 → `C1`，默认改非所有者。
- 所有者未声明而他人依赖 → `C6`（接口缺失），不是 C1。
- 两个所有者都对同一物理量有"实现权"（如离地间隙：body 外廓 vs energy 电池底部 vs chassis
  副车架），拆成**分解式规则**（见 RULE-PKG-101/102），由规则检查不等式而不是等式。

---

## 5. 检测机制

### 5.1 两阶段流水线

```
LayerAssessment[] ──claim_extractor──> ClaimLedger[] ──rule_engine──> ConflictReport
                        (可选, 推理档)                 (确定性)
```

- **ClaimLedger（声明账本）**：把每个领域的 `summary` 与 `property_impacts` 解析为结构化声明：
  `{domain, subject, value, unit, baseline, evidence_class, confidence, source_ids, statement, origin}`。
  `origin` 取 `self`（本域声明）或 `upstream:<上游 subject>`（转述上游交接值）；规则引擎据 `origin`
  跳过"转述"声明的 C1 判定——转述不是第二次声明，值不一致时应先查交接记录，而不是把下游判成
  事实矛盾。缺少 `origin` 的账本会把转述当成本域独立结论，制造假 C1。
  实现方式二选一：
  - 推荐：扩展 `LayerAssessment` 增加 `claims: list[Claim]`（需改 schema 与 prompt）；
  - 兼容现状：用推理档模型做一次"只提取、不推断"的抽取调用，输出 JSON，原输出不改。
- **Rule Engine（规则引擎）**：加载 `conflict_rules.yaml`，对 `ClaimLedger` 与 Brief 前提执行
  运算符求值（`eq/ne/gte/lte/gt/lt/between/sum_le/overlap/min_gap/implies/consistency`）。
  规则引擎不做单位换算之外的任何推断；单位换算表集中在规则文件 `units` 段。

### 5.2 规则数据结构

```yaml
- id: RULE-PKG-102
  category: C2_PACKAGE_INTERFERENCE
  severity: BLOCKER
  domains: [body, energy]
  subject: battery_pack_ground_clearance
  relation: "energy.pack_bottom_z_mm - premise.ride_height_offset_mm >= premise.min_ground_clearance_mm"
  tolerance: {abs_mm: 0}
  standard_ref: "整车通过性要求（项目前提）"
  on_missing: C6_INTERFACE_GAP      # 任一声明缺失时的降级类别
  reason_template: >-
    电池包底部高度 {energy.pack_bottom_z_mm} mm 相对最小离地间隙要求
    {premise.min_ground_clearance_mm} mm 不足 {delta_mm} mm
  resolution_options:
    - "energy: 减薄电池包（CTP/CTC、电芯高度）或抬高车身"
    - "chassis: 评估悬架高度与通过性影响"
    - "body: 复核外廓与离地间隙前提"
  regeneration:
    energy: "在给定离地间隙与地板目标内重述电池包 Z 向布置与厚度上限"
    body: "确认满载/空载离地间隙与外廓前提，给出可支撑的电池舱底面高度"
```

### 5.3 评估顺序（重要）

1. **单位与口径归一化**（C9 优先，避免假冲突）。
2. **前提校验**：任何声明违反 Brief 冻结前提 → BLOCKER（前提不可被 Agent 改写）。
3. **事实所有者一致性**（C1）。
4. **空间包络**（C2，需要 `min_gap` 语义，仅在有共同坐标系声明时启用；否则降级为 C6 并列出缺失坐标）。
5. **预算求和**（C3：质量/成本/热/功率/带宽/算力/电流）。
6. **依赖/法规/时序**（C4/C5/C7）。
7. **权衡识别**（C8：输出 Trade-off Record，不进入再生循环）。
8. **复用/成本一致性**（C10）。

---

## 6. 冲突报告（“具体的冲突原因”格式）

### 6.1 冲突原因五要素（必须齐全）

1. **主体**：涉及哪些 domain、各自的原话声明（含 evidence_class、confidence、source_ids）。
2. **对象**：冲突的参数/空间/预算项（subject + 单位 + 口径）。
3. **规则**：rule_id、关系式、阈值、容差、标准/前提出处。
4. **偏差**：delta 或 ratio（超限多少、差多少毫米、超预算百分比）。
5. **后果与动作**：对哪个属性/目标/法规造成什么影响；要求每个相关 Agent 做什么。

缺任意一项的冲突报告视为无效，不得触发再生。

### 6.2 JSON 示例

```json
{
  "report_id": "CFR-2026-12-01-001",
  "round": 1,
  "concept_id": "demo-concept",
  "concept_version": "brief-v3",
  "conflicts": [
    {
      "conflict_id": "CF-001",
      "rule_id": "RULE-PKG-102",
      "category": "C2_PACKAGE_INTERFERENCE",
      "severity": "BLOCKER",
      "domains": ["body", "energy"],
      "subject": "battery_pack_ground_clearance",
      "claims": {
        "body": {
          "statement": "满载最小离地间隙 120 mm，电池舱底面按外廓前提布置",
          "value": 120, "unit": "mm", "baseline": "GVW",
          "evidence_class": "ASSUMED", "confidence": "MEDIUM", "source_ids": []
        },
        "energy": {
          "statement": "电池包厚度 145 mm，包底位于地板下 95 mm",
          "value": 95, "unit": "mm", "baseline": "空载",
          "evidence_class": "ASSUMED", "confidence": "LOW", "source_ids": ["ev-batt-02"]
        }
      },
      "required_relation": "pack_bottom_clearance >= 120 mm @GVW",
      "delta": -25,
      "why": "电池包 Z 向厚度与离地间隙前提不能同时满足；能量域按空载申报，口径亦不一致（C9 同步触发）",
      "impact": "通过性/底部碰撞安全不满足；若抬高车身将传导到 H30、Cd 与上下车便利性",
      "resolution_options": [
        "energy 采用 CTP/CTC 压缩包体至 <=120 mm 并重述",
        "body 复核离地间隙前提（需决策记录，涉及通过性目标）",
        "chassis 调整悬架高度（影响姿态与风阻）"
      ],
      "regeneration": {
        "energy": "在包底离地间隙 >=120 mm@GVW、地板目标不变的前提下重述电池包布置；给出厚度上限与能量密度假设",
        "body": "确认离地间隙口径（空载/满载）与电池舱底面可行高度，标注 ASSUMED 依据"
      }
    }
  ],
  "summary": {"BLOCKER": 1, "MAJOR": 0, "MINOR": 0, "INFO": 0, "OPEN_TRADEOFFS": 0},
  "decision": "REGENERATE",
  "next_actions": ["rerun:energy", "rerun:body"],
  "unaffected_domains": ["chassis", "interior", "drive", "ee", "thermal", "adas"]
}
```

### 6.3 Trade-off Record（C8 专用，不触发再生）

```json
{
  "tradeoff_id": "TO-001",
  "rule_id": "RULE-AERO-121",
  "domains": ["body", "thermal"],
  "subject": "前脸进风面积 vs Cd",
  "positions": {
    "body": "AGS 关闭时 Cd 0.235，需要进风面积 <=0.18 m²",
    "thermal": "45°C 爬坡+快充工况需要进风面积 >=0.24 m² 才能满足散热"
  },
  "options": [
    {"option": "增大进风+高效风扇", "cost": "+80 CNY, +2% 风扇功耗", "delta_cd": "+0.006", "delta_range": "-3 km"},
    {"option": "提高冷却液温差/加大换热器", "cost": "+150 CNY", "delta_cd": "0", "risk": "热裕度下降"}
  ],
  "decision": "PENDING_EXPERT",
  "owner": "vehicle_architect",
  "affected_properties": ["efficiency_range", "cost_mek"]
}
```

---

## 7. 再生与收敛协议

### 7.1 流程

```
fanout(8 domains) -> collect -> normalize -> detect
   ├─ 无 BLOCKER/MAJOR/（C8 已记录） -> PASS -> property agents
   └─ 有 -> 按 (rule, subject) 聚类 -> 仲裁方向 -> 生成再生指令（仅相关域）
             -> round += 1；受影响域重跑（未受影响域冻结）
             -> 重新检测（相同规则重复命中 > 2 次则强制升级）
```

### 7.2 仲裁优先级（默认，可由项目配置覆盖）

1. 法规/准入（C5）
2. 安全（碰撞、HV、功能安全、热扩散）
3. 硬点与包络（C2/C6）
4. 车辆级性能目标（质量、续航、效率）
5. 成本/投资/COP（C3/C10）
6. 成熟度与时间（C7）

说明：优先级用于**在多解冲突中选方向**，不是判断谁"对"。C8 永远走决策记录，不进循环。

### 7.3 再生指令模板（定向下发，逐条对应冲突）

```
[CONFLICT_REGENERATION]
conflict_id: CF-001
rule_id: RULE-PKG-102
你的上一版声明: {subject} = {value} {unit}（{baseline}，{evidence_class}/{confidence}）
冲突方 {other_domain}: {subject} = {other_value} {unit}（{baseline}）
违反规则: {relation}，阈值 {threshold}（出处：{standard_ref}）
偏差: {delta}
必须处理: 调整声明 / 提供证据 / 明确标注 UNKNOWN / 提出替代方案（四选一）
边界: 不得改变冻结前提 {premises}；不得引用其它域内部输出作为证据
输出: 保持 LayerAssessment 原 schema；在 summary 明确与冲突方对齐后的接口值
```

### 7.4 收敛判据

- 第 r 轮结束后：`BLOCKER == 0` 且 `MAJOR == 0` → 收敛。
- 最多 3 轮。若同一 `rule_id + subject` 连续命中 ≥2 轮 → 直接升级。
- 未收敛的冲突标记 `OPEN_CONFLICT`，随属性评估一起交给 Expert Gate；属性 Agent 必须
  保留冲突（`CONDITIONAL`/`FAIL` + `critical_risks`），不得静默关闭。
- 每轮记录：冲突数、消解数、新增数、再生域、耗时、token 成本（可观测性要求）。

### 7.5 防抖动（Anti-oscillation）

- 每轮只允许**单向收敛**：已冻结的域不得因其它域重述而被反向改写；确需改动的，必须产生
  新的 `conflict_id` 与显式理由。
- 同一事实只有一个 owner 可改；非 owner 只能"对齐"。
- 再生温度固定为 0（现有 provider 已固定），指令内不得含开放式创作请求。

---

## 8. 规则清单总索引

完整可执行定义见 [conflict_rules.yaml](conflict_rules.yaml)。按域对索引：

| 域对 | 规则 ID |
|---|---|
| body ↔ energy | RULE-PKG-101/102/103/104、RULE-SAF-101、RULE-FACT-101 |
| body ↔ chassis | RULE-PKG-111/112/113/114、RULE-REG-111 |
| body ↔ thermal | RULE-PKG-121、RULE-AERO-121、RULE-INT-121 |
| body ↔ adas | RULE-PKG-131、RULE-REG-131 |
| body ↔ interior | RULE-PKG-141/142 |
| body ↔ drive | RULE-PKG-151 |
| body ↔ ee | RULE-INT-151 |
| interior ↔ energy | RULE-PKG-201/202 |
| interior ↔ chassis | RULE-PKG-211 |
| interior ↔ thermal | RULE-INT-211/212 |
| interior ↔ ee | RULE-INT-221 |
| interior ↔ adas | RULE-PKG-231 |
| interior ↔ body | RULE-PKG-241 |
| chassis ↔ energy | RULE-FACT-301、RULE-PKG-301、RULE-PWR-301 |
| chassis ↔ drive | RULE-PWR-311/312、RULE-PKG-311 |
| chassis ↔ thermal | RULE-THM-311 |
| chassis ↔ ee | RULE-INT-311 |
| chassis ↔ adas | RULE-INT-321、RULE-REG-321 |
| drive ↔ energy | RULE-PWR-401/402、RULE-THM-401、RULE-FACT-401 |
| drive ↔ ee | RULE-INT-411 |
| drive ↔ adas | RULE-INT-421 |
| energy ↔ thermal | RULE-THM-501/502、RULE-REG-501 |
| energy ↔ ee | RULE-INT-511、RULE-PWR-511 |
| ee ↔ thermal | RULE-THM-601/602 |
| ee ↔ adas | RULE-PWR-701、RULE-INT-701、RULE-REG-701 |
| thermal ↔ adas | RULE-THM-711 |
| 车辆级（属性） | RULE-VEH-801 … RULE-VEH-812 |

---

## 9. 与属性 Agent 的衔接

- 属性 Agent 不重新判定冲突，只**消费** `ConflictReport`：
  - `OPEN_CONFLICT` 必须在 `aggregation_summary` 中被引用；
  - 对应属性最高只能 `CONDITIONAL`（BLOCKER 相关则 `FAIL`），并写入 `critical_risks`；
  - `missing_information` 必须包含导致 `INSUFFICIENT_INFORMATION` 的缺失声明。
- 质量汇总只加各域**提交的增量**，禁止 Agent 自行加减或换算整备质量。
- 续航/能耗只引用确定性工具结果；Agent 只能检查因子（CdA、质量、滚阻、辅耗、效率）的
  口径一致性（RULE-VEH-802）。

---

## 10. 反模式（禁止做法）

1. 让 LLM 判断"两个方案是否冲突"而不落规则 → 不可复现、不可审计。
2. 用自由文本 summary 直接做数值比对 → 先抽声明账本。
3. 冲突时让全部 8 个域重跑 → 成本失控且引入新抖动；只重跑相关域。
4. 把 C8 权衡当冲突循环 → 永不收敛；必须落决策记录。
5. 缺证据时默认"无冲突" → 应为 C6/C4 或属性 `INSUFFICIENT_INFORMATION`。
6. 冲突报告只写"存在冲突"而不写五要素 → 无效报告，不得触发再生。
7. 再生时允许 Agent 修改冻结前提 → 直接 BLOCKER（前提只属于 Brief）。
