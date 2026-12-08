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
| [10-license-compliance.md](10-license-compliance.md) | — | 概念阶段法规准入校对（License 面板知识库） | — |
| [vehicle-kpis.yaml](vehicle-kpis.yaml) | — | 整车关键指标标准（24 项，声明契约唯一来源） | — |
| [conflict_rules.yaml](conflict_rules.yaml) | — | 关键指标校核规则表（14 条，加载时与 KPI 表互相校验） | — |
| [license_rules.yaml](license_rules.yaml) | — | 法规/准入校对规则（7 条数值检查 + 8 条待确认清单） | — |

## 2. 注入方式（与现有 prompt 体系对齐）

每个领域子 Agent 的 system prompt 建议拼接：

```
LAYER_SHARED_SYSTEM_PROMPT
+ render_domain_pack(DOMAIN_PACKS[<domain_id>])
+ render_domain_detail(<domain_id>)（§1–§4 知识包摘要）
+ render_key_metric_contract(<domain_id>)（本域关键指标声明契约）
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
4. **冲突有界收敛。** 冲突检测-再生最多 2 轮；未收敛的 BLOCKER/MAJOR 升级为 OPEN_CONFLICT 交
   专家门（Expert Gate），属性 Agent 保留冲突（CONDITIONAL/FAIL），不得静默丢弃。
5. **本目录是知识，不是规则代码。** 修改数值阈值需走 Domain Pack 版本号与 Golden Set 回归。

## 4. 版本

- v1.0 / 2026-12-01：首版，覆盖 8 个技术层 Agent、8 个属性 Agent、67 条成对冲突规则。
- v1.1 / 2026-12-03：8 个工程知识包折算为 5 个设计域（`powertrain` 合并电驱、电池与热管理）加 E/E
  底座；`conflict_rules.yaml` 的 subject 与 domains 改用合并后的域键，规则数量不变。
- v2.0 / 2026-12-07：新增 `vehicle-kpis.yaml` 作为声明契约唯一来源（24 项关键指标）；规则表重写为
  14 条 KPI 校核规则，删除 premise/tool/mass 等无人声明路径；引擎加载时强制校验规则输入 ⊆ KPI，
  测试保证双向覆盖。子 Agent 输出契约外数值声明会被平台丢弃。
- v2.1 / 2026-12-07：声明值数值归一化（文本数值转数字，UNKNOWN/待定视为缺失并给中文理由，
  布尔字符串解析，等级文本仅限 `text_inputs` 规则）；契约禁止占位值，缺失或占位触发一次契约修复；
  用户界面与规则理由中的指标名统一显示为中文名称。
- v2.2 / 2026-12-07：零未判定保证。24 项 KPI 均带 `fallback` 平台经验中值；修复后仍缺值的指标由
  平台注入 `PLATFORM_DEFAULT` 声明参与校核（域层最多两次修复，冲突服务层兜底补齐），报告/前端
  标注平台兜底来源，兜底值仅用于校核，不是注册工程指标，需领域/DRE 确认。
- v2.3 / 2026-12-08：冲突定向再生上限由 3 轮收敛为 2 轮；新增
  `10-license-compliance.md` 与 `license_rules.yaml`（License 校对知识库），复用同一套
  KPI 声明与 AST 规则引擎，输出 7 项数值检查与 8 项文档级待确认清单。
- v2.4 / 2026-12-08：四条车型级别经验带规则（H30 / 行李厢 / Cd / 能耗）失败理由改为中性
  “脱离经验带”表述，并分别说明偏低/偏高时的佐证要求；冲突记录补充规则标题，MINOR 提示在
  界面上标注为“次要提示（不阻断交付）”，与 PASS 结论不再语义冲突。
- 修订触发：法规换版、平台架构变更（400V→800V、域→区域架构）、Golden Set 误报率超标。

## 5. 主要参考来源

- SAE J1100 / J826 / J941 / J1052 / J1517（车辆尺寸、H 点、眼椭圆、坐姿分布）
- ISO 26262、ISO 21448（SOTIF）、ISO/SAE 21434、UN R155/R156
- UN R13-H（乘用车制动）、UN R79（转向）、UN R100（EV 安全）、UN R135（侧柱碰）、UN R157（ALKS）
- GB 38031（动力电池安全）、GB 20071（侧碰）、GB 26134（车顶强度）、GB/T 27930（充电通信）
- Euro NCAP / C-NCAP / C-IASI 试验规程（概念阶段仅作目标输入，不作合规结论）
- 行业工程经验数据：BIW 刚度、热管理负荷、EE 带宽、传感器视场等（见各域"参考标准/资料"）
