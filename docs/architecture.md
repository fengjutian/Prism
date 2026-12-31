# Prism 架构设计

> **本文描述的是目标架构，不是当前实现的完整清单。** 已落地：REST API、Agent Runtime、
> Tool Registry / Policy Engine / MCP / Skill、SSE 与断线续传、Run/RunEvent、评测、
> 多租户与 OIDC、PostgreSQL、Redis 限流、OpenTelemetry、持久化工作流（进程内后端）、
> S3 兼容对象存储（含 MinIO），以及 Rust Executor 的 Docker / gVisor / Firecracker
> 三个后端（V0.3 竖切面）。Temporal 适配层已实现但未在真实服务上验证；Qdrant 仅作为
> 记忆库的可选索引后端（默认关闭）；知识库仍使用本地索引，未引入 pgvector/HNSW。
> 当前能力清单以 README 为准。

## 总体结构
```text
React + TypeScript
  └─ Dashboard / Agent Studio / Workflow Editor / SDK / CLI
             │ REST / SSE
Python + FastAPI
  ├─ API Layer
  ├─ Agent Runtime
  ├─ Model Gateway
  ├─ Tool Registry
  ├─ Context / Memory
  ├─ Workflow Engine
  └─ Policy Engine
             │ 内部 RPC / Queue（后续）
Rust Executor
  ├─ Sandbox Manager
  ├─ Process Manager
  ├─ Filesystem
  └─ Resource Limits

基础设施：PostgreSQL / Redis / Temporal / Qdrant / MinIO / OpenTelemetry

> 其中 **OpenTelemetry、PostgreSQL、Redis、Docker / gVisor / Firecracker 执行器、
> 进程内工作流引擎、S3 兼容对象存储（含 MinIO）已落地**；Temporal 适配层已实现但未在
> 真实服务上验证；Qdrant 仅用于记忆库的可选向量索引，默认关闭。
```

## 语言职责
- TypeScript + React：产品界面（@prism/ui / Base UI + react-router + Zustand）、可视化编辑器、SDK、CLI。
- Python：Agent Loop、模型路由、工具注册、策略、记忆、工作流和评估。
- Rust：执行器、进程和文件管理、资源限制、Sandbox 生命周期。

## 模块边界
| 模块 | 输入 | 输出 | 实现 |
|---|---|---|---|
| Agent API | HTTP | DTO | Python |
| Agent Runtime | Agent + History + Input | Response / Events | Python |
| Model Gateway | ModelRequest | ModelResponse | Python |
| Tool Registry | ToolCall | Validated Tool | Python |
| Policy Engine | Principal + Action + Resource | Allow / Deny | Python |
| Executor Client | ExecutionRequest | ExecutionResult | Python |
| Sandbox Runtime | ExecutionRequest | ExecutionResult | Rust |
| Studio | 用户操作 | API 请求 | React |

## Runtime 执行流程
校验 Agent 和会话 → 创建 run_id → 读取 Prompt 与历史 → 构建上下文 → 调用模型 → 校验 Tool Call → Policy 授权 → 执行工具 → 回填结果 → 结束或继续 → 保存事件与结果。

V0.2 起实现工具调用循环（轮次上限 `MAX_TOOL_ITERATIONS`）；V0.3 起
`execution_type=executor` 的工具在 Docker 容器中执行，产物落在
`ARTIFACT_DIR/<tenant>/<conversation_id>/<invocation_id>/`（历史产物兼容旧布局）。

## 协议
V0.1 浏览器到后端使用 REST JSON。V0.2 起提供 SSE 推送与断线续传；Python 到 Rust
Executor 使用 **stdin/stdout 上的版本化 JSON**（`schema_version=1`），一次调用一个
执行器进程，超时由 Rust 侧杀容器。跨语言契约采用 OpenAPI / JSON Schema，Python
Pydantic、Rust Serde、TypeScript 生成类型；所有事件带 schema_version。

## 部署演进
开发 SQLite + 单 FastAPI 进程。生产 PostgreSQL；Redis 做缓存、锁、限流；工作流默认进程内，可切换 Temporal 管长任务；对象存储支持本地、WebDAV 与 S3 兼容端点（含 MinIO，产物默认仍落本地 `ARTIFACT_DIR`）；知识库向量检索使用本地分桶索引，未引入 Qdrant/pgvector/HNSW（Qdrant 仅为记忆库的可选索引后端）；Rust Executor 运行在能访问 Docker daemon 的受控宿主机/runner 上，当前由后端按次拉起子进程。

### 独立维护进程

默认部署由 Web 进程运行后台维护任务。需要将维护任务独立部署时，先完成数据库迁移和初始化，再为所有 Web 副本设置 `WEB_MAINTENANCE_ENABLED=false`，并从 `backend/` 使用同一套配置启动一个 `python -m app.maintenance_worker` 进程。数据库及涉及文件的任务所用目录必须对维护进程可用。

维护进程目前只支持单副本。调度、索引、备份等任务由该进程运行。终端回收仍由拥有会话的 Web 进程负责，浏览器与终端会话仍受进程边界约束。
