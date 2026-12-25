# 工具缺口、重叠与交付顺序

基线见[110 项能力矩阵](tool-matrix.md)。缺口以本次默认租户的注册工具为准。其他部署、MCP、插件市场或平台 API 可能另有实现。优先处理妨碍交付的断点，其次处理重复审批和诊断成本，最后按业务需求扩展。

## 缺口和优先级

| 优先级 | 模块 | 缺口 | 交付与验收 |
| --- | --- | --- | --- |
| P0 | 目录隔离 | Git、批量读取、预览分析等共 21 项已获准但被重复过滤 | 统一受控路径识别，保证撤权和只读限制仍生效 |
| P0 | 授权 | 只能按技术前缀筛选，网站开发横跨多个分组 | 场景工具包展示风险，预选未授权且可修改的项目，批量确认后重读结果 |
| P0 | 动态发现 | 中文分词按单字匹配，易淹没精确名称和场景意图 | 增加精确名称优先和中英意图，检索范围保持为已授予的候选目录 |
| P0 | Node 验证 | 本机安装和构建已有，缺独立测试、类型检查和静态检查 | shell.test、shell.typecheck、shell.lint 分别授权和审批，固定运行同名项目脚本 |
| P1 已实现 | 网站调试 | 网络摘要与静态预览诊断难以定位运行时错误 | [浏览器运行诊断](browser-diagnostics.md)支持控制台异常、失败请求和慢请求，限制条数并脱敏 |
| P1 已实现 | 代码导航 | 文本搜索无法区分同名符号 | [代码导航](code-navigation.md)支持符号、定义、语法层引用候选与语法检查 |
| P1 已实现 | 项目生命周期 | 服务只有单个预览时限，缺启动失败原因汇总与重启 | [服务管理和后台任务](../operations/project-shell.md)支持重新审批后重启、健康检查、启动诊断和后台脚本任务 |
| P1 | Python、Rust | 已支持[固定构建、测试与检查任务](developer-tools.md) | 继续完善工具链和离线依赖诊断 |
| P2 | 数据库 | 已支持 SQLite 离线副本的只读查询、结构和执行计划 | 后续评估远程只读连接和独立凭据管理 |
| P2 | 文档与媒体 | [本机文档与媒体工具](local-media.md)已覆盖六类常用操作 | 后续扩展复杂排版和跨格式转换 |

## 重叠能力处理

| 工具或工具族 | 重叠点 | 保留边界与建议 |
| --- | --- | --- |
| local_directory.read、read_many、read_document | 读取项目文件 | 文本单文件、批量文本、文档提取分别使用，不再新增 file.read |
| local_directory.modify、edit、create | 写文件 | 整体覆盖、精确替换、新建分别保留 |
| local_directory.grep、glob、list | 查找文件 | 内容、路径模式、目录枚举分别保留 |
| workspace.managed_*、local_directory.* | 工作区读写 | 团队托管与本机授权目录分开，禁止相互回退 |
| workspace.check_links、verify_links | 链接检查 | 文件检查与运行中预览检查分开 |
| browser.compare_screenshots、workspace.compare_layout、compare_interaction | 复刻验收 | 图像、几何、交互分别保留，不再新增 visual_diff 同义工具 |
| browser.inspect_assets、network_summary、local_directory.download | 资源获取 | 发现、观察、受控下载分别保留 |
| workspace.preview.start、shell.dev.start、service.manage | 提供网站服务 | 静态快照、可信项目脚本、运维预设分别保留 |
| shell.exec、host.exec、workspace.run_script、workspace.managed_run | 运行命令 | 任意命令、固定预设、离线执行、团队执行保持不同权限 |
| package.install、shell.install | 安装依赖 | 管理员预设和项目包管理器分别保留 |
| artifact.list、artifact.files、send_file_to_user | 查找与交付 | 旁路记录、会话文件、实际交付不可混用 |
| spawn_subagent、spawn_subagents | 分派任务 | 统一发现入口，保留单个与批量调用契约 |

没有仅凭名称认定可删除的工具。本次不删除已注册项，不合并不同安全边界。

## 启用

在「工具 → 策略与审计 → 工具授权」先选 Agent，再选工具包。核对风险和工具列表后，点击「仅选择待授权项」，检查即将允许的名称，再点击「批量允许」。已授权、受限、停用和缺失的工具不会进入待授权列表。搜索和状态筛选会进一步缩小选择范围。再次点击同一个工具包可以退出。

| 工具包 | 范围 | 特别说明 |
| --- | --- | --- |
| 网站复刻 | 项目文件、浏览器采集、静态预览与检查 | 不含任意 Shell，不包含 Git 写入 |
| 项目文件编辑 | 文本搜索、创建、移动与编辑 | 只读目录仍然不能写 |
| Git 只读 | status、log、show、diff、branches、tags、tracked_files、changed_files | 目标仍须满足仓库根目录和 Agent 目录限制 |
| 本机开发 | 环境、安装、构建、端口和开发服务 | 核对项目脚本后再审批 |
| 项目验证 | 环境和 test、lint、typecheck 脚本 | 脚本缺失会报错，不会回退到任意命令 |

前一阶段的 [12 个桌面工具](../operations/project-shell.md) 和本阶段 3 个验证工具由新版启动时注册，均不在上述 110 个记录中。新工具总数取决于启动注册和租户配置。安装、构建、测试、类型检查、静态检查和开发服务启动均要求可信项目、本机受控执行、编辑授权、逐工具明确允许及逐次审批。测试脚本可能写文件和联网。

动态加载由 TOOL_SEARCH_ENABLED 控制。默认关闭，启用后仍按工具数或描述长度阈值触发。详见[渐进加载](progressive-tool-loading.md)。授权包只处理当前 Agent 的策略，不能替代工具绑定、启用执行器、修改工作目录或跨越团队范围。
