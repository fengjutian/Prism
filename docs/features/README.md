# Prism 功能文档索引

本目录存放**功能级**文档：设计稿、对标清单、实现说明。总体架构与接口契约在上一层
（`architecture.md` / `api-contract.md` / `data-model.md` / `security.md`）。

## 按主题浏览

- [Agent 与协作](agents/)
- [对话与上下文](conversations/)
- [知识与搜索](knowledge/)
- [模型与网关](models/)
- [工具与技能](tools/)
- [执行器与产物](execution/)
- [工作流与审批](workflows/)
- [外部集成](integrations/)
- [安全与治理](governance/)
- [运维与用量](operations/)
- [客户端与偏好](client/)
- [企业任务](tasks/)（写文档 / 做 PPT / 画图做视频 / 市场调研）
- [规划与盘点](planning/)

## 状态一览

| 功能 | 状态 | 文档 | 提交 |
|---|---|---|---|
| 会话模式 Ask / Plan / Craft | ✅ 已实现 | [conversation-modes.md](conversations/conversation-modes.md) | `68287ff` |
| Agent Harness（可独立搬走的循环） | ✅ 已实现 | [agent-harness.md](agents/agent-harness.md) | 本次改动 |
| 目标持续执行与验收循环（阶段推进 / 任务树 / 自主规划 / 阶段验收 / 风险干预） | ✅ 已实现 | [goal-driven-execution.md](agents/goal-driven-execution.md) | 本次改动 |
| Agent 运行时可靠性门禁（专项检查清单 + CI 工作流） | ✅ 已实现 | [runtime-reliability-gate.md](agents/runtime-reliability-gate.md) | 本次改动 |
| 定时任务 cron | ✅ 已实现 | [cron.md](workflows/cron.md) | `b99d2b2` |
| 人工审批 HITL（含多级审批、超时自动拒绝） | ✅ 已实现 | [hitl.md](workflows/hitl.md) | `e5bf6e3` + 本次改动 |
| Agent 自定义头像 | ✅ 已实现 | [agent-avatars.md](agents/agent-avatars.md) | 本次改动 |
| 评测 Agent 与工作区隔离（`eval:` 前缀 + 列表默认过滤 + 展开开关） | ✅ 已实现 | [eval-agents.md](agents/eval-agents.md) | 本次改动 |
| 个人资料与个人头像（`/profile`） | ✅ 已实现 | [profile.md](client/profile.md) | 本次改动 |
| 上下文压缩（历史摘要） | ✅ 已实现 | [context-summary.md](conversations/context-summary.md) | `072c456` |
| 文案辅助（草稿润色、标题建议） | ✅ 已实现 | [text-assist.md](conversations/text-assist.md) | 本次改动 |
| 长期记忆 | ✅ 已实现 | [long-term-memory.md](knowledge/long-term-memory.md) | `0156a28` |
| 独立记忆库（搬运 octop-memory） | ✅ M5 已完成（可选向量索引、独立 MCP 进程、去重压缩）· 记忆页浏览器复核未完成 <!-- acceptance: memory-library-browser-review status: implemented_pending_env --> | [memory-library.md](knowledge/memory-library.md) | 本次改动 |
| 子代理 | ✅ 已实现 | [subagents.md](agents/subagents.md) | `3d4cd95` |
| 专家智能层（子代理表现样本、评分与推荐） | ✅ 后端首版已实现 <!-- acceptance: expert-intelligence-ui status: in_progress --> | [expert-intelligence.md](agents/expert-intelligence.md) | 本次改动 |
| 知识库 RAG | ✅ 已实现 | [knowledge-base.md](knowledge/knowledge-base.md) | `1c6ad7c` + `981d1f8`（前端界面） |
| 网页爬虫（独立脚本 + 侧栏 `/crawler` 页面：抓取 → 本地 HTML / 文本 / manifest） | ✅ 已实现 | [standalone-crawler.md](tools/standalone-crawler.md) | 本次改动 |
| 知识库原件保留（下载/清理/重解析的基础） | ✅ 已实现（默认关） | [knowledge-originals.md](knowledge/knowledge-originals.md) | 本次改动 |
| 跨知识库移动文档与文件夹 | ✅ 已实现（同嵌入模型校验、审计、目录层级保持） | [knowledge-base.md](knowledge/knowledge-base.md#跨知识库移动) | 本次改动 |
| 知识图谱（实体/关系抽取、图谱检索、构建进度） | ✅ 已实现（片段缓存、自动重建、多跳与过滤、实体详情、全链路敏感度过滤、实体别名/推荐/预览、社区摘要接入检索与引用、增量摘要、力导向画布交互、多分辨率社区、模型指代消解建议、GraphRAG 对照评测） | [knowledge-base.md](knowledge/knowledge-base.md#知识图谱) / [graphrag-evaluation.md](knowledge/graphrag-evaluation.md) | 本次改动 |
| 用量报表 | ✅ 已实现 | [usage-report.md](operations/usage-report.md) | `6da4f8a` |
| 计费与成本口径 | ✅ 已实现 | [cost-accounting.md](operations/cost-accounting.md) | 见文档 §5 |
| 工具结果大 payload 旁路 | ✅ 已实现 | [tool-result-offload.md](tools/tool-result-offload.md) | `f078685` + `b0788b2` |
| MCP 写入防重与结果核验（幂等键 + 状态查询工具） | ✅ 已实现 | [mcp-operation-recovery.md](tools/mcp-operation-recovery.md) | 本次改动 |
| 执行器输入文件挂载 | ✅ 已实现 | [executor-input-mounts.md](execution/executor-input-mounts.md) | `2b21efb` + `8869264` |
| 可观测中心 | 🟡 持续开发 | [observability.md](execution/observability.md) | — |
| 产物中心 | ✅ 已实现 | [artifact-center.md](execution/artifact-center.md) | `a05a5bf` |
| 备份与恢复 | ✅ 已实现 | [backup.md](operations/backup.md) | `ebe05ea` |
| 迁移前数据库备份（SQLite / PostgreSQL / MySQL，备份失败即中止迁移） | ✅ 已实现 | [migration-backups.md](operations/migration-backups.md) | 本次改动 |
| 备份自动调度 + 远端镜像（StorageBackend / WebDAV） | ✅ 已实现（默认关闭） | [backup-schedule.md](operations/backup-schedule.md) | 本次改动 |
| 运行时配置管理（租户级覆盖、加密落库、热生效） | ✅ 已实现（默认关闭） | [runtime-settings.md](operations/runtime-settings.md) | 本次改动 |
| 本地开发运行时文件（`.runtime/` 目录约定与保留规则） | ✅ 已实现（开发态路径约定；正式数据目录不清空） | [runtime-files.md](operations/runtime-files.md) | 本次改动 |
| 服务端 i18n（错误文案按语言翻译） | ✅ 已实现（默认关闭） | [server-i18n.md](operations/server-i18n.md) | 本次改动 |
| 版本信息与更新可用性检查（不做自更新） | ✅ 已实现（更新检查默认关闭） | [version-and-update-check.md](operations/version-and-update-check.md) | 本次改动 |
| 降级登记表（部署级能力降级快照） | ✅ 已实现（16 项能力探测 + 运行时设置页展示） | [graceful-degradation.md](operations/graceful-degradation.md) | 本次改动 |
| 人设运行时切换（人设是叠加层，不是提示词的一部分） | ✅ Agent 编辑页支持选择与清除 | [persona-runtime-switch.md](agents/persona-runtime-switch.md) | 本次改动 |
| 提供商预设 + Anthropic 适配器 + 目录库能力存储 | ✅ 已实现（前端预设改读接口，能力可界面编辑） | [model-provider-presets.md](models/model-provider-presets.md) | 本次改动 |
| 本地模型下载与目录管理（Ollama） | ✅ 已实现（默认关闭；前端不做） | [ollama-model-management.md](models/ollama-model-management.md) | 本次改动 |
| 工具目录 catalog（把工具按场景打包） | ✅ 工具页可管理与应用（默认关闭） | [tool-catalog.md](tools/tool-catalog.md) | 本次改动 |
| 首启向导与 TLS（出厂不再带默认口令） | ✅ Web 与桌面登录入口支持创建首个管理员 | [first-run-setup.md](operations/first-run-setup.md) | 本次改动 |
| OAuth 授权码登录 / LDAP 登录 | ✅ 已实现（默认关闭） | [oauth-ldap.md](governance/oauth-ldap.md) | 本次改动 |
| SSO Cookie 会话 + CSRF 防护 | ✅ 已实现（默认关闭；cookie 与 CSRF 同一开关） | [cookie-session.md](governance/cookie-session.md) | 本次改动 |
| ONNX 嵌入后端（本地语义模型） | ✅ 已实现（默认关；模型文件不入库，受控目录可下载；独立推理接口 `/api/v1/onnx`） | [onnx-embedding-backend.md](models/onnx-embedding-backend.md) | 本次改动 |
| 语音 STT / TTS | ✅ 基础接口、工具、聊天录音入口、WebSocket 实时转写与租户音色管理已实现（实时流默认关） | [voice-stt-tts.md](models/voice-stt-tts.md) | 本次改动 |
| 会话分叉 fork | ✅ 已实现 | [conversation-fork.md](conversations/conversation-fork.md) | `8aa6553` |
| 会话历史版本化（自动存版 / 手动存版 / 按快照恢复） | ✅ 已实现（默认保留 20 版） | [conversation-versions.md](conversations/conversation-versions.md) | 本次改动 |
| 通用 webhook 通道 | ✅ 已实现 | [webhook-channel.md](integrations/webhook-channel.md) | `ae7df14` |
| 多渠道网关（钉钉 / 企业微信 / 微信公众号 / 飞书） | ✅ 已实现（文本、验签、去重、主动推送；个人微信与富媒体不做） | [multi-channel-gateway.md](integrations/multi-channel-gateway.md) | 本次改动 |
| 机器人创建器 | 🟡 后端/前端向导、`lark-oapi.register_app` 扫码链路与二维码 PNG 已实现；真实飞书扫码仍待外部环境联调 | [bot-creator.md](integrations/bot-creator.md) | 本次改动 |
| IM 渠道网关独立包 `prism-gateway` | 🚧 P0–P2 已实现（P2 本地测试；compose 未实跑），P3 飞书/mention/注册已接（真实飞书未联调）· 真实 compose 双容器闭环未跑通 <!-- acceptance: im-gateway-compose status: implemented_pending_env -->；语音/文件/视频解析未做 <!-- acceptance: im-gateway-media status: planned --> | [im-gateway-package.md](integrations/im-gateway-package.md) | 本次改动 |
| L2 网关服务凭据安全评审 | ✅ 第一轮完成：方法/路径绑定、body 上限、no-store、轮换双 key；残留网络策略/mTLS | [im-gateway-security-review.md](integrations/im-gateway-security-review.md) | 本次改动 |
| 本地模型（Ollama） | ✅ 已实现 | [local-model-ollama.md](models/local-model-ollama.md) | `dd557ba` |
| 插件化工具协议 | ✅ 已实现（清单 v2 / 三种 kind / 市场与版本升级 / 每 Agent 配置 / 插件自带前端 / 钩子运行时 / 内置供给 23 个 / Octop `octop_ui` 包络兼容） | [plugin-protocol.md](tools/plugin-protocol.md) | 本次改动 |
| 插件平台 v3（Dify 蓝本） | ✅ v3.0 已交付（清单/发现、SDK、长驻运行时、tool/hook/skill/同源 ESM app、每包 venv、市场安装/上传/升级、管理列表与按组件注册）；v3.x 待补：流式、模型调用钩子、model/channel/datasource/trigger、iframe、签名 <!-- acceptance: plugin-platform-v3-runtime status: in_progress --> | [plugin-platform-v3.md](tools/plugin-platform-v3.md) | 本次改动 |
| 钩子插件（kind=hook） | ✅ 已实现（`before_tool` / `after_tool`，租户级启用，失败放行） | [plugin-hooks.md](tools/plugin-hooks.md) | 本次改动 |
| 插件扩充第二批（`http_request` / `pii_redact` / `chart_card` / `csv_sql` / `text_diff` / `cron_describe` / `webhook_send` / `ip_calc` / `url_toolkit` / `path_guard`） | ✅ 已实现 | [plugin-expansion-plan.md](tools/plugin-expansion-plan.md) | 本次改动 |
| 本地技能导入与管理 | ✅ 已实现 | [local-skill-import.md](tools/local-skill-import.md) | `face629` |
| 技能包与 SkillHub | ✅ 已实现 | [skill-packages.md](tools/skill-packages.md) | 见文档 §7 |
| Agent 配置版本与回滚 | ✅ 已实现 | [agent-versions.md](agents/agent-versions.md) | `ecd1768` |
| Agent 发布与灰度 | ✅ 已实现（含界面） | [agent-releases.md](agents/agent-releases.md) | 见文档 §5 |
| Secret 管理与注入 | ✅ 已实现（含界面） | [secrets.md](governance/secrets.md) | 见文档 §5 |
| Python SDK 与 CLI | ✅ 已实现 | [sdk-cli.md](integrations/sdk-cli.md) | 见文档 §4 |
| 多 Agent 协作（团队） | ✅ 已实现（含界面） | [team-collaboration.md](agents/team-collaboration.md) | 见文档 §4 |
| 持久化工作流 | ✅ 进程内后端；⏳ 待真实 Temporal 服务验证 <!-- acceptance: durable-workflows-temporal status: implemented_pending_env --> | [durable-workflows.md](workflows/durable-workflows.md) | 见文档 §4 |
| 工作流 DSL 与步骤级续跑 | ✅ 已实现（七类节点含 script、节点级续跑、审批、mermaid 视图、**React Flow 拖拽画布**）· 通用节点已落地 <!-- acceptance: workflow-general-nodes status: implemented --> | [workflow-dsl.md](workflows/workflow-dsl.md) | 见文档 §6 |
| 工作流表达式增强 + 沙箱脚本节点 | ✅ 已实现（白名单函数/下标/三元；script 在隔离执行器跑，默认需审批） | [workflow-expressions-and-script.md](workflows/workflow-expressions-and-script.md) | 本次改动 |
| 审计视图（筛选 / 链校验） | ✅ 已实现 | [audit-view.md](governance/audit-view.md) | `00d2cb1` |
| 斜杠命令（服务端命令目录） | ✅ 已实现 | [slash-commands.md](conversations/slash-commands.md) | `4275086` |
| 技能管理界面 | ✅ 已实现 | [skills-ui.md](tools/skills-ui.md) | `fb5b814` |
| 上下文占用分解 | ✅ 已实现 | [context-breakdown.md](conversations/context-breakdown.md) | `b4b3fb1` |
| 上下文占用分解接 token 口径 | ✅ 已实现（默认关闭） | [context-token-breakdown.md](conversations/context-token-breakdown.md) | 本次改动 |
| 上下文超预算裁剪 | ✅ 已实现 | [context-trim.md](conversations/context-trim.md) | `7324031` |
| 执行器网络白名单 | ✅ 已实现 | [executor-network.md](execution/executor-network.md) | `a5fb73c` |
| 执行器网络白名单（出口代理实现） | ✅ 已实现 | [executor-network-allowlist.md](execution/executor-network-allowlist.md) | `a5fb73c` + `d74f8c8` |
| 沙箱后端可切换（Docker / gVisor） | ✅ 已实现（Firecracker 另见下条） | [executor-sandbox-backends.md](execution/executor-sandbox-backends.md) | `a5fb73c` |
| Firecracker 微虚拟机后端 | ✅ 已实现（需 Linux + KVM；端到端未在真实 KVM 上验证）<!-- acceptance: firecracker-microvm status: implemented_pending_env --> | [executor-firecracker.md](execution/executor-firecracker.md) | 见文档 §5 |
| 独立沙箱包 `prism-sandbox`（Rust crate；轻量后端 + Docker 选项） | 🚧 bwrap 与 oci 已接入；桌面 Shell 默认 native；bwrap/OCI 白名单已接入；executor 默认 auto（OCI → bwrap → Docker） | [sandbox-package.md](execution/sandbox-package.md) | 本次改动 |
| 借鉴 sandbox-runtime（srt）| 🚧 bwrap/OCI 网络白名单、SOCKS5、代理 token 认证、拒绝事件 JSONL/结果 `violations`/审计记录/详情/独立事件存储与查询/SSE 推送/网络事件页、按工具与命令前缀收窄（静态与动态规则）、bwrap 最小 seccomp denylist 与 Landlock helper、真实 executor+proxy+bwrap E2E（fake systemd-run）、auto、Windows ACL 崩溃恢复已实现；Windows 路线定为 AppContainer，不采用 WFP/写受限 token | [sandbox-runtime-reference.md](execution/sandbox-runtime-reference.md) | 本次改动 |
| 借鉴 pydantic/monty（轻量 Python 沙箱 + Code Mode） | ✅ 已实现（默认关闭）：`code_mode.run` 在 Monty 沙箱里编排工具（工具函数包装、共享 worker 池、实时输出、执行前类型检查、审批感知快照挂起/恢复、嵌套结果旁路、快照 HMAC/外部存储），嵌套调用仍走 ToolGateway | [code-mode.md](execution/code-mode.md) · [分析稿](execution/monty-borrowing-analysis.md) | 本次改动 |
| Executor 的 `monty` 运行时（纯计算 Python 轻量后端） | ✅ 已实现（显式 `config.runtime=monty`）：不经 Docker，无文件/网络/工具能力；配置了 image/inputs/network 会显式拒绝 | [executor-monty-runtime.md](execution/executor-monty-runtime.md) | 本次改动 |
| 执行中流式日志 | ✅ 已实现 | [executor-streaming-logs.md](execution/executor-streaming-logs.md) | `f25e2c1` |
| 用量报表 XLSX 导出 | ✅ 已实现 | [usage-xlsx-export.md](operations/usage-xlsx-export.md) | `c791b3c` |
| 工作区搜索 | ✅ 已实现 | [workspace-search.md](knowledge/workspace-search.md) | `4669682` |
| 产物内容检索 + 全文索引 | ✅ 已实现（产物落盘时建索引；子串召回 + FTS5 召回并存） | [artifact-search.md](execution/artifact-search.md) | 本次改动 |
| 聊天附件 | ✅ 已实现（默认保留原件，支持任意二进制原件，可按会话权限下载） | [chat-attachments.md](conversations/chat-attachments.md) | `94d7d09` + 本次改动 |
| 对话消息区（ChatScope 气泡 + Markdown 渲染 + 头像/时间/生成中状态） | ✅ 已实现 | [chat-messages.md](conversations/chat-messages.md) | 本次改动 |
| Canvas 对话画布（本机保存、选区改写、修改对比、HTML 静态预览） | ✅ 已实现 | [使用指南](conversations/chat-canvas.md) | — |
| 聊天页斜杠命令 | ✅ 已实现 | [chat-slash-commands.md](conversations/chat-slash-commands.md) | `f280186` |
| Office 文档解析 | ✅ 已实现 | [office-knowledge-import.md](knowledge/office-knowledge-import.md) | `48c7bdf` |
| 内置 Office 文档技能（成品技能） | ✅ 已实现（需配 `EXECUTOR_OFFICE_IMAGE`，默认不开） | [office-documents-skill.md](tools/office-documents-skill.md) | 本次改动 |
| Agent 模板目录（内置角色库） | ✅ 已实现（297 个角色，中英双份；含 22 个从 Octop 搬来的默认专家与 4 个企业任务专家） | [agent-templates.md](agents/agent-templates.md) | 本次改动 |
| 技能管理工具（对话里装/删技能） | ✅ 已实现（默认停用，需显式启用并放行） | [skill-manager.md](tools/skill-manager.md) | 本次改动 |
| 专家包机制（欢迎语 / 快捷提示 / 捆绑技能与子代理 / 默认 Agent） | ✅ 已实现 | [agent-templates.md](agents/agent-templates.md) | 本次改动 |
| 桌面客户端（Tauri 壳 / 命令面板 / 服务器切换；Sidecar 为实验性半成品） | ✅ 开发模式与连接远程服务端已验证；⚠️ Sidecar 未完成，不作发布路径；尚未完成完整安装包验证 <!-- acceptance: desktop-installer status: implemented_pending_env --> | [desktop-client.md](client/desktop-client.md) | `25094f4` |
| 产物在线预览（docx → Markdown） | ✅ 已实现 | [doc-preview.md](execution/doc-preview.md) | 本次改动 |
| Agent 人设（MBTI 16 型） | ✅ 已实现（创建时生效，不做运行时切换） | [persona-mbti.md](agents/persona-mbti.md) | `1987cd1` |
| 代码仓库操作（状态 / 差异 / 暂存 / 提交） | ✅ 已实现（默认关闭；`GIT_REPOSITORY_ROOTS` 或「组织与权限 → 仓库目录」划定范围） | [git-integration.md](tools/git-integration.md) | 本次改动 |
| 浏览器自动化（octop-browser 独立库） | ✅ P0/P1/P2 已实现，P3 部分（默认关闭；14 个工具 + 可选 `eval_js`（双开关 + 审批）+ 跳转守卫 + 会话面板 `/browser`）；Chrome 挂代理做出口管控待做 <!-- acceptance: browser-p3 status: in_progress --> | [browser-automation.md](tools/browser-automation.md) | 本次改动 |
| 授权电脑操作与屏幕视觉理解 | ✅ 已实现（默认关闭；8 个工具，有界可撤销授权 + 键鼠恒需人批 + 平台窗口白名单） | [computer-control.md](tools/computer-control.md) | 本次改动 |
| 联网检索（web_search / web_fetch） | ✅ 已实现（默认放行；`web_fetch` 开箱可用，`web_search` 需配搜索服务） | [web-search.md](tools/web-search.md) | 本次改动 |
| 工具清单（全量内置工具 / 开关 / 与 Octop 的差距） | ✅ 已整理 | [tool-inventory.md](tools/tool-inventory.md) | 本次改动 |
| 工具补齐（搬运 octop-harness；ls/glob/grep/edit/memory_get/write_todos/send_file_to_user/agent_list/cronjob.*/ask_user_question 已实现） | ✅ P0/P1/P2 已实现 | [tool-expansion-plan.md](tools/tool-expansion-plan.md) | 本次改动 |
| 记忆导入导出 | ✅ 已实现 | [memory-portability.md](knowledge/memory-portability.md) | `46c5ecf` |
| 模型发现（OpenAI 兼容目录探测） | ✅ 已实现（含本地供应商管理与新建 Agent 的默认模型） | [model-discovery.md](models/model-discovery.md) | `6fc2e83` |
| 模型能力与推理力度 | ✅ 已实现 | [model-reasoning.md](models/model-reasoning.md) | `1e779f5` |
| 提供商预设 + Anthropic 适配 + 目录库能力存储 | ✅ 已实现（含前端能力编辑区） | [model-provider-presets.md](models/model-provider-presets.md) | 本次改动 |
| 本地模型下载与目录管理（Ollama） | ✅ 后端已实现（默认关；不做前端） | [ollama-model-management.md](models/ollama-model-management.md) | 本次改动 |
| AI 网关（多上游路由 / 韧性 / token 配额） | ✅ P0–P4 已实现（入站 OpenAI 兼容层、Redis 熔断、可选 tiktoken、Redis 版 token 配额；默认仍走 DB 配额） | [ai-gateway.md](models/ai-gateway.md) | 见文档 §7/§11 |
| 资源级授权 ABAC（规则 + owner/labels + check） | ✅ 已实现（仅 Agent / 知识库） | [abac.md](governance/abac.md) | 本次改动 |
| 按工具调用次数配额（key/user/agent/tenant/global × 工具 × 窗口） | ✅ 已实现 · 按工具调用次数配额已落地 <!-- acceptance: tool-call-quota status: implemented --> | [tool-call-quota.md](governance/tool-call-quota.md) | 本次改动 |
| 审计哈希链外部锚定（db / file / http 后端） | ✅ 已实现 | [audit-anchoring.md](governance/audit-anchoring.md) | 本次改动 |
| 企业信息保密（数据分级 / 外发矩阵 / 导出与留存管控） | 🚧 P0 + P1 大部分已实现；P2 已做本地 KMS 信封加密、备份加密、下载/预览水印、文本/OOXML/PNG/PDF 文件级不可见水印、规则/LLM 分级建议（真实云 KMS/取证级水印待做） | [information-confidentiality.md](governance/information-confidentiality.md) | 本次改动 |
| 知识库索引队列与 OCR 钩子 | ✅ 已实现 | [knowledge-index-queue.md](knowledge/knowledge-index-queue.md) | `6c61a3b` |
| 知识库优化需求（检索质量 / 文档治理 / 原件与 Agent 体验） | ✅ P0/P1/P2 已交付（向量分桶索引、混合召回 + Rerank、标签/标题过滤、外部推送同步、全文注入、.xls/altChunk） | [knowledge-base-roadmap.md](knowledge/knowledge-base-roadmap.md) | `ee47d74` + 本次改动 |
| 存储后端抽象 | ✅ 已实现（协议 + local 实现 + **WebDAV 远端实现** + 可插拔注册） | [storage-backends.md](operations/storage-backends.md) | 见文档 §6 |
| MCP 服务器管理与市场 | ✅ 已实现（清单 + 本地目录市场 + **zip 包上传** + 安装/卸载 + **stdio / streamable-http 双传输** + 环境隔离） | [mcp-servers.md](tools/mcp-servers.md) | 见文档 §6 |
| 管理员后台（平台超管控制台） | ✅ 已实现（含前端控制台页）· 跨租户管理员视图已落地 <!-- acceptance: cross-tenant-admin-view status: implemented --> | [admin-console.md](governance/admin-console.md) | 见文档 §6 |
| 成员邀请（一次性令牌 / 按邮箱认领身份） | ✅ 已实现 | [membership-invitations.md](governance/membership-invitations.md) | 本次改动 |
| 跨租户 impersonation（限时 / 只读或读写 / 全审计） | ✅ 已实现（仅平台超管） | [impersonation.md](governance/impersonation.md) | 本次改动 |
| 用户组与按组资源共享（组成员 / 共享 read·use / 移出即失效） | ✅ 已实现（仅 Agent 接入；含前端面板与共享弹窗） | [user-groups.md](governance/user-groups.md) | 本次改动 |
| 专家市场发布（JSON 包 / 签名 / 安装卸载） | ✅ 已实现（租户内市场） | [expert-market.md](agents/expert-market.md) | 本次改动 |
| 受控命令控制台（白名单 / 独立容器 / 非状态化） | ✅ 已实现（会话模式默认关；有 TTL 的会话工作区，不是任意 shell） | [terminal.md](tools/terminal.md) | 本次改动 |
| OAuth 授权码登录 / LDAP 绑定 | ✅ 已实现（默认关；LDAP 需可选依赖 ldap3） | [oauth-ldap.md](governance/oauth-ldap.md) | 本次改动 |
| WebSocket 网关 | ✅ 已实现（默认关；鉴权与 Origin 校验；前端已接入，SSE 仍是主通道） | [ws-gateway.md](integrations/ws-gateway.md) | 本次改动 |
| 偏好设置（服务端持久化，按人） | ✅ 已实现（`users` 表 + 按人存 + 前端远端同步与设置页） | [preferences.md](client/preferences.md) | 见文档 §6 |
| 二进制读取守卫、图片工作区中间件 | ✅ 已实现（字节入口 + **执行器 stdout** + 图片中间件） | [binary-guard.md](execution/binary-guard.md) | 见文档 §6 |
| AI 对话增强候选清单（223–300 号及早期候选项） | 📚 暂缓开发 | [ai-chat-backlog.md](planning/ai-chat-backlog.md) | — |
| Octop 功能全景（对齐基线） | 📚 参考 | [octop-feature-inventory.md](planning/octop-feature-inventory.md) | `414db2d` |
| Octop 平铺路由映射 | 📚 参考 | [octop-flat-route-map.md](planning/octop-flat-route-map.md) | — |
| 已立项待开发清单（脚本节点、专家市场、通用流程引擎、impersonation、语义缓存、Prompt 防火墙） | ✅ 9 项已全部实现 <!-- acceptance: planned-backlog-v12 status: implemented --> | [planned-backlog.md](planning/planned-backlog.md) | — |
| 半成品缺口补齐计划（🟡 21 项逐项设计与验收口径） | ✅ 21 项已全部实现 <!-- acceptance: gap-closing-plan status: implemented --> | [gap-closing-plan.md](planning/gap-closing-plan.md) | — |
| 连接器（目录 + 用户级 OAuth + MCP 装配） | ✅ P1 + P2 已实现（默认关；两种作用域；OAuth 授权/刷新；工具与 Agent 白名单；设置页面板；CLI 子命令；目录 24 条，含厂商官方远程 MCP） | [connectors.md](integrations/connectors.md) | 本次改动 |
| 实例互联 Bridge（跨实例使用对端 Agent） | ✅ 已实现（默认关；连接页 / CLI / 按连接限流 / 远程审批） | [instance-bridge.md](integrations/instance-bridge.md) | 本次改动 |
| 私有化部署（Helm Chart 与多副本） | 🚧 单副本 Helm 基线、probe/schema 检查、迁移锁、leader lease、worker 心跳/超时恢复、Redis 事件流扇出与 ClientIP 浏览器粘性已落地；集中化浏览器会话未做 <!-- acceptance: multi-replica-browser-session status: in_progress -->；镜像未实际构建过 <!-- acceptance: container-image-build status: deferred --> | [private-deployment.md](operations/private-deployment.md) | 本次改动 |
| 渐进式工具加载（tool_search + deferred schema） | 🚧 P0 已实现（默认关；词法检索；关闭时 payload 逐字节不变） | [progressive-tool-loading.md](tools/progressive-tool-loading.md) | 本次改动 |
| 摘要输入上限与上下文溢出降级 | 🚧 P0 已实现（默认关；占位摘要会推进覆盖范围） | [summarization-limits.md](conversations/summarization-limits.md) | 本次改动 |
| fastmcp 技能（REST / OpenAPI → MCP 服务器） | 🚧 P0 已实现（内置技能，默认停用；模板内联在 SKILL.md） | [fastmcp-skill.md](tools/fastmcp-skill.md) | 本次改动 |
| 企业任务总纲（四个任务的共用底座与分阶段） | ✅ P0–P3 已实现（任务入口与会话级任务预算已补） | [enterprise-tasks.md](tasks/enterprise-tasks.md) | 本次改动 |
| 写文档任务（体裁层技能 + 模板 + 分次续写 + 校验三段） | ✅ P0 已实现，P1 已补（上传附件落产物、章节级变更说明、`visually_reviewed` 事件判定） | [document-authoring.md](tasks/document-authoring.md) | 本次改动 |
| 做 PPT 任务（母版版式 + 页面预算 + 逐页核对 + 讲稿） | ✅ P0 已实现，P2 预览/`.pptx` 资源白名单/页面预算自检/原生/图片图表页脚本/技能包模板挂载已补 | [deck-authoring.md](tasks/deck-authoring.md) | 本次改动 |
| PPT 批量制作与失败恢复（六页一批 + 断点续跑 + 局部修复） | ✅ 已实现 | [deck-recovery.md](tasks/deck-recovery.md) | 本次改动 |
| 画图、做视频与生成语音（本地图表；生成式图/视频/音频走 provider） | ✅ 图表、DOT 示意图、`media.generate_image`、按图片或 pptx 生成 `video.slideshow`、异步 `media.generate_video`、`media.generate_audio` 与前端 image/video 媒体块已实现；视频可播放性未验证 <!-- acceptance: video-playability status: implemented_pending_env --> | [visual-and-video.md](tasks/visual-and-video.md) | 本次改动 |
| 市场调研（证据表 + 工作流并发 + 可回源报告） | ✅ 技能、证据字段、xlsx 渲染、四件套渲染脚本、`prompt_injection` 规则集与 6 路调研工作流模板已实现 | [market-research.md](tasks/market-research.md) | 本次改动 |
| 执行验收、模型路由和截图对比（自动拆解 + 复核 + 覆盖编号） | ✅ 已实现（`AUTO_ACCEPTANCE=true` 默认开） | [acceptance-routing.md](execution/acceptance-routing.md) | `a158df14` |
| Executor 持久化任务与容器加固（job 队列 + 独立 worker） | ✅ 已实现 | [executor-job-lifecycle.md](execution/executor-job-lifecycle.md) | `2473d9d7` |
| 自主交付评测（真实模型 + 工具 + 临时库的七场景回放） | 🟡 7 个场景 4 个完整通过 <!-- acceptance: live-benchmark status: implemented_pending_env --> | [live-benchmark.md](execution/live-benchmark.md) | `a7971655` |
| Agent 事实依据与验证（检索 / 生成 / 输出 / 写入四道边界） | ✅ 已实现 | [grounding.md](governance/grounding.md) | `56553c67` |
| 桌面项目 Shell 工具（安装 / 构建 / 启动受控执行） | ✅ 已实现（默认关） | [project-shell.md](operations/project-shell.md) | `e7ddafaa` |
| 为 Agent 配置额外工具（`PRISM_TOOL_SCOPES`） | ✅ 已实现（默认关） | [scoped-tools.md](operations/scoped-tools.md) | `58fd5019` |
| 桌面端 Shell 执行模式（本机受控 / 沙箱 / 容器） | ✅ 已实现 | [shell-execution.md](operations/shell-execution.md) | `ab1c2d4e` |
| 浏览器运行诊断（控制台 / 失败请求 / 慢请求） | ✅ 已实现（需 `BROWSER_ENABLED`） | [browser-diagnostics.md](tools/browser-diagnostics.md) | `93c0d4d5` |
| 授权项目代码导航（Tree-sitter 符号 / 定义 / 引用） | ✅ 已实现（默认关） | [code-navigation.md](tools/code-navigation.md) | `11697339` |
| Python / Rust / SQLite / Git 工具 | ✅ 已实现（默认关） | [developer-tools.md](tools/developer-tools.md) | `51436abd` |
| 本机文档与媒体工具（PDF / Word / Excel / PPT / 图片 / 视频） | ✅ 已实现（按名称单独授权；需本地目录授权 + 编辑权限） | [local-media.md](tools/local-media.md) | `97be33bb` |
| 高级文件与办公工具（文件清单 / 文档编辑 / 表格 / 日程 / 图表） | ✅ 已实现（按组授权；需本地目录授权 + 编辑权限） | [advanced-local.md](tools/advanced-local.md) | `bfc7209f` |
| 两批本地工具清单（快照 / 增量 / 目录树 / 交付清单 / PDF / Visio / 格式转换） | 🚧 进行中（工具组已接入，文档随实现同步） | [pro-local.md](tools/pro-local.md) | 本次改动 |
| 通用工具元数据 | 🚧 进行中 | [tools/tool-metadata.md](tools/tool-metadata.md) | 本次改动 |
| 第三、四批开发工具（源码报告 / 窗口作用域 / 契约报告 / Git 历史报告 / SQLite 报告） | 🚧 进行中（工具组已接入，文档随实现同步） | [developer-suite.md](tools/developer-suite.md) | 本次改动 |
| 本地 API 测试（本地起服务、跑接口样例、比对响应） | 🚧 进行中 | [api-lab.md](tools/api-lab.md) | 本次改动 |
| 网站复刻验收与工作流检查（页面比对 / 浏览器工作流） | 🚧 进行中 | [website-workflow.md](tools/website-workflow.md) | 本次改动 |
| Prism 工具能力矩阵（110 项，离线重算快照） | 📚 只读快照 | [tool-matrix.md](tools/tool-matrix.md) | `b70faa6b` |
| 工具缺口、重叠与交付顺序 | 📋 计划 | [tool-roadmap.md](tools/tool-roadmap.md) | `1926ec95` |
| Agent 执行前评估与故障处理（执行前模拟 + 故障处置接口） | ✅ 已实现 | [execution-safeguards.md](agents/execution-safeguards.md) | 本次改动 |
| 记忆画布（工作区「记忆 → 记忆画布」可视化编辑） | ✅ 已实现 | [memory-atlas.md](knowledge/memory-atlas.md) | 本次改动 |
| 安全中心（本地安全检查、依赖审计导入与复核记录） | 🚧 进行中（第一阶段已落地；第二至四阶段为设计草案）<!-- acceptance: security-center-phases status: planned --> | [security-center.md](operations/security-center.md) | 本次改动 |
| Agent 工具绑定与授权（绑定上限、模板差异比对） | ✅ 已实现 | [agent-tool-access.md](tools/agent-tool-access.md) | 本次改动 |
| PPT 多元素排版（默认规划与渲染复核） | ✅ 已实现 | [ppt-composition.md](tools/ppt-composition.md) | 本次改动 |

## 已实现能力（本仓）

按能力域列出，便于回答「这个项目现在能做什么」：

| 域 | 能力 | 关键位置 |
|---|---|---|
| 对话 | 会话/消息、会话模式三档 | `api/routes.py`、`services/conversations/conversation_modes.py` |
| Agent | CRUD、技能绑定 | `api/routes.py`、`services/skills_catalog/skills.py` |
| Agent 配置版本 | 保存后自动存版、手动里程碑、回滚（只改快照字段） | `services/agents/catalog/agent_versions.py`、`api/v1/agents/agent_version.py`、`frontend/src/features/agents/AgentEditor.tsx` |
| Agent 发布 / 灰度 | 发布快照、stable/canary 两通道、按会话粘性分流、转正与撤回 | `services/agents/catalog/agent_releases.py`、`api/v1/agents/agent_release.py`、`agent_runtime.py` |
| Secret | AES-256-GCM 存储、Agent 级绑定、`{{secret:NAME}}` 参数替换、只记名称的审计 | `services/governance/secrets.py`、`api/v1/governance/secret.py`、`tooling/tool_gateway.py` |
| 工具治理 | 注册 → JSON Schema → policy → 审计 → 执行；内建白名单 | `services/tooling/core/gateway.py`、`tool_executor.py` |
| 大 payload 旁路 | 结果剥离 + `artifact.read` 取回，模型上下文不被撑爆 | `services/tooling/core/offload.py`、`agent_runtime.py` |
| 隔离执行器 | Docker 沙箱、产物收集、只读输入挂载（仅本租户产物）、产物中心界面 | `services/tooling/core/executor.py`、`services/artifacts/service.py`、`rust-executor/src/docker.rs`、`frontend/src/features/artifact-center/ArtifactPanel.tsx` |
| MCP | stdio 客户端、连接池、串行化、空闲回收 | `services/integrations/mcp_client.py`、`mcp_pool.py` |
| 运行 | 运行记录、事件流、SSE、断线续传 | `api/v1/execution/run.py`、`services/execution/run_stream.py` |
| 定时任务 | cron 表达式、进程内调度、执行记录 | `services/scheduling/cron.py`、`cron_scheduler.py`、`api/v1/execution/cron.py` |
| 人工审批 | 工具挂起、批准/拒绝、检查点续跑 | `services/governance/approvals.py`、`tool_gateway.py`、`api/v1/governance/approval.py` |
| 上下文压缩 | 历史摘要替代整条丢弃、增量摘要 | `services/conversations/summarizer.py`、`agent_runtime.py`、`context.py` |
| 上下文占用分解 | 分项占用视图 + 工具结果/工具定义单独计量 + 超预算标记 | `services/conversations/context.py` `build_breakdown` |
| 上下文超预算裁剪 | 工具循环请求前裁回预算内，工具调用与结果成对处理 | `services/conversations/context.py` `trim_to_budget`、`agent_runtime.py` `_trim_context` |
| 长期记忆 | 词法召回、按需注入、会话提炼 | `services/memory_store/memory.py`、`api/v1/knowledge/memory.py` |
| 子代理 | 派生完整子运行、深度上限、结果回灌 | `services/agents/collaboration/subagents.py`、`tool_gateway.py` |
| 知识库 | 切块、向量化、词面门控检索、工具接入、前端界面 | `services/knowledge_base/knowledge.py`、`embeddings.py`、`api/v1/knowledge/knowledge.py`、`frontend/src/features/knowledge/KnowledgePanel.tsx` |
| 网页爬虫 | 独立脚本子进程、任务状态、日志与本地文件下载、侧栏页面 | `services/crawler/runner.py`、`api/v1/crawler.py`、`frontend/src/features/crawler/CrawlerPanel.tsx` |
| 用量报表 | 总量、时间序列、维度分解、token 口径与覆盖率、前端界面 | `services/usage_reporting/usage.py`、`api/v1/operations/usage.py` |
| 计费与成本 | 运维配置的价格表、运行级成本快照、金额与覆盖率、平台超管跨租户视图 | `services/usage_reporting/pricing.py`、`services/usage_reporting/costing.py`、`api/v1/operations/usage.py` |
| 用量 XLSX 导出 | 单表时间序列导出，口径与屏幕一致 | `services/usage_reporting/usage_xlsx.py` |
| 工作区搜索 | 跨 Agent/会话/消息/记忆/知识库文档/产物元数据 | `services/artifacts/workspace_search.py`、`api/v1/knowledge/search.py` |
| 文档解析 | txt/md/csv/log/html/pdf（pypdf）+ docx/xlsx（python-docx / openpyxl） | `services/knowledge_base/parsing.py`、`office_parsing.py` |
| 内置 Office 技能 | 内置技能播种（幂等、默认停用）+ 内置执行器工具 + Office 能力镜像；另有 `document-authoring` / `deck-authoring` / `market-research` / `chart-authoring` 四份任务技能，配套模板与图表脚本由构建生成 | `services/skills_catalog/builtin_skills.py`、`services/tooling/office/shared/execution.py`、`services/tooling/office/shared/templates.py`、`services/tooling/office/shared/charts.py`、`docker/executor-office/` |
| 数据图表 | JSON 规格 → matplotlib → PNG/SVG（镜像内 `render_chart.py`，`--build-arg CHARTS=on`）；出图后经 `png_id` 挂载进文档/幻灯片 | `docker/executor-office/charts/render_chart.py`、`services/tooling/office/shared/charts.py`、`app/builtin_skills/chart-authoring/` |
| 调研证据表 | `evidence.json` → xlsx（固定列名 / 状态枚举 / 超链接 / 冻结表头 / 状态着色；缺来源直接拒绝） | `docker/executor-office/evidence/render_evidence.py`、`services/tooling/office/shared/evidence.py`、`app/builtin_skills/market-research/` |
| 版面核对信号 | 回灌图片时把**张数**告诉模型；模型不支持图像时明说"没送到"，并要求交付时标注未核版面 | `services/agents/runtime/agent_runtime.py`（`_attach_workspace_images`）、[binary-guard.md](execution/binary-guard.md) |
| Agent 模板 | 内置角色库（297 个角色，含 4 个企业任务专家）+ 目录浏览 + 按模板一键创建 Agent + 专家包捆绑技能/子代理 | `services/agents/catalog/agent_templates.py`、`api/v1/agents/agent_template.py`、`app/agent_templates/`（`experts.json`）、`frontend/src/features/agents/templates/AgentTemplatePicker.tsx` |
| 技能管理工具 | `skill.*` 五件套（查/看/装/列/删）+ 来源获取与安全解包（SSRF 与解包防护） | `services/tooling/builtin/skills.py`、`services/skills_catalog/skill_source.py`、`app/builtin_skills/skill-manager/` |
| 产物预览 | 产物 → Markdown 在线预览（docx），转换器注册表可扩展 | `services/artifacts/doc_edit.py`、`api/tool_routes.py`、`frontend/src/features/artifact-center/ArtifactPanel.tsx` |
| Agent 人设 | 16 型 MBTI 档案 + 人设渲染 + 按人设创建 Agent + 28 题测评 | `services/persona/`、`api/v1/agents/persona.py`、`frontend/src/features/agents/templates/PersonaPicker.tsx` |
| 代码仓库 | 状态 / 差异 / 提交记录 + 暂存与提交；范围由 `GIT_REPOSITORY_ROOTS` 划定，留空即不开放 | `services/git/`、`services/tooling/builtin/git.py`、`api/v1/execution/git.py`、`frontend/src/features/git/GitPanel.tsx` |
| 索引队列 | 文件上传排队索引、任务持久化续跑、失败可见可重试、OCR 钩子 | `services/knowledge_base/index_jobs.py`、`index_worker.py`、`ocr.py`、`api/v1/knowledge/knowledge.py` |
| 聊天附件 | 随消息内联上传（base64）→ 解析成文本 → 注入上下文 | `services/conversations/chat_attachments.py`、`api/routes.py` |
| 模型能力 | 能力标记、推理力度适配、OpenAI 兼容目录探测 | `core/model_capabilities.py`、`services/model_providers/` |
| AI 网关 | 多上游路由（逻辑模型 id → 上游）、失败兜底、熔断、事前 token 配额 | `services/model_providers/gateway.py`、`registry.py`、`circuit.py`、`services/usage_reporting/quota.py` |
| 备份与恢复 | 导出/导入租户数据（merge、重算排期） | `services/backup/service.py`、`api/v1/operations/backup.py` |
| 会话分叉 | 整段/按消息复制分支、摘要边界 | `services/conversations/conversation_fork.py` |
| webhook 通道 | 入站消息、外部用户↔会话绑定 | `services/channels/core.py`、`api/v1/integrations/channel.py` |
| 多渠道网关 | 钉钉/企业微信/公众号验签解密、事件去重、后台运行与主动推送、渠道配置加密 | `services/channels/`、`api/v1/integrations/channel_admin.py`、`api/v1/integrations/channel_webhook.py`、`frontend/src/features/channels/ChannelsPanel.tsx` |
| 本地模型 | Ollama NDJSON 流与工具调用 | `services/model_providers/ollama_provider.py` |
| 插件协议 | 插件目录发现、子进程执行、租户级注册、治理链复用 | `services/integrations/plugins.py`、`api/tool_routes.py`、`frontend/src/features/tools/ToolsPanel.tsx` |
| 认证 | API Key、OIDC/JWT、三角色 RBAC | `services/identity/api_keys.py`、`core/security.py` |
| 多租户 | 数据层强制隔离、组织与成员、成员覆盖 IdP 角色 | `db/tenancy.py`、`services/identity/tenants.py` |
| 限流 | 每分钟限流、日配额（内存 / Redis） | `services/governance/rate_limit.py` |
| 审计 | 只追加 + 哈希链 + **外部锚定**（db / file / http，能检出尾部删除） | `services/audit/chain.py`、`services/audit/anchor.py`、`api/tool_routes.py` |
| 资源级授权 | ABAC 规则（主体/资源属性等值匹配、deny 优先、按资源类型显式开启）、`owner_id` + `labels`、`/abac/check` | `services/governance/abac.py`、`api/v1/governance/abac.py`、`models/entities.py` `AbacRule` |
| 工具调用配额 | 按 key/user/agent/tenant/global × 工具 × 窗口计数，原子扣减 + invocation 幂等 | `services/governance/tool_quota.py`、`services/tooling/core/gateway.py`、`api/v1/integrations/gateway.py` |
| 审计视图 | 前缀筛选（通配符转义）、动作清单、哈希链校验 | `services/audit/service.py`、`api/tool_routes.py`、`frontend/src/features/tools/ToolsPanel.tsx` |
| 斜杠命令 | 服务端命令目录 + 只读命令执行 | `services/conversations/slash.py`、`api/v1/conversations/slash.py` |
| 可观测 | OpenTelemetry trace/metrics/log 关联 | `core/telemetry.py` |
| 评测 | 评测 runner 与套件 | `evals/` |
| Agent Studio | 单 Agent 工作台：七分区配置（含头像 / 欢迎语 / 快捷提示）+ 未保存差异 + **真实 SSE 预览** + 工具可用性 + 运行事件 + **只读组成图** + **嵌入按 Agent 过滤的工作流画布** + 版本/灰度发布；只扩展 `PATCH /agents`，不新增端点 | `frontend/src/features/studio/AgentStudio.tsx`、`frontend/src/features/studio/AgentCompositionGraph.tsx`、`frontend/src/features/workflows/WorkflowsPanel.tsx`、`frontend/src/pages/agents/StudioPage.tsx` |
| 语义缓存 | 按 Agent opt-in + 全局开关；无工具/无记忆/无附件/无图片才缓存；配置指纹 + TTL + 后台清理；命中事件与统计 | `services/agents/models/semantic_cache.py`、`api/v1/governance/governance.py`、`frontend/src/features/studio/AgentStudio.tsx` |
| 内容审核 | 声明式 Rail 管线（stage/surface/action/timeout/failure_policy，deny-overrides）；租户级策略（block / redact / log）+ 正则/PII/密钥/注入预置 + **模型 rail**（覆盖对话与全部数据面）+ **grounding rail** + **tool_args 入参扫描**；策略导出/导入、版本快照与**平台模板在线 CRUD/版本化/租户覆盖**；输出流式先缓冲再检查；事件只存哈希与长度；`backend/evals/guardrails.json` 回归集 | `services/governance/rails.py`、`services/governance/guardrails.py`、`services/governance/policy_templates.py`、`api/v1/governance/governance.py`、`api/v1/governance/guardrail_snapshots.py`、`services/tooling/core/gateway.py`、`frontend/src/features/guardrails/GuardrailsPanel.tsx`、`frontend/src/features/guardrails/PolicyLibraryActions.tsx`、`frontend/src/features/admin/PlatformGuardrailTemplates.tsx` |
| 前端 | 23 个视图、模式切换、窄屏适配 | `frontend/src/` |
| 桌面客户端 | Tauri 2 壳（自绘标题栏、命令面板、服务器地址切换、桌面登录页）；Sidecar 内置后端仍为实验性 | `frontend/src-tauri/`、`frontend/src/desktop/`、`frontend/scripts/desktop-dev.mjs` |
| SDK / CLI | 零依赖 Python SDK（传输层可注入）+ `agent-platform` 命令（agents / chat / runs / usage / secrets / workflow） | `sdk/python/agent_platform/` |
| 多 Agent 协作 | 团队（协调者 + 成员）、成员清单注入、派发边界在网关强制 | `services/identity/teams.py`、`api/v1/identity/team.py`、`tooling/tool_gateway.py` |
| 持久化工作流 | 三步编排（prepare / respond / finish）、每步提交、幂等续跑；进程内 + Temporal 适配层 | `workflows/execution.py`、`workflows/backends.py`、`api/v1/execution/workflow_agent_runs.py` |
| 工作流编排 | 十一类节点（agent / tool / branch / loop / approval / noop / script / **http / form / delay / subflow**）、节点级 checkpoint 与续跑、条件出边、循环、审批/表单/延时/子流程挂起、mermaid 只读图 | `packages/workflow-dsl/src/prism_workflow_dsl/__init__.py`、`workflows/graph.py`、`workflows/nodes.py`、`workflows/http_node.py`、`frontend/src/features/workflows/WorkflowsPanel.tsx` |
| 运行时能力补强 | 批量子代理、团队并发预算、持久化并行工作流、混合工具检索、摘要质量观测 | [runtime-depth-plan.md](planning/runtime-depth-plan.md) |
| 主动关怀 | 事件驱动的主动决策、频率抑制、静默时段、去重、撤销和反馈 | [proactive-care.md](workflows/proactive-care.md) |
| 存储后端 | 产物与技能资源落盘收口到 `StorageBackend` 协议后面；本地实现 + **WebDAV 远端实现**（本地缓存 materialize）+ 可插拔注册（行为与抽象化前逐字节一致） | `services/storage/`、`services/artifacts/service.py`、`services/skills_catalog/skill_package.py` |
| MCP 服务器管理 | 服务器清单（环境变量 + 已安装取并集）、本地目录市场 + **zip 包上传**、安装/卸载（平台超管）、**stdio / streamable-http 双传输**、子进程环境隔离、连接池配置指纹 | `services/integrations/mcp_servers.py`、`services/integrations/mcp_market.py`、`services/integrations/mcp_client.py`、`services/integrations/mcp_pool.py`、`api/v1/tools/mcp.py`、`api/v1/tools/mcp_market_upload.py` |
| 管理员后台 | 平台超管跨租户控制台：概览、租户、成员、密钥、**人（按人视角）**、审计、租户启停 + 前端控制台页 | `services/operations/admin.py`、`api/v1/operations/admin.py`、`frontend/src/features/admin/AdminPanel.tsx` |
| 偏好设置 | 个人偏好按「租户 + **人**」存服务端；密钥通过 `user_id` 绑定到人，同一个人多把密钥共享偏好；前端远端同步 + 本地兜底 + 设置页 | `services/identity/users.py`、`services/identity/preferences.py`、`api/v1/identity/preference.py`、`frontend/src/preferences/Preferences.tsx` |
| 二进制守卫 / 图片中间件 | 字节入口守卫（魔数 + NUL 启发式，文本路径逐字节不变）+ **执行器 stdout/stderr 守卫**（严格 UTF-8 校验 + 协议二进制标记位）；工具产出的图片回灌给视觉模型 | `services/storage/binary_guard.py`、`services/execution/executor_client.py`、`services/artifacts/workspace_image.py`、`services/agents/runtime/agent_runtime.py`、`rust-executor/src/` |

## 待办（按不依赖外部服务优先）

| 批次 | 功能 | 依赖 | 状态 |
|---|---|---|---|
| V0.3 | Sandbox backend：Firecracker（`firecracker.rs` + `guest.rs` 已落地，需 Linux + KVM） | 沙箱运行时 | ✅ 已实现，端到端待真实 KVM 验证 |
| B4 | 平台超管与计费（跨租户视图、金额口径、`RunCost`） | 无（价格由运维配置） | ✅ 已实现，见 [cost-accounting.md](operations/cost-accounting.md) |
| B5 | 用量报表的**金额**口径（token 口径与覆盖率已落地） | 无（价格表可配置） | ✅ 已实现 |
| B6 | 知识库 OCR（扫描版 PDF）、索引任务队列（**队列已落地，见 [knowledge-index-queue.md](knowledge/knowledge-index-queue.md)**；**OCR 引擎已落地**：本地 `rapidocr` + `pymupdf` 纯 wheel 方案，另保留 `pytesseract` 实现，见 [knowledge-base.md](knowledge/knowledge-base.md)**） | OCR 引擎 | ✅ 已实现 |
| V0.4 | Temporal（持久化工作流调度） | Temporal 服务 | 进程内后端 ✅；Temporal 适配层已写，待真实服务验证 |
| V1.0 | 工作流 DSL 与步骤级续跑（执行器 + 定义/执行接口 + 只读图） | 无 | ✅ 已实现（见 [workflow-dsl.md](workflows/workflow-dsl.md)） |
| V1.0 | Agent Studio、React Flow Workflow Editor | 无 | ✅ 均已实现：画布见 [workflow-dsl.md](workflows/workflow-dsl.md) §6.2；Studio 见 [agent-studio.md](agents/agent-studio.md) |
| V1.0 | **AI 网关**（多上游路由 / 熔断 / 硬配额） | 无 | ✅ 已实现（见 [ai-gateway.md](models/ai-gateway.md)） |
| V1.0 | Agent 发布（灰度/回滚到发布点）、`Secret` | 无 | ✅ 已实现（含界面，见 [agent-releases.md](agents/agent-releases.md)、[secrets.md](governance/secrets.md)） |
| V1.0 | 多 Agent 协作（团队、任务分发） | 无 | ✅ 已实现（见 [team-collaboration.md](agents/team-collaboration.md)） |
| V1.0 | SDK / CLI（✅ [sdk-cli.md](integrations/sdk-cli.md)）、Webhook（✅ 平台无关层 [webhook-channel.md](integrations/webhook-channel.md)）、私有化部署 | 无 | 部分完成：SDK / CLI 与 webhook 已实现；私有化部署已有 `deploy/helm/prism` 单副本基线（多副本状态改造未做）；见 [private-deployment.md](operations/private-deployment.md) |
| V1.1 | 审批超时自动拒绝 / 多级审批 | 无 | ✅ 已实现，见 [hitl.md](workflows/hitl.md) §3.5 |
| V1.1 | 专家头像 | 存储后端（已有） | ✅ 已实现，见 [agent-avatars.md](agents/agent-avatars.md) |
| V1.1 | 表达式能力增强 + 沙箱脚本节点 | 隔离执行器（已有） | ✅ 已实现，见 [workflow-expressions-and-script.md](workflows/workflow-expressions-and-script.md) |
| V1.2 | 专家市场发布（打包 / 签名 / 安装 / 升级 / 卸载） | 技能包与插件市场（已有）+ 签名体系 | 📋 已立项，见 §5 |
| V1.2 | 通用流程引擎（HTTP / form / delay / subflow） | #4 + 工作流 DSL | ✅ 已实现 · 通用节点已落地，见 [workflow-general-nodes.md](workflows/workflow-general-nodes.md) <!-- acceptance: workflow-general-nodes status: implemented --> |
| V1.2 | 跨租户 impersonation | 平台超管 + 审计锚定（已有） | 📋 已立项，见 §7 |
| V1.2 | 语义缓存（无工具/无检索、低温度、同租户同 Agent、高相似阈值） | embedding 能力 | ✅ 已实现 · 语义缓存已落地，见 [semantic-cache.md](models/semantic-cache.md) <!-- acceptance: semantic-cache status: implemented --> |
| V1.2 | Prompt 防火墙 / 内容审核（block / redact / log，可插拔分类器） | 规则引擎 | ✅ 已实现（规则引擎 + 模型 rail + grounding rail；第三方 HTTP 分类器未接）<!-- acceptance: guardrails-http-classifier status: planned -->· Prompt 防火墙已落地，见 [guardrails.md](governance/guardrails.md) <!-- acceptance: prompt-firewall status: implemented --> |
| V1.3 | 企业任务 P0：写文档 / 做 PPT（技能拆分、模板、分次续写、逐页核对） | 执行器 Office 镜像（已有） | 📋 设计稿，见 [tasks/](tasks/) |
| V1.3 | 企业任务 P1：图表与示意图（镜像 charts 变体）、市场调研（证据表 + 工作流） | 镜像增量、`web_fetch` 补抓取时间与内容指纹 | 📋 设计稿，见 [tasks/](tasks/) |

完整差距清单见 [octop-feature-inventory.md](planning/octop-feature-inventory.md)。

## 写新功能文档的约定

1. 文件名用 kebab-case，与功能同名；
2. 开头写明**对标对象**与**状态**（设计稿 / 已实现）；
3. 必须有「问题 → 根因 → 方案 → 边界」四段，避免只写"怎么做"而不写"为什么"；
4. 引用代码时写 `file:line`，并在实现后回来核对行号；
5. 明确列出「不做什么」，比列出"要做什么"更能防止范围膨胀；
6. 实现完成后把状态改为「已实现」，并把提交号填进上表。
