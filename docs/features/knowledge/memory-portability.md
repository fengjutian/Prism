# 单 Agent 记忆导入导出

在「记忆 → Agent 记忆迁移」中选择来源或目标 Agent，再下载或导入 JSON。导出仅包含所选 Agent 的专属记忆，保留正文和标签。租户共享记忆、来源会话及内部记录 ID 不包含在文件中。

采用版本化 JSON。导入把条目追加到所选 Agent，跳过正文和标签完全相同的条目，返回新增和跳过数量。不同租户可手动传递文件，API 的读写范围始终由当前身份和所选 Agent 决定。导入导出都要求 `write:agents`，文件大小上限沿用 `BACKUP_MAX_BYTES`。导入校验通过后在同一事务中写入记忆和审计。

接口为 `GET /api/v1/agents/{agent_id}/memories/export` 和 `POST /api/v1/agents/{agent_id}/memories/import`。交互参考 Octop 的记忆迁移功能，文件结构使用本项目自己的记忆数据模型。
