# 本地模型下载与目录管理（Ollama）

> 对标对象：Octop 的「Ollama 下载 / 目录管理」（内存态任务表）
> 状态：**已实现**（后端：协议客户端 + 任务表 + 轮询 worker + 6 个端点；
> 开关 `MODEL_DOWNLOAD_WORKER_ENABLED` 默认关；前端：**不做**）
> 目标版本：缺口补齐 W2（设计稿见 [gap-closing-plan.md](../planning/gap-closing-plan.md) §2.3）
> 前提：这台机器上**已经装好 Ollama**（`OLLAMA_BASE_URL` 指向它，默认
> `http://127.0.0.1:11434`）；本仓只**管理**它，不负责安装它。

## 1. 问题

接上 Ollama 之后，本地模型这条路径仍然是**断的**：

- 仓库里只有一个 `ollama_provider.py`，它**只做一件事**：
  `POST {base_url}/api/chat`（`backend/app/services/model_providers/ollama_provider.py:85`）
  加 NDJSON 解析。**「这台机器上装了哪些模型」根本查不到**；
- 想换一个模型，只能 SSH 到机器上手敲 `ollama pull qwen2.5:7b`，
  敲错了没人知道，失败了没人管；
- 改造前全仓 grep `api/tags|api/pull|api/show` **零命中**——三个管理端点一个都没有；
- 配置里只有 `ollama_base_url` / `ollama_model`
  （`backend/app/core/config.py:223`），**模型目录这件事完全不在系统里**。

更要命的是**没人知道「装模型」这件事该由谁做**。它是用户行为（我想换个模型），
但它动的是**这台机器**（占磁盘、占内存）。这两件事不在一个维度上。

## 2. 根因

**不是「少写三个 HTTP 请求」。**

真正缺的是三样东西：

1. **协议层**：Ollama 的管理面是三个端点（`GET /api/tags`、`POST /api/pull`、
   `DELETE /api/delete`），其中 `POST /api/pull` 是**流式 NDJSON**——
   下载进度是逐帧推过来的，不是一个响应体里的一个字段；
2. **任务载体**：拉一个 7B 模型要几分钟。**HTTP 请求不能同步等它跑完**，
   所以「用户点了下载」和「模型装好了」必须拆成两件事，中间需要一个
   **能持久化的任务记录**（排队 → 消费 → 成功/失败 → 重试）；
3. **权限模型**：已装模型是**机器级的共享资源**，而下载任务是**租户级的记录**。
   这两件事的可见性不一样，不能一个权限点打天下。

对标对象在这三点上都更弱：Octop 的同类实现是**内存态**任务表
（进程重启任务全丢），而且没区分「租户的任务」与「机器的资源」。

本仓**已经有更好的模板**（优于对标对象）：`entities.py` 的 `ModelDownloadJob`
照着 `IndexJob` 的形状做（`backend/app/models/entities.py:1609`），
而 `IndexJob` 一套已经在跑了：
`backend/app/services/knowledge_base/index_jobs.py:186`（enqueue）、
`:227`（retry，重试次数要留着）、
`backend/app/services/knowledge_base/index_worker.py:219`（进程内轮询 worker）。
本模块就是照这套做的。

## 3. 方案

### 3.1 三个协议，一个薄客户端（**不用 SDK**）

`backend/app/services/model_providers/ollama_manager.py`：

| 协议 | 方法 | 形态 |
|---|---|---|
| 已装模型列表 | `GET /api/tags` | JSON，解析成 `InstalledModel` |
| 拉取模型 | `POST /api/pull` | **NDJSON 流**，逐帧 `PullProgress` |
| 删除模型 | `DELETE /api/delete` | JSON |

**为什么不引入 `ollama` Python SDK**：SDK 不可 mock——一旦用它，测试就必须
真的装一个 Ollama 才跑得动。本仓 provider 层一律是 httpx +
`httpx.MockTransport` 打桩（`backend/app/services/model_providers/ollama_provider.py:40`），
这里保持同一套：传输层可注入，**测试不碰真实服务**。

三个协议各自的坑，都写在实现里：

- **`/api/pull` 的失败藏在流里**：模型不存在时 Ollama 返回 **HTTP 200** +
  流里一个 `{"error": ...}` 帧。不看内容就会把失败当成成功；
- **流断了不等于成功**：只有收到 `{"status":"success"}` 才算装好了。
  连接断在半路时，流会安静地结束——不当失败就会把半截模型记成装好了；
- **进度有两种写法**：新版本给 `completed` / `total`，老版本只在 status 文本里
  给 `pulling 42%`。两种都认，都没有就报 0——**不猜**。

### 3.2 任务表：持久化，不是内存态

`model_download_jobs` 表（`backend/app/models/entities.py:1609`，
迁移 `backend/alembic/versions/d4e1f7a92b30_add_gap_closing_schema.py:189`）：

`kind`（ollama / onnx）/ `model_name` / `status` / `error` / `progress` /
`attempts` / 三个时间戳。

**做成通用的**（`kind` 区分 ollama / onnx）：两种下载协议不同，但状态机一样。
不这么做的话，ONNX 那条要再迁移一次表。

进程重启后没做完的任务还在库里，下一轮轮询接着做。

### 3.3 状态机与重试

```
pending ──► running ──► succeeded
              │
              └──► failed ──(retry_job)──► pending
```

`backend/app/services/model_providers/download_jobs.py`：

- **认领是原子的**：把 `pending` 改成 `running` 用一条带条件的 UPDATE，
  只有改成功的那一方继续往下做（照 `index_worker.py:102` 的写法）。
  两个 worker 同时看到 pending 时只有一个能拉模型；
- **重试是原地重排**：`retry_job`（`download_jobs.py:180`）把状态改回 pending，
  **但不清零 `attempts`**——连着失败三次的任务和第一次就失败的任务，性质不同；
- **只有失败的任务能重试**（其它状态 409）；
- **worker 独占队列**：启动时把上次进程中断时卡在 `running` 的任务重新排队
  （`download_jobs.py:349`），`attempts` 同样不清零——中断也是一次尝试。

### 3.4 进度回写要节流

拉模型时 Ollama 会持续吐进度帧（有时每秒好几帧）。**一帧写一次库**，
SQLite 的写锁就被反复抢——别的写者（运行记录、审计）会排队等它，
症状是「下载一跑，整个服务变慢」。

所以进度**限频**回写（`download_jobs.py:90` 的 `ProgressThrottle`）：
**百分比跳够多**（默认 5）或**隔够久**（默认 2 秒）才写一次。

写库这件事本身也守着「不留未提交事务」的规矩：每次写完立刻 commit
（`download_jobs.py:199`）。这里用的是 **worker 自己的会话**，不另开连接——
HTTP 请求早已返回并提交，不存在一个正攥着写事务的调用方；
但也正因如此，每次写完必须马上 commit，不能拖着事务不放。
同一个道理见 `backend/app/services/usage_reporting/quota.py:33` 的「事务边界」与
`backend/app/services/model_providers/gateway.py:154`。

### 3.5 权限矩阵

**已装模型是机器级的**（Ollama 跑在这台机器上，模型全租户共享）；
**下载任务是租户级的**（谁点的、失败了谁重试、重试了几次）。

| 端点 | viewer | developer | 租户 admin | 平台超管 |
|---|---|---|---|---|
| `GET /api/v1/model-downloads`（任务列表） | ✅ 本租户 | ✅ 本租户 | ✅ 本租户 | ✅ 本租户 |
| `GET /api/v1/model-downloads/{job_id}` | ✅ 本租户 | ✅ 本租户 | ✅ 本租户 | ✅ 本租户 |
| `POST /api/v1/model-downloads`（排队） | ❌ 403 | ❌ 403 | ✅ | ✅ |
| `POST /api/v1/model-downloads/{job_id}/retry`（重试） | ❌ 403 | ❌ 403 | ✅ | ✅ |
| `GET /api/v1/model-downloads/ollama/models`（已装目录） | ❌ 403 | ❌ 403 | ❌ 403 | ✅ |
| `DELETE /api/v1/model-downloads/ollama/models`（删模型） | ❌ 403 | ❌ 403 | ❌ 403 | ✅ |

写权限用 `write:policy`（`backend/app/core/security.py:27`，只有 admin 有）；
机器级的两个端点用 `require_platform_admin`
（`backend/app/api/deps.py:108`，要求凭据带 `is_platform_admin` 标记，
而那个标记**仓库里没有任何 API 能授予**）。

**租户隔离是双保险**：ORM 层统一施加租户过滤
（`backend/app/db/tenancy.py:24`），`db.get` 也在过滤范围内——
别的租户按 id 取任务只会拿到 404，**不泄露「这个 id 存在」**。

### 3.6 接口

路由在 `backend/app/api/v1/integrations/model_download_routes.py`（**独立路由文件**）。

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/api/v1/model-downloads` | `read` | 本租户的下载任务（可按 `kind` / `status` 过滤） |
| POST | `/api/v1/model-downloads` | `write:policy` | 排队一个下载任务（**202**，不等它跑完） |
| GET | `/api/v1/model-downloads/{job_id}` | `read` | 单个任务（进度在 `progress` 字段） |
| POST | `/api/v1/model-downloads/{job_id}/retry` | `write:policy` | 重试失败的任务（`attempts` 保留） |
| GET | `/api/v1/model-downloads/ollama/models` | 平台超管 | 已装模型目录（`GET /api/tags`） |
| DELETE | `/api/v1/model-downloads/ollama/models?name=…` | 平台超管 | 删除已装模型（`DELETE /api/delete`） |

删除接口的模型名走**查询参数**而不是路径参数：Ollama 的名字可能带 `/`
（例如 `library/llama3`），放进路径会被当成多段路径。

## 4. 边界

- **开关默认关**：`MODEL_DOWNLOAD_WORKER_ENABLED=false` 时，
  `model_download_worker_loop()` **直接返回**（不空转），全部接口 **404**
  （功能没开就当没有这个接口，不是 5xx）。默认关闭是这个仓的硬约束：
  新能力不许在没显式打开的情况下改变现有行为；
- **HTTP 请求不等下载跑完**：接口只排队（202），进度看任务状态。
  拉模型可能几分钟，同步等会把请求拖到超时；
- **worker 是进程内的、单实例**：多实例部署会重复处理同一个队列
  （同 `index_worker` 的约定，不假装支持）；
- **模型名是受控输入**：只接受「字母数字开头 + 字母数字与 `. _ : / -`」，
  不许出现 `..`、空白与控制字符，且最长 200 字符；
- **目录管理是机器级的**：已装模型对全租户共享，所以查看与删除只给平台超管；
  下载任务本身是租户级的，别的租户读不到；
- **`kind` 目前只支持 `ollama`**：传 `onnx` 直接 422（表是通用的，
  等 ONNX 那条真做出来再放开）；
- **拉取的读超时给到 900 秒**（`ollama_manager.py:48`）：拉模型中间可能
  长时间没有数据，用普通模型调用的超时（`MODEL_TIMEOUT_SECONDS`，默认 90 秒）
  会误杀。连不上仍然是快速失败（connect 超时 10 秒）；
- **不占用外部网络**：只跟 `OLLAMA_BASE_URL` 指向的那台 Ollama 通信，
  不把仓库里的任何代码或文案发到别处。

## 5. 接线（待主会话完成）

### 5.1 注册路由

```python
# backend/app/main.py
from app.api.v1.integrations.model_download_routes import router as model_download_router
# ...
app.include_router(model_download_router)
```

### 5.2 启动 worker

照 `index_worker_loop` 的写法（`backend/app/main.py:152`）：

```python
# backend/app/main.py 的 lifespan 里
model_download_task: asyncio.Task | None = None
if settings.model_download_worker_enabled:
    model_download_task = asyncio.create_task(model_download_worker_loop())

# ... yield 之后（退出时）
if model_download_task is not None:
    model_download_task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await model_download_task
```

worker 入口是 `async def model_download_worker_loop()`（无参数），
`download_jobs.py:364`。它自己会先判开关：没开就立刻返回，
所以**即使主会话无条件启动它也安全**（只是什么都不做）。
停止靠 `task.cancel()`——循环里 `CancelledError` 会原样抛出，不会被吞掉。

### 5.3 「可用模型」列表接上 Ollama 已装模型

`backend/app/services/model_providers/ollama_provider.py:170` 提供了
`list_installed_models()`（返回模型名列表）。主会话可以把它接进
`GET /api/v1/models/enabled`（`backend/app/api/v1/integrations/model_routes.py:78`），
让「已装模型」成为可用模型的一个来源。

### 5.4 文档索引与接口契约

- `docs/features/README.md` 的功能索引里要加本文（见主会话的索引表）；
- `docs/api-contract.md` 可以补这 6 个端点（契约检查只校验「写了但没实现」，
  不写不会报错）。

## 6. 明确不做

### 6.1 不引入 `ollama` Python SDK

SDK 不可 mock，用它的测试就必须真的装一个 Ollama 才跑得动——
本仓的测试不依赖任何外部服务，这是硬约束（见 §3.1）。

### 6.2 不做模型目录的管理界面（前端）

本轮只交付后端。界面上「装模型 / 看已装模型 / 看进度」这一页**不做**：
它是另一个会话的前端工作，且需要先有产品决策（普通租户能不能看见
机器级的目录——本仓的答案是不能）。

### 6.3 不做跨租户的模型共享、配额与优先级

- **不做模型配额**：下载会占这台机器的磁盘，本仓不记账、不限流；
- **不做优先级**：队列是**先到先得**，一个 70B 的模型会把后面的小模型堵住；
- **不做跨租户共享同一个下载**：两个租户各排各的，同一个模型可能被拉两次
  （Ollama 自己会复用已下载的层，但那是它的行为，不是本仓的保证）；
- **不做 ONNX 下载**：表是通用的（`kind` 字段），但协议没实现，
  接口直接 422。

## 7. 验证

`backend/tests/test_ollama_manager.py`（29 条，全部 MockTransport，不碰真实 Ollama）：

- `/api/tags` 解析（字段缺失就少给，不报错）、HTTP 错误、连接错误、
  非 JSON 响应体；
- `/api/pull` 流式进度（`completed/total` 与老版 status 里的百分数两种写法）、
  跳过非 JSON 行、**流里的 error 帧要变成错误**、**没有 success 帧就是失败**；
- `/api/delete` 发出的请求体、方法与路径；HTTP 错误映射；
- 模型名校验（拒绝 `..`、空白、超长、非法字符）。

`backend/tests/test_model_download_jobs.py`（24 条）：

- 状态机：enqueue → worker 消费 → succeeded / failed（错误进 `error` 列）；
- 任务只能被认领一次（两个 worker 只有一个能改成功）；
- `retry_job` **保留** `attempts`，下一次跑**递增**；
- 进度回写被节流（50 帧的突发写入次数远小于帧数）；
- 租户隔离：A 租户的任务 B 租户**列表里没有、按 id 取也是 404**；
  worker 仍能处理所有租户的任务；
- 默认关闭时接口一律 404；worker 入口在关闭时立刻返回；
- 权限矩阵：viewer / developer / 租户 admin / 平台超管四档都钉住
  （普通租户 admin 碰机器级的目录接口一律 403）。
