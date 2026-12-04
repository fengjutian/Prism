# 备份自动调度 + 远端镜像

> 状态：**已实现**（能力齐了，**默认关闭**：`BACKUP_SCHEDULE_ENABLED=false`）
> 对标：Octop `infra/backup` + `api/routers/backup`（导出 / 恢复，见
> [backup.md](backup.md)）。Octop 侧**没有**定时自动备份与远端镜像，
> 这两件是本仓的增量（见 [octop-feature-inventory.md](../planning/octop-feature-inventory.md) §「备份与恢复」一行）。
> 设计稿：[gap-closing-plan.md](../planning/gap-closing-plan.md) §5.1。

## 1. 问题

备份原本只有**手动**一条路：点一下「导出」，浏览器下到一个 JSON 文件。

这在单机上够用，但有两个洞：

1. **没人记得点。** 备份的价值在于「出事时还有一份」，而人不会在出事之前
   想起来去点按钮。等到真出事，最近的一份备份是三个月前的——它救不了场。
2. **备份只在本机。** 机器坏了、磁盘满了、实例被误删的时候，本机上的备份
   跟着一起没了。真正想救命的备份必须**离本机远一点**（另一台机器、另一个
   存储桶、NAS）。

也就是说：缺的不是「导出」，而是**自动**与**远端**这两件事。

## 2. 根因

根因不是「少写了个定时器」，而是**备份这一层整个缺位**：

- `backend/app/services/backup/service.py:73` 的 `export_tenant(db)` 返回的是
  **内存里的一个 dict**；`backend/app/services/backup/service.py:218` 的
  `import_payload(db, payload)` 从 dict 导入。中间**没有「落盘」这个概念**——
  没有对象、没有 key、没有存放位置，导出完就散在 HTTP 响应体里。
- 平台里**唯一**的调度器是租户级的：`backend/app/services/scheduling/scheduler.py:87`
  的 `run_due_jobs()` 按 `tenant_id` 取任务，而每条 `CronJob` 都带
  `agent_id` / `conversation_id`——它跑的是「租户自己排的 Agent 提示词」。
  系统级备份**没有 Agent、没有提示词**，塞进去要么造一条假 Agent，要么给
  `CronJob` 加一堆可空字段，两条路都会污染既有模型。
- 好消息是**远端那一半早就有**：`backend/app/services/storage/base.py:32`
  的 `StorageBackend` 协议（`write_bytes` / `write_from` / `read_bytes` /
  `exists` / `delete` / `list_keys` / `delete_prefix` / `materialize` /
  `root_path`）后面已经有本地实现（`backend/app/services/storage/local.py:21`）
  和 **WebDAV 远端实现**（`backend/app/services/storage/webdav.py:79`）。
  → **不需要新写远端客户端**，把「备份写到哪里」接到这个协议上就行。

一句话：**内容层有了、存储层有了，缺的是把两者接起来的「落盘」动作，
以及驱动这个动作的「系统级循环」。**

## 3. 方案

### 3.1 落盘：`backup_store` 层

新建 `backend/app/services/backup/store.py`，只管「备份放哪、怎么写、留几份」：

- **key 命名**：`backups/<租户>/<时间戳>.json`
  （`backend/app/services/backup/store.py:71`）。时间戳是 UTC、紧凑、无分隔符
  （`20261203T054012123456`），**字典序 == 时间序**——保留份数直接按 key 排序
  就等于按时间排序。租户段过一遍白名单（只留 `[A-Za-z0-9_-]`），刻意
  **不含 `.`**：`..` 会被存储层判成目录穿越。
- **不把整份 payload 读进内存再写**（`backend/app/services/backup/store.py:105`）：
  JSON **流式序列化到暂存文件**，再交给 `StorageBackend.write_from` 交出去。
  备份包几十 MB 时，内存里不会出现「整份 bytes + 整份 str」两份拷贝。
  读回来时走 `materialize` 拿宿主机真实路径再 `json.load`，同样不先攒 bytes。
- **保留策略**（`backend/app/services/backup/store.py:150`）：按时间戳保留最近
  N 份（N = `BACKUP_RETENTION`），旧的删掉。`N <= 0` 表示**不淘汰**——
  「不限份数」比「删光」安全。手动与自动两种触发**一视同仁**：它们落在同一个
  `backups/<租户>/` 前缀下，混用两套淘汰规则只会让人猜不到哪个文件会被删。

### 3.2 调度：`backup_scheduler` 层

新建 `backend/app/services/backup/scheduler.py`，**走独立的系统级循环**，
不碰租户级 cron 表：

- **到点判定**（`backend/app/services/backup/scheduler.py:63`）：复用
  `backend/app/services/scheduling/cron.py:158` 的 `next_run_expression()` **反查**——
  把当前这一分钟往前挪一分钟，问「下一个触发点是不是就是当前这一分钟」。
  不另写一套表达式语义，也不需要额外状态表；进程重启后立刻对齐排期。
- **同一分钟不重复**（`backend/app/services/backup/scheduler.py:179`）：判据是
  **存储里已经有这一分钟的对象**——备份 key 里带时间戳，同一分钟的备份落在
  同一个 key 上。与其另设一个「上次跑过」的计数器，不如让备份本身幂等。
  （附带好处：上一次失败时对象没落地，下一轮会**自动重试**。）
- **逐租户**：给每个**启用中**的租户各备一份（停用的租户不备份）。
- **失败可见**（`backend/app/services/backup/scheduler.py:91`）：失败写
  `BackupRun.status=failed` + `error`，并写一条 `backup.failed` 审计
  （`decision=None`，与既有 `tool.execute.failed` 一致）。**失败不抛异常**，
  一个租户失败不中断其它租户。

### 3.3 执行记录

复用已有的 `BackupRun` 表（`backend/app/models/entities.py:1702`，
迁移见 `backend/alembic/versions/d4e1f7a92b30_add_gap_closing_schema.py:276`）：

| 字段 | 含义 |
|---|---|
| `trigger` | `manual`（界面手动）/ `scheduled`（自动调度） |
| `status` | `pending` / `running` / `succeeded` / `failed` |
| `storage_key` | 落到 `StorageBackend` 的对象 key（成功后据此取回） |
| `size_bytes` | 备份文件字节数 |
| `error` | 失败原因 |
| `attempts` | 尝试次数 |

### 3.4 接口

在 `backend/app/api/v1/operations/backup.py` **新增**（既有的 `/backup/export`、
`/backup/import` 一字未改）：

| 端点 | 权限 | 说明 |
|---|---|---|
| `POST /api/v1/backup/snapshot` | `write:agents` | 立刻把当前租户的数据备份到存储后端 |
| `GET /api/v1/backup/runs` | `read` | 列出当前租户的备份执行记录（新的在前，失败的也在） |
| `GET /api/v1/backup/runs/{run_id}` | `read` | 读取一条执行记录 |
| `GET /api/v1/backup/files` | `read` | 列出存储后端里当前租户的备份对象（只给 key） |
| `GET /api/v1/backup/schedule` | `read` | 自动备份的当前状态（开关 / cron / 下次触发时间 / 保留份数 / 存储后端） |

**租户隔离是硬要求**：所有查询都带 `tenant_id`，别的租户的记录一律 404
（ORM 层还有一道过滤，见 [security.md](../../security.md) 的多租户一节）。

### 3.5 配置

全部在 `backend/app/core/config.py`（**默认关**，不改现有行为）：

| 环境变量 | 默认 | 含义 |
|---|---|---|
| `BACKUP_SCHEDULE_ENABLED` | `false` | 自动备份总开关 |
| `BACKUP_SCHEDULE_CRON` | `0 3 * * *` | 自动备份的 cron 表达式（UTC） |
| `BACKUP_RETENTION` | `7` | 保留份数（`<= 0` 表示不淘汰） |
| `BACKUP_SCHEDULE_TICK_SECONDS` | `300` | 调度轮询间隔（秒） |

**远端镜像不需要新配置**：把既有的 `STORAGE_BACKEND` 切成 `webdav` 并配好
`STORAGE_WEBDAV_URL` / `STORAGE_WEBDAV_USERNAME` / `STORAGE_WEBDAV_PASSWORD`，
备份就落到远端（见 [storage-backends.md](storage-backends.md)）。

### 3.6 手动落盘 vs 手动导出

两者不是一回事，刻意并存：

- `/backup/export`：把 JSON 塞进响应体，**人拿走**（迁移环境、留档）；
- `/backup/snapshot`：把 JSON **落到存储后端**（机器留存，可指向远端）。

备份内容、导入语义**完全复用** `backend/app/services/backup/service.py` 里那一份，
没有第二套导出格式——`export_tenant` 与 `import_payload` 的行为一字未改。

### 3.7 界面（组织 → 备份与恢复）

同一页里展示两条路径，互不替代：

- **落盘备份**：`GET /api/v1/backup/schedule` 只读展示「开 / 关、cron、下次执行、
  保留份数、存储后端（远端标记）」；`POST /api/v1/backup/snapshot` 手动触发一次；
  `GET /api/v1/backup/runs` 列出执行记录（失败的也在）；
  `GET /api/v1/backup/files` 列出存储里的对象 key。
- **导出 / 导入**：沿用既有的 `/backup/export` 与 `/backup/import`。

**排期参数不在界面上改**：cron 是进程级的，租户级修改会让同一台机器上的两套排期
互相打架。要改就改 `.env`（`BACKUP_SCHEDULE_ENABLED` / `BACKUP_SCHEDULE_CRON`）
并重启；界面只负责让运维**看见**当前排期与「下次什么时候跑」。

## 4. 边界

- **默认关闭**：开关关着的时候，调度循环不启动、不产生任何 `BackupRun` 记录，
  既有的导出 / 导入行为**逐字节不变**（`backend/tests/operations/test_backup.py` 全绿）。
- **进程内轮询**：和 `backend/app/services/scheduling/scheduler.py:122` 一样是
  单实例够用的进程内循环。**多实例部署会重复备份**——多出来的那些只是把同一个
  key 重写一遍（幂等），但仍需要外部分布式锁才能保证「只跑一份」。这一点写在
  这里，不假装支持。
- **不做增量备份**：每次都是全量导出。差量备份要处理「基线 + 差量链」的一致性，
  收益不抵复杂度。
- **备份不含密钥、运行记录、审计**：沿用 `export_tenant` 既有语义
  （见 [backup.md](backup.md) §2）。审计链**有意不可迁移**。
- **保留策略按租户分目录**：每个租户一个 `backups/<租户>/` 前缀，删旧备份
  只会碰到自己租户的文件。
- **失败不重试轰炸**：失败会在**下一轮**同一分钟重试（因为对象没落地），
  但默认 tick 是 300 秒，一分钟内最多一轮。
- **写备份会读全量数据进内存**：`export_tenant` 本身就是在内存里组装 dict
  （既有行为，本次未改）。落盘这一步已经是流式的；导出那一步的内存占用
  仍在，是已知边界。

## 5. 明确不做

- **不做备份加密**：备份内容与手动导出的 JSON 完全一致，不额外加密。
  远端 WebDAV 走 HTTPS + Basic 认证，凭据在远端侧怎么保护由运维负责。
- **不做定时恢复 / 自动回滚**：只做「备份」，不做「什么时候该恢复」的决策。
- **不做跨实例备份编排**：不选主、不做分布式锁、不做备份仓库（backup repo）
  式的多层目录。
- **不做备份内容差异对比**：不提供「这次备份和上次差在哪」。
- **不做排期参数的界面写入**：界面只读展示 + 手动触发；cron 归环境变量（见 §3.7）。
- **不改 `export_tenant` / `import_payload` 的行为与签名**：
  `backend/app/services/backup/service.py` 一个字没动。
- **不改迁移与数据模型**：`BackupRun` 表与 `backup_schedule_*` 配置项都已存在，
  本轮不碰 `backend/app/models/entities.py` 与 `backend/alembic/versions/`。

## 6. 测试

`backend/tests/operations/test_backup_schedule.py`（16 个用例）：

- 手动落盘 → 写进本地 `StorageBackend` → 读回来再导入，数据一致；
- 远端 WebDAV 镜像**可写可读**（复用 `backend/tests/storage/test_storage_webdav.py`
  里那个假 WebDAV 服务器，不重复造一个）；
- 按 cron 表达式触发，且**同一分钟不重复**；
- 保留份数生效（保留 2 份 / `RETENTION=0` 不淘汰）；
- 失败写 `backup.failed` 审计，**且不中断**其它租户的调度；
- 存储后端配错时接口明确报错（500），失败记录照样落库；
- 默认关闭时现有行为不变（不产生任何记录，手动导出响应不变）；
- 租户隔离：别的租户看不到记录，按 id 直取 404；
- 权限：viewer 触发落盘备份 403。
