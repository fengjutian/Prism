# 审计哈希链的外部锚定

> 状态：已实现。对标清单里「审计哈希链外部锚定」那一项。
> 相关代码：`services/audit/anchor.py`、`api/tool_routes.py` 的 `/audit-logs/anchor`。

## 1. 问题

审计日志已经是按租户的哈希链：改一行、删中间一行、插一行都会在
`GET /audit-logs/verify` 暴露。但它有一个结构性缺口——**删掉尾部**。

第 N 条删掉之后，前 N-1 条仍然首尾相连、序号连续，链条自洽。拥有数据库
写权限的人只要「从某天起全部删掉」，校验依然返回 `valid: true`。

## 2. 根因

校验的参照系在链内部。链只能证明「相邻两条的关系」，不能证明「某个历史
时刻之后确实还有记录」。要证明后者，必须把「某时刻的链头」记到链外不可
由同一个人随意改写的地方。

## 3. 方案

### 3.1 锚点

一次锚定记录三样东西：

- 被锚定的审计序号 `seq` 与链头 `entry_hash`；
- 锚点之间的链：`prev_anchor_hash → anchor_hash`；
- 外部介质的地址 `external_ref` 与发布状态。

`anchor_hash = sha256(prev_anchor_hash | tenant | seq | entry_hash | anchored_at | backend)`。
锚点表自己也是一条链：只改锚点表来掩盖删除，会破坏锚点之间的链。

### 3.2 三种后端

| `AUDIT_ANCHOR_BACKEND` | 行为 | 能检出什么 |
|---|---|---|
| `db`（默认可用） | 只写 `audit_anchors` 表 | 锚点及其之前的记录被删/改 |
| `file` | 追加写本地只追加文件（JSON Lines） | 连数据库一起被改时，用外部文件对照 |
| `http` | POST 到外部透明日志 / WORM 网关 | 同上，且外部介质可以真正不可变 |
| `none` | 完全不锚定 | 回到只有链内校验 |

`file` 后端默认写入 `ARTIFACT_DIR/audit-anchors.log`，可用
`AUDIT_ANCHOR_PATH` 指定。要 WORM 语义，把这个路径指到对象存储的合规桶
或 append-only 卷；本实现不假装本地文件不可删。

### 3.3 校验

`GET /audit-logs/verify` 在原有字段之外增加：

| 字段 | 含义 |
|---|---|
| `anchored_seq` | 已锚定的最新 audit seq |
| `anchor_count` | 锚点条数 |
| `anchors_valid` | 锚点链与锚定目标是否自洽 |
| `anchor_broken_at` | 锚点校验的首个断裂点 |
| `anchors_pending` | 尚未成功发布到外部介质的条数 |

校验步骤：

1. 先跑原有的链校验；
2. 按顺序重算每条锚点的 `anchor_hash`，检查 `prev_anchor_hash` 链；
3. 检查每个锚点指向的审计记录仍存在且 `entry_hash` 一致；
4. 检查当前最大 `seq` 不小于最后一次锚定的 `seq`——小于就说明锚点之后的
   记录被删了。

第 4 条是原链校验抓不到的那类篡改。

### 3.4 后台循环与失败处理

`AUDIT_ANCHOR_ENABLED=true` 时，进程内每 `AUDIT_ANCHOR_INTERVAL_SECONDS`
（默认 300）锚定一次，并补发之前 `failed` 的锚点。

发布失败**不阻塞业务**：锚点行照写，状态标 `failed`，错误进 `error`，
下一轮重试。HTTP 端点应当按 `anchor_hash` 幂等——重试可能重复投递。

### 3.5 手动锚定

`POST /api/v1/audit-logs/anchor`（`write:policy`）立即锚定当前链头，
用于变更前/发布前留一个外部证据点。锚定本身也会写一条 `audit.anchor`，
链头随之前进；因此连续调用会锚到新的链头。

## 4. 边界（明确不做）

- **不保证外部介质不可变**。那取决于你把文件/端点放在哪；代码只负责
  「把链头送出去 + 校验拿回来的东西」。
- **不是分布式协调**。多副本各自锚定，相同链头由唯一约束挡成一条。
- **不做增量校验**。仍是全量重算，规模上去后是瓶颈。
- **不删除锚点**。没有删除接口；过期锚点也应保留。
- **不覆盖「锚点之后新增又被删」的记录**。周期锚定天然只能保护到上次锚定
  为止；要缩短暴露窗口就调小间隔，或在关键操作后手动锚定。

## 5. 验证

`backend/tests/governance/test_audit_anchor.py` 覆盖：

- 文件后端写出可解析的 JSON 行；
- 校验结果带锚点元数据；
- 删除被锚定的审计记录 → `anchors_valid=false`；
- 篡改锚点行 → 锚点链校验失败；
- 外部端点不可达时只标 `failed`，审计仍可校验；
- 手动锚定需要 `write:policy`。
