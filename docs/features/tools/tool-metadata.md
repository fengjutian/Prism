# 通用工具元数据

工具负责通用能力，技能负责专业知识，工作流负责执行流程，Agent 负责决策与协调。

## 独立包与宿主

[prism-tools](../../../packages/prism-tools/README.md) 提供 Python 注册表、工具目录、词法搜索和命令行。可从仓库根目录运行 `python -m pip install ./packages/prism-tools`，然后运行 `prism-tools --describe file.compare`。开发环境在 backend 目录安装 requirements/core.txt 即可使用本地可编辑包。

prism-tools 0.3.0 的 696 项工具定义中，504 项提供独立执行入口。通过 portable 字段判断是否需要宿主，依赖和授权条件见包内 README。SDK 由调用方提供授权读取函数，CLI 显式绑定输入，MCP 默认只开放发现与查询。数据库注册、审批、审计及实时会话仍由后端管理。基础包只依赖标准库，不能反向导入 app。新增 44 项独立工具通过 extensions.py 声明，按命名空间生成 Insights 分组，并已接入后端工具注册、授权包与执行分发；安装后仍需逐工具或整包授权。另有 63 项宿主平台工具通过 host_catalog.py 声明，只提供发现元数据，不提供独立执行入口，也不进入一键授权包。

## 新增工具

首批接入的是 site 和 workflow 两个命名空间。在 packages/prism-tools/src/prism_tools/quality_catalog.py 的 TOOLS 中声明工具名、描述、参数键和只读属性，在后端相应适配模块补充 FIELDS 与参数约束，然后实现处理函数并测试。已有命名空间内的工具自动继承分类、授权工具包和搜索关键词。特殊搜索词可以在 KEYWORD_OVERRIDES 中按完整工具名覆盖。

需要后端执行器的宿主平台工具在 packages/prism-tools/src/prism_tools/host_catalog.py 中声明名称、描述、参数键、只读属性和分类。它们不提供独立执行入口，默认不进入一键授权包，需要在工具中心单项授权。

例如 site.visual_diff 接收参考页面和候选页面，输出像素差异。如何根据差异判断设计问题写入技能，何时重试或汇总报告交给工作流，是否调整交付目标由 Agent 根据用户要求决定。

## 已接入的工具目录

|目录|工具数量|工具包数量|分组依据|
|---|---:|---:|---|
|quality_catalog|22|2|按 FAMILIES 显式指定|
|pro_catalog|112|10|命名空间加 Pro|
|advanced_catalog|67|12|命名空间加 Plus|
|developer_catalog|169|9|浏览器、桌面、本地开发、Git 和 SQLite 各按功能分包|
|api_examples|12|1|本地 API 测试|
|local_catalog.BASE_TOOLS|78|13|文件、表格、基础文档、图片、视频及归档格式|
|project_kits|129|10|开发语言、基础 Git、SQLite 和跨模块组合包|
|extensions|44|10|按命名空间生成 Insights 分组|
|host_catalog|63|0|宿主平台工具，按名称显式分类，不进入授权包|
|合计|696|67|工具按完整名称去重，共 671 条工具包成员关系|

浏览器目录中的 browser.web_ 系列归入设计审查，其他成员归入页面检查。api_examples 与 developer_catalog.LOCAL 下的 API 工具分别属于本地测试和契约检查。zip.to_tar 与 gzip 工具保留在 TAR 工具包。历史搜索用语由 CUSTOM_TERMS 和 CUSTOM_SEARCH 保留，例如 unzip 可以找到 zip.extract。

## 组合工具包

在 packages/prism-tools/src/prism_tools/project_kits.py 中，每个工具只声明一次，外层元组指定全部授权包，内层字典记录工具名与搜索短语。空元组沿用常规名称匹配。加入组合包不会自动授予调用权限。

|工具包|成员数|
|---|---:|
|Python|16|
|Rust|16|
|Java（Maven、Gradle）|13|
|Go|12|
|Git 只读|12|
|SQLite 只读|9|
|网站开发|39|
|项目文件编辑|15|
|本机开发|21|
|项目验证|14|

26 个工具由多个包共享。例如 shell.environment 同时属于四种语言、本机开发和项目验证。各包分别计算成员数，选中一个包不会连带选中其他包的其余工具。shell.exec 和 git.commit 不在这些授权包内。

同一命名空间可跨目录。以 PDF 为例，pdf.bookmarks 和 pdf.render 都归入 office 分类，前者属于 pdfPro，后者属于 pdfPlus。给其中一个工具包授权不会选中另一包的成员。新增工具时先确认目标工具包，再选择目录。搜索别名使用描述和按点、下划线拆分的工具名。

## 接入其他模块

1. 在 packages/prism-tools/src/prism_tools/metadata.py 的 CATEGORIES 中登记命名空间分类。quality_catalog 的分类直接取自 FAMILIES。
2. 在 CATALOGS 中添加三元组，依次传入工具定义表、分组配置和搜索关键词覆盖表。分组配置可用工具包后缀或显式的 ToolFamily 映射。完整工具名必须唯一。保留原有注册、执行、依赖检测和权限检查路径。
3. 迁移已有模块时，删除对应的旧分类前缀、搜索别名和前端静态名单。新工具包需要在 ToolAccessPanel 增加工具包入口和中英文说明。复核该模块是否允许整个命名空间共用一个工具包，尤其注意读写权限和高风险操作。
4. 运行 test_panel_access.py、test_tool_search.py 和 ToolsPanel.test.tsx，检查分类、成员、关键词、工具包总数和授权预览。变更不会自动向任何 Agent 授权。

## 生效范围

启动时生成分类前缀、搜索别名和工具包成员索引。工具中心接口 GET /api/v1/agents/{agent_id}/tools 用 access_kits 返回当前工具所属各包和对应总数。例如 local_directory.edit 返回 {"files":15,"website":39}。原 access_kit 和 access_kit_size 保留给单包客户端，只显示首个归属。总数按目录定义计算，独立于当前分页。只有目录内完整名称匹配且执行类型为 builtin 的工具能进入对应授权包。插件与 MCP 保留原分类和权限。

发布时先更新后端，随后更新前端。旧后端没有返回分组信息的工具会从动态工具包中隐藏，仍可通过单项授权操作。原有授权记录保持不变。
