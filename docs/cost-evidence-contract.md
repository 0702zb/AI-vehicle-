# 分域成本：给 ApprovalContextResolver 的字段契约

本文写给负责装配终审包（`approved_package`）的实现方。平台侧已经负责"把成本事实从域报告里
投影成一张表"，本文说明这张表长什么样、怎么读、哪些情况必须原样保留、哪些字段不得参与判定。

对应代码：`src/concept_platform/presentation.py::build_cost_view`（纯函数，无 IO）；
`tests/test_cost_view.py`（23 个用例，即行为规范的可执行版本）。

---

## 1. 问题陈述

`cost_mek` rubric 原来要求的三类证据里，有两类的**生产者不存在**：平台没有成本库、没有单价
表，也没有目标 MEK 的注入口。结果是终审材料里"成本未被评估"这件事**根本不出现**——专家看到
一份完整报告，不会想到问成本。

（该 rubric 已按 `docs/domain-layer.md` C-27 修正：`required_evidence` 改为域侧确实能交付的三项，
判定词表改为 `supported` / `assumption` / `unknown` / `blocked`，与 `ProposalStatus` 对齐。
合规判定仍等目标 MEK 的注入口就位后由 RULE-VEH-804 承担。）

本契约的目标不是补齐一个金额，而是让"缺"这件事在终审材料里可见、可分类、可追问。一个没有
来源的数字会把追问关掉；一个显式标注的缺口才会把它打开。

---

## 2. 职责边界

| 谁 | 负责什么 | 不负责什么 |
| --- | --- | --- |
| 平台（本仓库） | 从 `coverage` 投影出分域成本行、缺失分类、可加总的合计；保证缺 ≠ 0 | 不产金额、不估单价、不算偏差 |
| 域 Agent | 提交 `cost_mek` 类型的 `property_impacts`，含证据等级；无依据时提交 null 并说明缺什么 | 不给自己评 PASS |
| 成本库 owner | 单价、BOM 科目、目标 MEK、成本库版本号 | — |
| Resolver owner | 调 `build_cost_view`，把结果放进 `approved_package`，决定展示形态 | 不修改行内数值，不补缺失域 |

**平台能给的是行，不是整车成本。** 在没有成本库的前提下，任何"整车 15 万拆五域"的呈现都只能
是编造，本仓库不做，也不建议 resolver 做。

---

## 3. 数据在哪

一次运行结束后，域事实可能出现在两个位置之一（取决于运行时实现，同一轮只会有一个）：

| 运行时 | 键路径 | 形状 |
| --- | --- | --- |
| `layer_agents.py`（asyncio 波次，当前线上） | `coverage.layer_agent_assessments[domain]` | `LayerAssessment` dump |
| 同上，兼容回退 | `coverage.layer_agent_trace.tool_results[domain].assessment` | 同上 |

> `domains/` 子图已从 `dev` 移除（2026-12）；`coverage.domain_layer` 仅作为历史运行的兼容读取保留，
> 不再有代码写入它。

**不要自己挑键路径。** 调用 `build_cost_view(state)`，它依次查找
`coverage.layer_agent_assessments` → `coverage.domain_layer`（历史兼容）→
`coverage.layer_agent_trace.tool_results`；在 `domain_layer` 路径下还会用
`domain_status` 补齐"跑过但没有交事实"的域（例如确定性装配的 body）。

```python
from concept_platform.presentation import build_cost_view

view = build_cost_view(run_state)   # run_state 是平台 RunState 的 dict 形态
```

---

## 4. 返回结构

```jsonc
{
  "domains": [                      // 每域一行，顺序 = 域在 state 中的出现顺序
    {
      "domain": "cockpit",
      "domain_status": "supported", // supported / assumption / unknown / blocked / fail
      "submitted": true,            // 是否提交了 cost_mek 记录
      "priced": true,               // submitted 且 delta_value 是数字
      "mixed": false,               // 一域多条 cost_mek 且口径/币种不一致
      "impact_count": 1,
      "statement": "座舱屏与内饰材料升级带来单车成本增量。",
      "engineering_implications": "需采购按 BOM 科目确认。",
      "delta_value": 820.0,
      "delta_unit": "CNY",          // 已归一化；未知币种保持大写原值
      "delta_basis": "per_vehicle", // per_vehicle / one_off / annual
      "delta_basis_raw": "per-vehicle",  // 模型原写法，供审计
      "evidence_class": "ASSUMED",  // VERIFIED / INFERRED / ASSUMED / UNKNOWN
      "confidence": "LOW",
      "source_ids": ["cost_lib:v3#part-4471"],
      "reuse_declaration": ""
    }
  ],
  "domain_count": 3,
  "missing_domains": ["body"],      // 跑过但没有 cost_mek 记录
  "unpriced_domains": [],           // 交了记录但 delta_value 为 null
  "priced_domains": ["cockpit"],    // 有金额
  "excluded_from_total": [],        // 有金额但币种不是 CNY（或单位缺失）
  "partial_total": 820.0,
  "partial_total_unit": "CNY",
  "partial_total_basis": "per_vehicle",
  "total_is_partial": true
}
```

`partial_total` 的语义是**已知部分之和**，不是整车成本。`partial_total_basis` 为空表示
"没有任何可加总项"，此时 `partial_total` 恒为 `0.0` 且**不得显示**（见 §5）。

---

## 5. 四类缺口必须分开呈现

| 情况 | 判定 | 行内容 | 呈现要求 |
| --- | --- | --- | --- |
| 域没交成本记录 | `submitted=false` | `missing_domains` | 「未提供」。若 `domain_status` 是 `blocked`/`fail`，必须写成「未提供（依赖阻塞 / 执行失败）」——它没跑，不是漏交 |
| 交了记录但无数 | `submitted=true, priced=false` | `unpriced_domains` | 「未量化（证据等级）」，并展示 `engineering_implications` 里缺什么数据 |
| 有数但币种非 CNY | `priced=true`，进 `excluded_from_total` | 原币种金额照显 | 「非 CNY，未计入合计」。投影层不做汇率换算 |
| 有数但无单位 | `priced=true`，`delta_unit=""` | 进 `excluded_from_total` | 「未标单位，未计入合计」 |

**这四类都不能折叠成 0。** 折叠之后，专家看到一个偏小的总数并以为是完整结果，这是本契约要防的
唯一一件事。任何在展示层的"补齐零值"、"按比例分摊剩余额度"都属于违约。

---

## 6. 聚合规则（已实现，resolver 只读结果）

1. **只加 `per_vehicle`**：`one_off`（模具、工装）与 `annual` 分母不同，相加得到的数没有物理含义。
2. **只加 CNY**：`RMB` / `元` / `¥` / `人民币` 归一为 `CNY`；其他币种保留原值、不参与合计。
3. **单位为空不加**：连"两个都空单位"也不加。
4. **同域多条按同口径求和**：口径或币种不一致时取第一条的那组，标 `mixed=true`，界面提示
   「多项不同口径」，不做二次折算。
5. **非数字不当金额**：`"150 CNY"`、`true`、`None` 都不是金额。

---

## 7. 不得进入判定链

- **不要**把 cost 行塞进 `EvaluationVersionBundle`。`thread_id` 由
  `approvals.py:18-25` 的五项哈希而成，其中没有 cost；现在进不去，也不该进——展示性数据不应
  改变审批的有效性。
- **要**把成本库版本放进 `model_rule_versions`（如 `{"cost_library": "v3"}`）。否则换了单价表
  而版本号不变，旧审批仍然有效，专家批的是上个月的口径。这是本契约唯一的强约束项。
- **不要**在 resolver 里计算偏差百分比或与目标 MEK 的对比。判定需要目标值与成本库版本同时在场，
  缺任一就是 `INSUFFICIENT_INFORMATION`，不能出百分比。

---

## 8. Resolver 验收清单

1. `build_cost_view` 的返回值进入 `approved_package`，字段名不改。
2. 五类行（有价 / 未量化 / 未提供 / 受阻 / 非 CNY）在展示层可区分，颜色或标签均可，但文本必须
   包含"未计入合计"字样。
3. `partial_total_basis` 为空时不显示任何合计；不为空时合计旁必须出现"部分"与缺失域名清单。
4. 域数量等于本轮实际参与的域数（含确定性装配域），与本轮 `layer_agent` 的 `domain_status` 一致。
5. 成本库版本进 `model_rule_versions`，并有测试固定"换库必须换审批"这一行为。

---

## 9. 已知未覆盖

- **真实 LLM 是否遵守字段要求，尚无证据。** 域 Agent 是否产出 `cost_mek` 仍未验证；
  `cost_mek` 的 `property_agent` 节点已接入默认链（与 `mass` 并列，见
  `property_agent.DEFAULT_PROPERTY_IDS`），离线 mock 只返回 `CONDITIONAL`，所以当前
  验证只到"投影正确"，未到"模型遵守"。接入真实凭据后需跑一次全五域，检查返回里是否含
  `cost_mek`、`delta_basis` 的写法、以及在无依据时是否真的给 null 而不是 0。
  后端已能拒绝越界 id（`validate_submittable_property_ids`），但被拒同样是失败的运行，
  不能替代这条验证：要的是模型一次写对，而不是被拦下。
- **`cost_mek` 的单一源已收敛**：`PROPERTY_COST_MEK` 定义在 `engineering_knowledge.py`，
  提示词白名单与投影常量都从它派生，`tests/test_property_ids.py` 钉住三条关系。
  仍需注意现有提示词断言是**子串断言**（`"cost_mek" in rule`），把 id 改成含 `cost_mek` 的
  新名字不会让那条测试变红——真正的护栏是新加的三条。
- **没有成本库**。所有行的 `evidence_class` 最高只能到 `ASSUMED`，除非域 Agent 引用了已验证的
  成本证据（此时 `source_ids` 必须指向该证据）。

---

## 10. 跨域交接

`build_handoff` 是下游域 Agent 唯一能看到的上游事实集。成本增量必须穿过这道边界，
否则下游只能看到 `property_id: "cost_mek"` 而没有金额，被迫从 `summary` 散文里重新猜一个数——
这正是 `summary` 被排除在交接之外要防的事。

交接里的 `property_impacts` 现在带 `delta_value` / `delta_unit` / `delta_basis` /
`reuse_declaration`，语义与投影一致：

- 未量化保留 `null`，**不写 `0.0`**。"没有依据" 和 "增量是零" 是两个不同的事实，
  下游若把前者读成后者，会把缺口当成结论。
- `delta_basis` 一起交接，`per_vehicle` 与 `one_off` 在下游仍然可区分，不会因为过了边界
  就能相加。
- 金额只是**候选事实**，下游引用它仍要写进自己的 `claims` 并走 `validate_handoff_refs`；
  交接不构成证据等级提升。

`tests/test_layer_handoffs.py` 钉住三条：有价增量带金额与口径、未量化保持 `null`、
同额不同口径不会被抹平。
