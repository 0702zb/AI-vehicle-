# 09 Property Agent 规则与聚合协议

> 属主：8 个属性 Agent（`mass`、`package_space`、`efficiency_range`、`cost_mek`、
> `investment`、`safety_regulation`、`cop_rate`、`timeline_maturity`）。
> 代码现状：`PROPERTY_RUBRICS` 已注册前 4 个；后 4 个按本文件接入。
> 属性 Agent 是跨域评估者，不是设计者：不重写 Layer 结论，不自行计算注册指标。

> **v2.0 口径变更**：确定性规则表（`conflict_rules.yaml`）只校核
> `vehicle-kpis.yaml` 中的 24 项整车关键指标，共 14 条规则（见
> [00-conflict-protocol](00-conflict-protocol.md) §8）。本文件中的 `RULE-VEH-*`、
> `RULE-THM-*` 等编号是属性评估的**口径提示与评分依据**，不再作为可执行规则存在；
> 属性 Agent 消费的 `ConflictReport` 只含 v2.0 的 14 条规则结果。

## 1 共同输入与边界

**输入**
- 冻结概念前提（Brief / Concept Premises）：目标值、变体政策、法规清单。
- 全部 Layer Assessments（各域 `summary` + `property_impacts`）。
- 注册的确定性工具结果（DVP/CAE/成本工具），带版本与基准。
- 检索证据（带 `evidence_id` / `version` / `context_manifest_hash`）。

**边界**
- 缺失贡献 ≠ 0；缺失必须写入 `missing_information`。
- 不虚构目标、基准、来源；无目标即 `INSUFFICIENT_INFORMATION`。
- 冲突必须保留并解释，不得"和稀泥"取平均。
- 所有数值必须可追溯到 Layer 记录、工具输出或冻结前提。

## 2 通用聚合协议（所有属性 Agent）

### 2.1 六步流程

1. **抽取**：从各 Layer Assessment 抽取与本品相关的 `property_impacts`，生成
   Claim 清单（layer_id、property_id、方向、量级、证据等级、来源）。
2. **归一**：统一单位（kg / mm / kWh/100km / CNY / %）与基准（curb / GVW /
    CLTC / WLTP / 含税/不含税），不一致即 C9（RULE-VEH-802 同类）。
3. **去重**：按 SSOT 识别重复计重（见 2.2）；同一对象只计一次。
4. **聚合**：方向一致则求和/取最严；方向冲突则保留双向并与 `00-conflict-protocol`
   C8 记录权衡，禁止强行抵消。
5. **对照**：与冻结目标比较，应用属性容差（质量 +3%、续航 -2%、成本 +2%，
   见 `conflict_rules.yaml`）。
6. **裁决**：按属性规则给出 `PASS / CONDITIONAL / FAIL / INSUFFICIENT_INFORMATION`，
   并写 `confidence`（ASSUMED/UNKNOWN 证据默认 LOW）。

### 2.2 单点事实源（SSOT）与重复计重

| 事实 | 唯一属主 | 属性 Agent 的处理 |
|---|---|---|
| 整车质量/轴荷 | `mass` | 引用，不从各域重复求和 |
| 包体质量/能量 | `energy` | 计入 mass 的"能量域贡献"，不重复计入 body |
| 白车身/闭合件质量 | `body` | 计入 mass 的"车身贡献" |
| 底盘质量 | `chassis` | 计入 mass 的"底盘贡献" |
| 电驱/逆变器质量 | `drive` | 计入 mass 的"电驱贡献" |
| 线束质量 | `ee` | 计入 mass 的"EE 贡献" |
| 热管理质量 | `thermal` | 计入 mass 的"热管理贡献" |
| CdA | `body` | efficiency 直接引用，不自行重算 |
| 滚阻/轮径 | `chassis` | efficiency 引用 |
| 循环效率 | `drive` | efficiency 引用（偏差 >3% 触发 RULE-VEH-802） |
| 辅耗（空调/热） | `thermal` | efficiency 引用 |
| 电池可用能量 | `energy` | efficiency/range 引用 |
| 充电功率/时间 | `energy` | 补能评估引用 |
| 模具/材料/工时成本 | 各域 | cost 按域汇总，避免同一零件双计 |
| 复用率/变更模块 | 各域 | COP 按模块清单核算 |
| TRL/ SOP 风险 | 各域 | timeline 取最低 TRL |

### 2.3 证据等级与置信度

- `VERIFIED`：冻结工具结果/试验数据（概念阶段罕见）。
- `INFERRED`：由冻结前提推导且可复核。
- `ASSUMED`：工程判断，必须写假设与适用条件。
- `UNKNOWN`：无信息，必须进入 `missing_information`。
- 置信度：`HIGH` 仅当有 VERIFIED 来源；`MEDIUM` 需多条一致 INFERRED；
  其余 `LOW`。属性 `confidence` 取所依赖 Claim 的最低档。

### 2.4 裁决规则（统一解释）

| 裁决 | 含义 |
|---|---|
| PASS | 有验证证据且满足目标（含容差） |
| CONDITIONAL | 依赖未闭环假设、抵消措施或后续验证 |
| FAIL | 有验证证据表明违反目标 |
| INSUFFICIENT_INFORMATION | 目标缺失、关键证据缺失、或法规清单未冻结 |

概念阶段（文字概念、无 CAE/试验）绝大多数应为 `CONDITIONAL` 或
`INSUFFICIENT_INFORMATION`，禁止输出 `PASS` 除非有冻结工具结果。

## 3 各属性 Agent 规则

### 3.1 Mass（`mass`，已注册）

- 目标：整车质量增量与目标偏差；聚合各域质量贡献。
- 聚合：按 SSOT 求和；区分 curb / GVW；轴荷分配交 chassis 确认。
- 冲突规则：RULE-VEH-801（增量 ≤ 目标 +3%）；域内 RULE-PKG-* 若引起质量变化
  需在 Claim 中标注。
- 典型冲突：轻量化 vs 碰撞安全（body）、电池能量 vs 质量（energy）、
  热管理/线束增量（thermal/ee）。
- 裁决：有工具称重/仿真 → PASS/FAIL；仅文字估算 → CONDITIONAL；
  无目标 → INSUFFICIENT_INFORMATION。

### 3.2 Package & Space（`package_space`，已注册）

- 目标：空间、硬点、间隙是否满足；聚合各域包络需求。
- 聚合：按 SAE J1100 口径（H30/H61/W3/W31/L99 等）统一；硬点以整车坐标系为准。
- 冲突规则：RULE-PKG-101..104、111..114、121、131、141/142、201/202、231、241
  （见 `conflict_rules.yaml`）。
- 典型冲突：包体厚度 vs 离地/坐姿（energy/body）、轮罩 vs 轮包络（chassis）、
  前端开口 vs 造型（body/thermal）、2+1 布局 vs 后排臀宽（interior）。
- 裁决：有布置硬点/间隙报告 → PASS/FAIL；仅概念描述 → CONDITIONAL。

### 3.3 Efficiency & Range（`efficiency_range`，已注册）

- 目标：循环能耗与续航目标；聚合 CdA、质量、滚阻、辅耗、效率因子。
- 聚合：续航 = 可用能量 ÷ 循环能耗；工况口径必须一致（CLTC vs WLTP）。
- 冲突规则：RULE-VEH-802（能耗因子一致性 ±3%）、RULE-VEH-803（续航 ≥ 目标 -2%）、
  RULE-VEH-809（最高车速功率平衡，与 drive/body/mass 联合）。
- 典型冲突：低风阻 vs 造型/进气（body/thermal）、轻量化 vs 安全（body）、
  热泵 vs 成本/质量（thermal）、大电池 vs 质量（energy）。
- 裁决：工具结果 → PASS/FAIL；仅假设 → CONDITIONAL；无目标/工况 → II。

### 3.4 Cost vs. MEK（`cost_mek`，已注册）

- 目标：收集各域提交的成本增量，在同一基准与同一币种下汇总；**不做合规判定**。
- 聚合：按零件/模块清单汇总，区分一次性投资（模具/设备）与单车 BOM；
  只有 `per_vehicle` + `CNY` 才可相加，其它基准与币种照显但不进合计；
  缺成本依据记 `unknown` 并写明缺什么，不得记 0。
- 冲突规则（文档有、平台未实现）：RULE-VEH-804（增量 ≤ 目标 +2%）。
  平台当前没有任何字段承载 MEK 目标，该判据无法求值；合规判定留给该规则，
  本 rubric 只裁定**证据完整性**，不发布合规结论。
- 典型冲突：800V/激光雷达/热泵 vs 成本（energy/adas/thermal）、
  轻量化材料 vs 成本（body）、Zonal 架构 vs 线束降本（ee）。
- 裁决：`rubric_result` 必须取 `PropertyVerdictStatus` 的四个值
  （`PASS / CONDITIONAL / FAIL / INSUFFICIENT_INFORMATION`，`property_agent` 按此校验，
  不要写 `supported` 等 `ProposalStatus` 词）：
  - `PASS`：每个已声明的增量都带 value、basis 与币种；
  - `CONDITIONAL`：增量依赖有说明但未验证的成本基线；
  - `INSUFFICIENT_INFORMATION`：至少一个域无成本依据，或所依赖的上游为 `blocked`
    （缺就报缺，不得记 0）；
  - `FAIL` 不用于成本——没有 MEK 目标就没有可判的违规。
  与域证据状态（`ProposalStatus`）的映射固定在 `property_agent._status_to_verdict`：
  `supported → PASS`、`assumption → CONDITIONAL`、`unknown / blocked → INSUFFICIENT_INFORMATION`。
- 平台校验：域提交的 `property_id` 必须落在 `DOMAIN_SUBMITTABLE_PROPERTY_IDS`
  （运行时等于 `tuple(PROPERTY_RUBRICS)`，即 8 个注册 rubric：`mass`、`package_space`、
  `efficiency_range`、`cost_mek`、`investment`、`safety_regulation`、`cop_rate`、
  `timeline_maturity`）内，否则该域本轮记 `blocked`，理由里回显允许集合。
  提示词只是请求，后端校验才是契约——否则模型写成 `bom_cost` 时，成本行会从审批台上静默消失。
- 节点接入：`cost_mek` 与 `mass` 一起由 `property_agent.DEFAULT_PROPERTY_IDS` 默认执行
  （`create_property_agents_node` 按 rubric 逐个跑子节点，合并状态取最保守值，
  每条 rubric 的完整 trace 保留在 `coverage.property_agent_traces`）。其余 6 个 rubric 仍在
  rubric 表里可被 `property_check` 按需调用，但不参与默认链。

### 3.5 Investment（`investment`，待接入）

- 目标：一次性投资（模具、夹具、设备、研发、产线改造）与预算/回收期。
- 聚合：按域汇总投资项；与 cost_mek 的 BOM 成本严格区分，避免双计。
- 规则：无专用 VEH 规则；投资超预算时按 C3 记 MAJOR，提交专家门（Expert Gate）。
- 典型冲突：新平台 vs 复用（COP）、激光雷达/800V 产线投入 vs 销量假设、
  变体数量 vs 模具分摊。
- 裁决：有投资估算与预算 → PASS/FAIL；无预算 → II。

### 3.6 Safety & Regulation（`safety_regulation`，待接入）

- 目标：安全与法规检查项覆盖度、证据缺口、风险等级。
- 聚合：按目标市场法规清单（GB/ECE/FMVSS）逐项核对；概念阶段只输出
  "检查项 + 证据需求 + 风险"，不输出合规结论。
- 冲突规则：RULE-VEH-811（法规清单未冻结 → BLOCKER/II）、RULE-REG-501
  （热扩散宣称）、RULE-REG-321（底盘法规宣称）、RULE-REG-701（R155/R156）、
  RULE-INT-311（L3 冗余）。
- 典型冲突：造型/包络 vs 行人保护（body）、电池包 vs 底部防护（energy）、
  智驾功能 vs R157（adas）、成本 vs 安全件（cost_mek）。
- 裁决：清单完整且证据齐全 → PASS；有缺口 → CONDITIONAL；清单缺失 → II。

### 3.7 COP Rate（`cop_rate`，待接入）

- 目标：复用率/变更模块比例是否符合变体政策（conservative ≥80%、
  progressive 60–80%、bold <60% 需显式说明）。
- 聚合：按模块清单核算复用/改型/新增；变更模块需标注技术原理变化。
- 冲突规则：RULE-VEH-805（COP 变体下限）、RULE-VEH-812（变体差异化）。
- 典型冲突：新平台/新架构 vs 复用（ee/energy）、造型差异化 vs 共用件（body）、
  智驾硬件升级 vs 复用（adas）。
- 裁决：有模块清单与政策 → PASS/FAIL；无政策 → II。

### 3.8 Timeline & Maturity（`timeline_maturity`，待接入）

- 目标：SOP 可行性、TRL、关键路径与成熟度风险。
- 聚合：各域 TRL 取最低值；关键路径按长周期件（电池、芯片、激光雷达、
  新工艺）识别；量产时间与变体政策匹配。
- 冲突规则：RULE-VEH-806（TRL 变体下限：conservative ≥7、progressive ≥5、
  bold ≥3 且需成熟计划）。
- 典型冲突：800V/固态/激光雷达 TRL vs SOP（energy/adas）、
  新工艺（CTP/CTC、一体压铸）vs 产线改造（body）、Zonal 软件 vs 验证周期（ee）。
- 裁决：有 TRL 证据与计划 → PASS/FAIL；无 SOP/TRL 数据 → II。

## 4 属性层冲突检测顺序

1. 单位/基准一致性（C9）→ 2. 预算超限（C3）→ 3. 依赖不匹配（C4）→
4. 法规/安全（C5）→ 5. 接口缺口（C6）→ 6. 成熟度/时间（C7）→
7. 未决权衡（C8）→ 8. 变体政策（RULE-VEH-805/806/812）。

每轮属性聚合后输出：
- `aggregation_summary`（含一致与冲突）
- `target_comparison`（明确目标是否存在）
- `rubric_result` / `overall_verdict`
- `missing_information`（非空条件见协议）
- `confidence`

## 5 属性 ↔ 领域映射

| 属性 | 主要贡献域 | 关键规则 |
|---|---|---|
| mass | body, chassis, drive, energy, ee, thermal, interior, adas | RULE-VEH-801 |
| package_space | body, chassis, energy, interior, thermal, adas | RULE-PKG-* |
| efficiency_range | body, drive, energy, thermal, mass | RULE-VEH-802/803/809 |
| cost_mek | 全域 | RULE-VEH-804（未实现，见 §3.4） |
| investment | 全域（一次性投入） | C3（无专用规则） |
| safety_regulation | body, chassis, energy, ee, adas, thermal | RULE-VEH-811, RULE-REG-* |
| cop_rate | 全域（模块复用） | RULE-VEH-805/812 |
| timeline_maturity | 全域（TRL/关键路径） | RULE-VEH-806 |

## 6 反模式

- 把多个域的同一质量/成本重复求和。
- 用 LLM 自算续航/加速/转弯半径替代注册工具（RULE-VEH-802/807/808/809/810）。
- 缺失贡献按 0 处理。
- 冲突取平均或静默删除一方结论。
- 概念阶段输出 PASS 或"满足法规"。
- 目标缺失时强行给 CONDITIONAL 而不报 INSUFFICIENT_INFORMATION。
