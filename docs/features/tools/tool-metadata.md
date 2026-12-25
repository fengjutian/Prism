# 通用工具元数据

工具负责通用能力，技能负责专业知识，工作流负责执行流程，Agent 负责决策与协调。

## 新增工具

首批接入的是 site 和 workflow 两个命名空间。在 backend/app/services/tooling/quality_catalog.py 的 TOOLS 中声明工具名、描述、参数键和只读属性，按需补充 FIELDS 与参数约束，然后实现处理函数并测试。已有命名空间内的工具自动继承分类、授权工具包和搜索关键词。特殊搜索词可以在 KEYWORD_OVERRIDES 中按完整工具名覆盖。

例如 site.visual_diff 接收参考页面和候选页面，输出像素差异。如何根据差异判断设计问题写入技能，何时重试或汇总报告交给工作流，是否调整交付目标由 Agent 根据用户要求决定。

## 接入其他模块

1. 在模块目录定义 FAMILIES。每个命名空间对应 ToolFamily(category, kit, keywords)，例如 site 映射到 browser 分类和 websiteReview 工具包。沿用现有分类和工具包时无需新增前端文案。
2. 提供 TOOLS 和 KEYWORD_OVERRIDES 两个字典，将模块加入 backend/app/services/tooling/metadata.py 的 CATALOGS。每个命名空间只由一个目录声明。保留原有注册、执行、依赖检测和权限检查路径。
3. 迁移已有模块时，删除对应的旧分类前缀、搜索别名和前端静态名单。新工具包需要在 ToolAccessPanel 增加工具包入口和中英文说明。复核该模块是否允许整个命名空间共用一个工具包，尤其注意读写权限和高风险操作。
4. 运行 test_panel_access.py、test_tool_search.py 和 ToolsPanel.test.tsx，检查分类、成员、关键词、工具包总数和授权预览。变更不会自动向任何 Agent 授权。

## 生效范围

启动时生成分类前缀、搜索别名和工具包成员索引。工具中心接口 GET /api/v1/agents/{agent_id}/tools 返回 access_kit 和 access_kit_size。总数按目录定义计算，独立于当前分页。只有目录内完整名称匹配且执行类型为 builtin 的工具能进入对应授权包。插件与 MCP 保留原分类和权限。

发布时先更新后端，随后更新前端。旧后端缺少工具包字段，新版前端将隐藏这两个工具包，仍可通过单项授权操作。原有授权记录保持不变。
