# Agent 知识包：汽车概念设计原则与冲突规则

> 当前状态：5 个设计域加 E/E 底座共 6 个工具、8 个属性 rubric 与 `conflict_rules.yaml` 规则引擎已接入控制平面。
> 规则通过安全 AST 解释器执行（无 `eval`），领域 prompt 注入精简后的关键数据与接口段落；
> `conflict_check`、`rule_check`、`property_check` 可通过 `tool_wiring.build_check_overrides` 装配。

面向 `concept_platform` 的 Layer Agent / Property Agent 领域知识包。目标：给 5 个设计域加 E/E 底座
共 6 个工具 Agent 提供概念阶段可用的工程判断依据，并给编排器提供确定性的跨域冲突检测与再生规则。

## 1. 目录与 domain_id 映射

| 文件 | 归属 domain_id（代码键） | 规格名称 | 当前注册状态 |
|---|---|---|---|
| [01-body-exterior.md](01-body-exterior.md) | `body` | Body & Exterior | 已注册 |
| [02-cabin-ux.md](02-cabin-ux.md) | `cabin` | Cabin & UX | 已注册 |
| [03-chassis.md](03-chassis.md) | `chassis` | Chassis | 已注册 |
| [04-propulsion.md](04-propulsion.md) | `powertrain`（`powertrain.drive_*`） | Propulsion | 并入动力总成 |
| [05-energy-charging.md](05-energy-charging.md) | `powertrain`（`powertrain.energy_*`） | Energy & Charging | 并入动力总成 |
| [06-ee-software.md](06-ee-software.md) | `ee` | E/E & Software | 跨域底座（不占五域之一） |
| [07-thermal.md](07-thermal.md) | `powertrain`（`powertrain.thermal_*`） | Thermal | 并入动力总成 |
| [08-adas-ad.md](08-adas-ad.md) | `adas` | ADAS & AD | 已注册 |
| [00-conflict-protocol.md](00-conflict-protocol.md) | — | 跨域冲突协议（所有工具共用） | — |
| [09-property-rubrics.md](09-property-rubrics.md) | — | 8 个属性 Agent 的聚合与冲突规则 | — |
| [conflict_rules.yaml](conflict_rules.yaml) | — | 机器可读的成对冲突规则表 | — |

## 2. 注入方式（与现有 prompt 体系对齐）

每个领域子 Agent 的 system prompt 建议拼接：

```
LAYER_SHARED_SYSTEM_PROMPT
+ render_domain_pack(DOMAIN_PACKS[<domain_id>])
+ 本目录领域文件 §1–§4（职责、设计原则、参数合理性带、接口契约）
+ 00-conflict-protocol.md §3（通用冲突意识）与 §7.3（冲突再生指令模板）
+ SHARED_RULES（现有共享规则，保持最高优先级）
```

Layer Router 追加：`00-conflict-protocol.md §2` 的冲突分类与 §4 的单一事实所有者表，用于识别概念文本中
可能引发跨域矛盾的线索（例如"2+1 座舱 + 短前后悬 + 长轴距"）。

冲突检测节点（建议作为 `layer_agent` 之后的确定性图节点 `conflict_check`）：

```
claim_extractor（reasoning tier，可选）-> conflict_detector（纯规则，加载 conflict_rules.yaml）
-> conflict_report -> 按 RULE 的 regeneration 指令定向重跑受影响领域
```

属性 Agent 注入：`09-property-rubrics.md` 对应属性章节 + 现有 `PropertyRubric`。

## 3. 使用纪律（与规格文档一致的硬约束）

1. **数值只用于合理性判断，不用于生成注册工程指标。** 文中所有区间都是概念阶段经验带，Agent 引用时
   必须标注 `ASSUMED`/`INFERRED`，并说明"需注册工具或专家确认"；禁止把区间中点当作结论输出。
2. **单一事实所有者。** 每个共享事实只有一个权威域声明（见协议 §4）。非所有者的估计值只能以
   "依赖/待确认"形式出现，不能当作事实参与计算。
3. **法规以现行文本为准。** 文中法规条目（GB/ECE/FMVSS/ISO）用于识别风险与检查项，具体限值和
   实施日期必须由市场准入清单在 Brief 中冻结后引用。
4. **冲突有界收敛。** 冲突检测-再生最多 3 轮；未收敛的 BLOCKER/MAJOR 升级为 OPEN_CONFLICT 交
   专家门（Expert Gate），属性 Agent 保留冲突（CONDITIONAL/FAIL），不得静默丢弃。
5. **本目录是知识，不是规则代码。** 修改数值阈值需走 Domain Pack 版本号与 Golden Set 回归。

## 4. 版本

- v1.0 / 2026-12-01：首版，覆盖 8 个技术层 Agent、8 个属性 Agent、67 条成对冲突规则。
- v1.1 / 2026-12-03：8 个工程知识包折算为 5 个设计域（`powertrain` 合并电驱、电池与热管理）加 E/E
  底座；`conflict_rules.yaml` 的 subject 与 domains 改用合并后的域键，规则数量不变。
- 修订触发：法规换版、平台架构变更（400V→800V、域→区域架构）、Golden Set 误报率超标。

## 5. 主要参考来源

- SAE J1100 / J826 / J941 / J1052 / J1517（车辆尺寸、H 点、眼椭圆、坐姿分布）
- ISO 26262、ISO 21448（SOTIF）、ISO/SAE 21434、UN R155/R156
- UN R13-H（乘用车制动）、UN R79（转向）、UN R100（EV 安全）、UN R135（侧柱碰）、UN R157（ALKS）
- GB 38031（动力电池安全）、GB 20071（侧碰）、GB 26134（车顶强度）、GB/T 27930（充电通信）
- Euro NCAP / C-NCAP / C-IASI 试验规程（概念阶段仅作目标输入，不作合规结论）
- 行业工程经验数据：BIW 刚度、热管理负荷、EE 带宽、传感器视场等（见各域"参考标准/资料"）
