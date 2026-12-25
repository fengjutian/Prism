# 通用工具元数据

工具负责通用能力，技能负责专业知识，工作流负责执行流程，Agent 负责决策与协调。

## 新增工具

首批接入的是 site 和 workflow 两个命名空间。在 backend/app/services/tooling/quality_catalog.py 的 TOOLS 中声明工具名、描述、参数键和只读属性，按需补充 FIELDS 与参数约束，然后实现处理函数并测试。已有命名空间内的工具自动继承分类、授权工具包和搜索关键词。特殊搜索词可以在 KEYWORD_OVERRIDES 中按完整工具名覆盖。

例如 site.visual_diff 接收参考页面和候选页面，输出像素差异。如何根据差异判断设计问题写入技能，何时重试或汇总报告交给工作流，是否调整交付目标由 Agent 根据用户要求决定。

## 已接入的工具目录

|目录|工具数量|工具包数量|分组依据|
|---|---:|---:|---|
|quality_catalog|22|2|按 FAMILIES 显式指定|
|office/pro_catalog|112|10|命名空间加 Pro|
|office/advanced_catalog|67|12|命名空间加 Plus|
|developer_catalog|169|9|浏览器、桌面、本地开发、Git 和 SQLite 各按功能分包|
|api_examples|12|1|本地 API 测试|
|office/local_catalog.BASE_TOOLS|78|13|文件、表格、基础文档、图片、视频及归档格式|
|合计|460|47|仅统计已接入统一元数据的工具|

浏览器目录中的 browser.web_ 系列归入设计审查，其他成员归入页面检查。api_examples 与 developer_catalog.LOCAL 下的 API 工具分别属于本地测试和契约检查。zip.to_tar 与 gzip 工具保留在 TAR 工具包。历史搜索用语由 CUSTOM_TERMS 和 CUSTOM_SEARCH 保留，例如 unzip 可以找到 zip.extract。

单个工具可同时用于多个任务。网站开发、项目开发等跨模块组合包仍使用原有名单，避免迁移时改变组合授权范围。

同一命名空间可跨目录。以 PDF 为例，pdf.bookmarks 和 pdf.render 都归入 office 分类，前者属于 pdfPro，后者属于 pdfPlus。给其中一个工具包授权不会选中另一包的成员。新增工具时先确认目标工具包，再选择目录。搜索别名使用描述和按点、下划线拆分的工具名。

## 接入其他模块

1. 在 backend/app/services/tooling/metadata.py 的 CATEGORIES 中登记命名空间分类。quality_catalog 的分类直接取自 FAMILIES。
2. 在 CATALOGS 中添加三元组，依次传入工具定义表、分组配置和搜索关键词覆盖表。分组配置可用工具包后缀或显式的 ToolFamily 映射。完整工具名必须唯一。保留原有注册、执行、依赖检测和权限检查路径。
3. 迁移已有模块时，删除对应的旧分类前缀、搜索别名和前端静态名单。新工具包需要在 ToolAccessPanel 增加工具包入口和中英文说明。复核该模块是否允许整个命名空间共用一个工具包，尤其注意读写权限和高风险操作。
4. 运行 test_panel_access.py、test_tool_search.py 和 ToolsPanel.test.tsx，检查分类、成员、关键词、工具包总数和授权预览。变更不会自动向任何 Agent 授权。

## 生效范围

启动时生成分类前缀、搜索别名和工具包成员索引。工具中心接口 GET /api/v1/agents/{agent_id}/tools 返回 access_kit 和 access_kit_size。总数按目录定义计算，独立于当前分页。只有目录内完整名称匹配且执行类型为 builtin 的工具能进入对应授权包。插件与 MCP 保留原分类和权限。

发布时先更新后端，随后更新前端。旧后端没有返回分组信息的工具会从动态工具包中隐藏，仍可通过单项授权操作。原有授权记录保持不变。
