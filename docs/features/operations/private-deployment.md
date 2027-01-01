# 私有化部署（Helm Chart 与多副本）

<!-- acceptance: container-image-build status: deferred -->
验收状态：**镜像未实际构建过**（[验收证据](../../acceptance/evidence/container-image-build.md)）

<!-- acceptance: multi-replica-browser-session status: in_progress -->
验收状态：**集中化浏览器会话未做**（[验收证据](../../acceptance/evidence/multi-replica-browser-session.md)）

> 对标：Octop `deploy/helm/octop`（chart + pgvector StatefulSet + Ingress + PDB）、
> `deploy/docker/`、OCI 发布到 `ghcr.io/tencentcloud/octop/charts/octop`。
> 本仓当前只有开发态 `docker-compose.yml`（backend / frontend / egress-proxy），
> 无 Helm、无 K8s manifests，见 [octop-feature-inventory.md](../planning/octop-feature-inventory.md) §16「第二层」。
> 状态：**🚧 单副本 Helm 基线已落地**（chart / values / 探针 / 可选迁移 Job）；多副本状态改造未做 —— 目标版本 V1.5
> 关联：[graceful-degradation.md](graceful-degradation.md)（能力降级快照）、
> [backup-schedule.md](backup-schedule.md)、[runtime-settings.md](runtime-settings.md)、
> [storage-backends.md](storage-backends.md)

## 0. 本次落地（单副本基线）

- 新增 `deploy/helm/prism`：backend/frontend Deployment + Service、可选 Ingress/PDB/PVC、
  可选 pre-install/pre-upgrade 迁移 Job、values 与 README。
- 新增 `SKIP_MIGRATIONS`：应用启动时可跳过 Alembic；chart 在启用迁移 Job 时注入。
- 新增 `/livez` 与 `/readyz`：readiness 会检查数据库连通性与 Alembic schema 是否到达 head。
- PostgreSQL/MySQL 的迁移入口加数据库级命名锁（`pg_advisory_lock` / `GET_LOCK`），
  多副本同时启动时只会有一个进程真正执行迁移。
- 默认 `replicaCount: 1`、`migrations.enabled: false`；SQLite 单机路径由应用启动自行迁移。
- 新增 `LeaderLease` 租约原语（DB 行 + 心跳续租）；已接入 cron、自动备份、审计锚定、工作流
  delay/subflow 唤醒四个全局循环，只有领到租约的副本执行。
- 索引 / 模型下载 worker 原本就靠原子 `UPDATE` 认领任务；启动恢复改为只重排
  `coalesce(heartbeat_at, started_at)` 超过阈值的 running 任务
  （`KNOWLEDGE_INDEX_STALE_JOB_SECONDS` / `MODEL_DOWNLOAD_STALE_JOB_SECONDS`）。
- 在途任务每 `WORKER_HEARTBEAT_SECONDS`（默认 30 秒）写一次 `heartbeat_at`，
  长任务不会因超过阈值被其他副本误判为中断。
- 运行事件流支持 `RUN_STREAM_BACKEND=redis`：Redis pub/sub 跨副本扇出增量文本；
  回放端点 `GET /runs/{id}/events/stream` 会在同一次跟随中补发在途 delta。
- 浏览器会话仍是进程内状态；Helm chart 给 frontend Service 默认开启 `sessionAffinity: ClientIP`，
  并允许通过 Ingress 注解追加 Cookie 粘性。**集中化会话存储未做**。

## 1. 问题

两个层次，第二个比第一个麻烦得多：

1. **交付形态**：客户给一个 K8s 集群，我们只有 `docker compose up` 和 `scripts/dev.*`。
   没有 chart、没有 values、没有 ingress/TLS/PDB 的约定，每次交付都是现场手搓 YAML。
2. **多副本会坏**：即使今天把 chart 写出来，`replicaCount: 2` 会同时踩中至少六个坑
   （见 §2）。所以这件事的本质不是「打包」，是「**把进程内状态盘点清楚并逐个安置**」。

## 2. 现状（已核实）

### 2.1 启动时拉起 11 个进程内循环（`backend/app/main.py`）

每个副本都会各跑一份。按「多副本后果」分三类：

| # | 循环 | 位置 | 多副本后果 | 处置 |
|---|---|---|---|---|
| 1 | 定时任务 cron | `main.py:124` + `services/scheduling/scheduler.py:1` | 每条任务跑 N 次（模块文档自己写：「多实例部署会重复执行，需要外部分布式锁，这一点在文档里明说，不假装支持」） | **DB 租约** |
| 2 | 知识库索引 worker | `main.py:130` | 同一文档被重复解析、重复扣配额 | **抢占式领取**（`FOR UPDATE SKIP LOCKED`） |
| 3 | 配额回收 | `main.py:136` | 幂等（只释放过期预留） | 可直接放开 |
| 4 | 审计链外部锚定 | `main.py:141` | 同一段 hash 被锚两次 | **DB 租约** |
| 5 | 审批超时扫描 | `main.py:146` | 同一审批被重复拒绝、重复写审计 | 幂等键 + 放开 |
| 6 | 语义缓存回收 | `main.py:151` | 幂等（删过期行） | 放开 |
| 7 | 工作流 delay / subflow 唤醒 | `main.py:156` | 同一步被推进两次 | **DB 租约或 CAS** |
| 8 | 自动备份调度 | `main.py:163` | 备份写两次、远端多两份 | **DB 租约** |
| 9 | 留存清理 | `main.py:169` | 幂等（删过期数据） | 放开 |
| 10 | 模型下载 worker | `main.py:174` | 同一模型重复下载 | **抢占式领取** |
| 11 | 终端会话回收 | `main.py:180` | 会话状态在进程内，副本 B 回收不到副本 A 的会话 | **单实例 / 粘性** |

### 2.2 其它阻断点

| 事实 | 位置 | 多副本后果 |
|---|---|---|
| 运行事件总线在进程内 | `services/execution/run_stream.py:81` `RunHub` | SSE/WS 订阅可能落在**没跑这次运行**的 Pod 上，前端一直转圈 |
| 浏览器会话是进程内状态 | `main.py:107`（代码自己 `logger.warning`） | 每个 worker 各拉一份 Chrome，抢同一个 `user-data-dir` |
| 启动时跑 Alembic | `main.py:82` `run_migrations()`；`backend/Dockerfile` 注释同 | N 个 Pod **同时** `upgrade head`，PG 上会撞 DDL 锁 |
| 存储只有本地与 WebDAV | `services/storage/`：`local.py` / `webdav.py` | 换 Pod 就丢产物；`ReadWriteOnce` PVC 不能跨节点挂 |
| 执行器是本地子进程 | `services/execution/executor_client.py:1`（一次调用 = 起一个 `agent-executor`，stdio + NDJSON） | 每个 Pod 要带二进制和 Docker socket；托管 K8s 通常禁 DinD |
| `/health` 不探依赖 | `main.py:268` 只返回 `{"status":"ok"}` | readiness 会骗人：DB 挂了 Pod 还是 Ready |
| 限流已支持 Redis | `services/governance/rate_limit.py:73` `RedisLimiter` | **正面例子**：多副本这件事已经有先例，照着做即可 |

### 2.3 今天怎么部署

`docker-compose.yml` 三个服务：`backend`（uvicorn，SQLite 落命名卷）、`frontend`（nginx 反代
`/api/`，`proxy_buffering off` 保 SSE）、`egress-proxy`（可选，网络白名单的执行点）。
没有健康检查编排、没有副本概念、没有 TLS。

## 3. 根因

「私有化」被当成打包问题，其实是两件事：

1. **交付形态**：chart / values / 升级路径 —— 这是工程活，一周量级；
2. **状态归属**：哪些状态在进程内、能不能多副本。不做这一件，chart 只是把单机版塞进 K8s，
   客户第一次扩容时炸，而且炸的是「任务跑了两次」「前端拿不到流」这种难查的错。

## 4. 方案

### 4.1 chart 结构

```text
deploy/helm/prism/
  Chart.yaml            version / appVersion（appVersion = 镜像 tag）
  values.yaml
  values.example.yaml   带注释的样例（口令不写在这里）
  templates/
    deployment.yaml             backend
    deployment-frontend.yaml
    deployment-executor.yaml    独立执行器（见 §4.5）
    service.yaml
    ingress.yaml                host / tls
    secret.yaml                 不渲染口令，只引用 preset Secret
    configmap.yaml              PRISM_* 非敏感配置
    job-migrate.yaml            pre-install / pre-upgrade hook（见 §4.2）
    pdb.yaml
    postgres-statefulset.yaml   可选（或走托管库）
    _helpers.tpl
  README.md / README_CN.md
```

values 分区：

| 段 | 关键项 |
|---|---|
| `image` | repository / tag / pullPolicy |
| `replicaCount` | 默认 **1**（多副本需要 §4.3 的改造先落地） |
| `config` | `DATABASE_URL`、`AUTH_ENABLED`、`CORS_ORIGINS`、`PUBLIC_BASE_URL`、时区 |
| `secrets` | 只引用 `existingSecret` 的名字，chart 不生成口令 |
| `postgresql` | `enabled` + 托管库地址；扩展需求（pgvector）写明 |
| `ingress` | host / tls / annotations |
| `executor` | enabled / 镜像 / 资源上限 / 是否挂 PVC |
| `persistence` | 产物卷（单副本阶段）或对象存储配置 |
| `probes` | liveness `/healthz`、readiness `/readyz`（见 §4.7） |

### 4.2 迁移：从应用启动里拿出来

现状是每个 Pod 启动都 `run_migrations()`。改成：

- 新增 `SKIP_MIGRATIONS=1`（默认 false，保持单机行为不变；chart 在启用迁移 Job 时注入）；
- chart 里由 `job-migrate`（`helm.sh/hook: pre-install,pre-upgrade`）跑一次；
- Pod 启动时若检测到 schema 版本落后 → **直接退出并报错**（让 K8s 重试/告警），
  而不是自己偷偷迁移；
- 兜底：`run_migrations()` 内部对 PG 加 `pg_advisory_lock`（多副本误配时不至于撞死）。

### 4.3 两个原语，逐个安置 11 个循环

先做原语，再逐项接入，避免每处各写一套：

```python
# 1. 租约：同一时刻只有一个副本在跑（用于「必须单点」的循环）
with leader_lease("cron", ttl=30):          # PG advisory lock 或 leases 表 + 心跳
    ...

# 2. 抢占：多副本都能跑，但同一行只被一个副本领走（用于任务队列）
job = claim_one("index_jobs")               # SELECT ... FOR UPDATE SKIP LOCKED
```

`leases` 表（如果不用 advisory lock）：`name PK / holder / expires_at / heartbeat_at`，
抢不到就跳过这一轮，抢到了每 `ttl/3` 续一次；进程崩溃后租约自然过期。

接入优先级（按「会不会造成用户可见错误」）：

| 顺序 | 循环 | 原语 |
|---|---|---|
| 1 | cron（#1） | 租约 |
| 2 | 备份调度（#8） | 租约 |
| 3 | 审计锚定（#4） | 租约 |
| 4 | 工作流唤醒（#7） | 租约 / CAS |
| 5 | 索引 worker（#2）、模型下载（#10） | 抢占 |
| 6 | 配额回收 / 审批扫描 / 缓存回收 / 留存（#3/#5/#6/#9） | 幂等，直接放开（补一条「重复执行不出错」的测试） |
| 7 | 终端会话（#11） | 单副本或粘性，文档写明 |

### 4.4 流式：先粘性，后 Redis

- **P1（2 副本可用）**：Helm chart 已给 frontend Service 默认 `sessionAffinity: ClientIP`；
  需要按 Cookie 粘性时可在 `ingress.annotations` 配置 ingress-nginx affinity。
  文档写清「断线重连可能落到另一个 Pod，此时靠 `GET /runs/{id}/events/stream` 的游标重放恢复」。
- **P2（真正无状态）**：`RunHub` 已支持 `RUN_STREAM_BACKEND=redis` + `REDIS_URL` 的
  Redis pub/sub 扇出；回放端点会把在途增量文本与已落库生命周期事件合并输出。
- 注意：增量文本仍**不落库**；Redis 只解决在途运行期间的跨副本分发，断流前的文字依然无法回放。

### 4.5 执行器

现状：每次调用起本地 `agent-executor` 子进程，stdin 传 `ExecutionRequest`，stdout 回 NDJSON。
两个选项：

| 方案 | 做法 | 代价 |
|---|---|---|
| A. sidecar | 同 Pod 加一个 executor 容器，共享 Unix socket | 简单；但每个 Pod 一份 Docker/运行时，资源浪费 |
| B. 独立 Deployment | executor 常驻，协议从 stdio 改成内部 HTTP/gRPC | 要改协议；但托管 K8s 上不依赖 DinD，可独立扩缩容 |

**推荐 B**，理由是托管集群普遍禁 DinD、也不给 `docker.sock`。协议层已经是 NDJSON 帧
（`executor_client.py:1`），改成「每帧一行 POST body」的改动可控；先加一个
`EXECUTOR_TRANSPORT=stdio|http` 开关，stdio 保持默认。

### 4.6 存储

- 单副本阶段：`ReadWriteOnce` PVC 挂产物目录即可；
- 多副本阶段：必须换对象存储。`StorageBackend` 协议（`services/storage/base.py`）已就位，
  加一个 S3/MinIO 实现（SigV4 签名 + 密钥掩码），与 WebDAV 实现并列注册；
- 迁移：本地 → 对象存储要有一次性搬运脚本（产物 + 技能包资源）。

### 4.7 探针

```
GET /healthz   进程活着（不探依赖）          → liveness
GET /readyz    DB 可连 + schema 版本 == head + 存储可写 → readiness
GET /health    保留现状（返回 version），给外部监控与 compose 用
```

`/readyz` 里「schema 版本 == head」这一条很关键：迁移 Job 没跑完时，Pod 不该接流量。

### 4.8 配置与密钥

- 非敏感配置走 ConfigMap → 环境变量（现有 `core/config.py` 不用改）；
- 敏感项（`SECRETS_KEY`、`BOOTSTRAP_ADMIN_API_KEY`、`MODEL_API_KEY`、`DATABASE_URL`）走
  `existingSecret`，chart 只引用不生成；
- `SECRETS_KEY` 必须由客户提供且**固定**：换了它，所有 Secret / 连接器凭证都解不开。
  文档要有一节「备份 SECRETS_KEY」，这是私有化交付最容易漏的一条。

## 5. 边界（明确不做）

- **不做 HPA**：没有可信的负载指标（并发运行数不是 CPU），副本数手改 + 告警。
- **不做 Operator / CRD**。
- **不做多集群 / 多区域 / 灾备切换**：备份恢复已有（[backup.md](backup.md)），跨集群编排不在本期。
- **不做 chart 签名与私有 chart 仓库**：先推客户自己的 OCI registry。
- **不做 Windows 容器**。
- **不做一键升级数据库大版本**（迁移 Job 只跑 alembic，不负责 PG 升级）。

## 6. 验收（kind / minikube 上跑）

1. `helm install` 单副本：登录、对话、上传、导出，与 compose 行为一致；
2. **2 副本**：滚动升级期间无 5xx；同一个浏览器 SSE 不断（粘性生效）；
3. cron 只跑一次：建一条每分钟任务，观察 10 分钟，日志里执行次数 == 10（不是 20）；
4. 并发迁移：故意让 2 个 Pod 同时被调度，`job-migrate` 只成功一次，另一个失败不阻塞发布；
5. Pod 被杀：在途运行的处理有明确结论（失败并记录，或由租约接管），不能静默消失；
6. 备份：自动备份只产出一份，远端只有一份；
7. `/readyz` 在 DB 断开时返回 503，Pod 被摘流量。

## 7. 分期

| 期 | 内容 | 结果 |
|---|---|---|
| P0 | chart（单副本等价今天 compose）+ 迁移 Job + 探针拆分 + values/README | 能 `helm install` 进客户集群 |
| P1 | 租约原语 + cron / 备份 / 锚定 / 工作流接入 + 抢占式 worker + 粘性 | `replicaCount: 2` 可用 |
| P2 | Redis 流式 + 执行器网络化 + S3/MinIO 存储 | 无状态水平扩展 |

## 8. 未决

1. **PostgreSQL 是必需还是可选？** 多副本必须有 PG；单副本可以继续 SQLite。
   建议 chart 里 `postgresql.enabled` 默认 true，但允许关掉接托管库。
2. **executor 的镜像与后端镜像分离到什么程度？** 今天 backend 镜像里带 `agent-executor` 二进制
   吗？（当前是 `EXECUTOR_COMMAND` 指向本机路径，私有化时要明确谁提供这个二进制。）
3. **许可证与版本号**：客户通常要 `helm show chart` 里有 license 字段；仓库目前没有 LICENSE 文件，
   交付前需要确认。
