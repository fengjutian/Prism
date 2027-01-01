# 验收口径（机器可读）

本目录是**验收口径的唯一来源**：文档里说「已实现」，必须在这里有对应登记；
这里说「还有验收项没做」，文档里就不许写「完整验收通过」。

## 为什么需要它

仓库的文档用「✅ 已实现」覆盖了「代码写完 + 单测绿」。于是一件事在
`docs/roadmap.md`、feature 文档和 `docs/features/README.md` 里会同时出现三种
互斥状态，而机器没有任何办法发现。证据链的薄弱点已经不在「有没有做」，
而在「凭什么说做完了」。

## 目录结构

| 文件 | 作用 |
|---|---|
| `spec.json` | 能力清单：状态、涉及文档、未完成的验收项、证据文件位置 |
| `evidence/<id>.md` | 每条能力的验收证据：每项验收的状态、原因、前置条件 |

## 状态取值

| 状态 | 含义 | 约束 |
|---|---|---|
| `implemented` | 实现 + 验收证据齐备 | 不许还有待验收项；证据文件须有「验收结论」与验收时间 |
| `implemented_pending_env` | 实现已落地，但还有依赖真实环境的验收项没做 | 至少一条待验收项 |
| `deferred` | 实现已落地，验收被**明确暂缓**（有决定，不是遗漏） | 至少一条待验收项 |
| `in_progress` | 开发中 | 验收项只能挂在「待验证」状态 |
| `planned` | 已立项未动工 | 验收项只能挂在「待验证」状态 |
| `not_started` | 明确不做 | 验收项只能挂在「待验证」状态 |

## 文档里怎么写

每份被登记的文档都要带两样东西：

```markdown
<!-- acceptance: firecracker-microvm status: implemented_pending_env -->
验收状态：**真实 KVM 端到端未验证**（[验收证据](evidence/firecracker-microvm.md)）
```

- HTML 注释里是**机器值**：状态必须与 `spec.json` 一致，否则门禁失败。
- 注释下面那行是**人看到的口径**：其中的状态文案必须与 `spec.json` 的
  `status_label` 逐字相同——机器对了、人看到的还是旧的，门禁同样失败。
- 标记里刻意不用 `|` 分隔字段：功能索引是 Markdown 表格，裸竖线会被当成
  单元格分隔符，把表格行劈开。

## 门禁

```bash
python scripts/check_acceptance.py          # 打印问题清单
python scripts/check_all.py --fast           # 本地门禁里已包含这一道
```

CI 的 `ci` workflow 里也有一道同名步骤（`Acceptance criteria match the registry`）。

## 新增一条验收登记

1. 在 `spec.json` 的 `capabilities` 里加一条：`id` / `title` / `status` /
   `status_label` / `docs` / `evidence` / `pending`。
2. 建 `evidence/<id>.md`：每个 `pending.id` 一节，写清
   `- 状态：待验证|已验证`、`- 原因：…`、`- 前置：…`；
   标「已验证」的还要写 `- 验证时间：YYYY-MM-DD`。
3. 在 `docs` 列出的每份文档里加上机器标记与状态文案。
4. 跑 `python scripts/check_acceptance.py` 直到全绿。

## 规则细节

- **状态与证据强绑定**：写 `implemented` 却还挂着待验收项 → 失败。
  想挂待办就把状态改成 `implemented_pending_env`。
- **跨文档口径一致**：同一能力在 roadmap、feature 文档、功能索引里的状态
  必须都是清单里的那个值——这正是「三份文档互相打架」的现场。
- **禁止表述**：能力落地后，文档里旧的否定句（「本版不做语义缓存」之类）
  必须删掉；清单里可以用 `forbidden_phrases` 把这句话钉住，删了不许再回来。
- **口头验收不算**：标为已验证却没有验证日期 → 失败。
