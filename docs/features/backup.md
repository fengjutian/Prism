# 备份与恢复

> 状态：**已实现**
> 对标：Octop `infra/backup`（导出/恢复 Octop 数据）

## 1. 要解决什么

迁移机器、切换环境、误删后回滚——都需要把"这个租户现在有什么"完整带走。
没有它，重建一个环境只能靠手工点几十次界面。

## 2. 导出了什么

| 导出 | 说明 |
|---|---|
| `agents` / `skills` / `tools` / `policy_rules` | 配置类 |
| `conversations` / `messages` | 对话数据 |
| `memories` | 长期记忆 |
| `knowledge_bases` / `knowledge_documents` | 知识库（**只带文档原文**） |
| `cron_jobs` | 定时任务定义 |

**刻意不导出**：

- **API Key**——只存哈希，导出没有意义，而且本身就是秘密；
- **运行记录 / 事件 / 工具调用 / 审计**——体积大，属于历史观测数据而不是配置。
  审计更是**有意不可迁移**的：它是一条哈希链，搬走或拼接会破坏链的自洽性，
  让"防篡改"这个性质失效。

## 3. 导入语义（merge，不覆盖）

- 所有实体**分配新 id**，用映射表修复关联（会话→Agent、消息→会话、策略→Agent…）；
- **名称唯一的实体**（技能、工具）遇到同名就跳过并计入 `skipped`，不覆盖现有数据——
  "导入一份备份"不应该悄悄改掉线上正在用的技能；
- 找不到父实体的孤儿（消息没有会话、策略没有 Agent、任务没有 Agent）一律跳过并计数，
  不让整次导入因为一条脏数据失败；
- **定时任务的排期按导入时间重算**（`next_run_at = next_run(schedule, now)`），
  否则恢复出来的任务会立刻全部到期，刷出一堆历史运行；
- 知识库**只恢复文档原文，导入时重新切块与向量化**——向量维度取决于当时的 embedding
  实现，直接搬向量在换模型后必然失效。

## 4. 接口

```bash
# 导出（返回 JSON 附件）
curl -H "Authorization: Bearer $API_KEY" \
  localhost:8000/api/v1/backup/export -o backup.json

# 导入（merge）
curl -X POST -H "Authorization: Bearer $API_KEY" \
  -H "Content-Type: application/json" \
  --data-binary @backup.json localhost:8000/api/v1/backup/import
# => {"created": {"agents": 3, ...}, "skipped": {"tools": 1}}
```

两个端点都要求 `write:agents`（导出等于把整个租户的数据拿走，不适合只读角色）。
导入大小上限 `BACKUP_MAX_BYTES`（默认 20 MB，超限 413）。

## 5. 前端

「组织」视图底部的「备份与恢复」区块：

- **导出本租户备份**——按钮，走 blob 下载（`Content-Disposition` 里的文件名由服务端给，
  前端给兜底名 `backup.json`）；
- **导入备份文件**——文件选择器，读到文本后 `JSON.parse` 再提交；
  解析失败给出「备份文件不是合法 JSON」而不是把原始异常抛给用户；
- 导入完成后显示结果摘要（新建了多少个 Agent、跳过了多少个技能…），
  并刷新租户与成员列表，让新导入的实体立刻可见；
- 选完文件后立刻清空 `input.value`，重复选同一个文件也能再次触发。

权限不足的角色看到的是说明文字而不是按钮（服务端仍会再校验一次）。

## 6. 安全边界

- 导出/导入都受**租户隔离**约束：只能导出自己的租户，导入也只落在自己的租户；
- 审计记录 `backup.export` / `backup.import`（含计数，不含内容）；
- 导入的内容会被当数据插入，但**不会执行**——工具定义里的 `config` 只是 JSON，
  要真正能执行仍需 `executor`/`mcp` 的既有前提（环境变量声明的服务器、Docker 可用）。

## 7. 实现位置

| 关注点 | 位置 |
|---|---|
| 导出/导入逻辑 | `backend/app/services/backup.py` |
| 接口 | `backend/app/api/backup_routes.py` |
| 前端 | `frontend/src/panels.tsx` `OrganizationPanel`、`frontend/src/api.ts` `downloadBackup` |
| 上限配置 | `BACKUP_MAX_BYTES` |

## 8. 测试

- 导出包含全部 section、计数正确、**不含任何密钥或明文**、有附件头、记审计；
- 往返恢复：导出 → 清掉技能 → 导入 → Agent 数翻倍、新 Agent 有自己的会话与消息、
  策略规则跟着新 Agent 走；
- 重复导入：同名技能/工具被跳过而不是报 409；
- 定时任务排期被重算到未来；
- 格式不是本平台的 / 版本不支持 / 不是合法 JSON / 空 body / 超过大小上限 → 各自明确报错；
- 权限：viewer 导出与导入都 403；
- 跨租户：导入落在自己的租户，默认租户数据量不变；
- 孤儿数据被跳过并计数。

**真实服务验证**：起了两个实例（不同 SQLite 文件），A 库造数据 → 导出 4.8 KB →
导入空 B 库 → B 库 Agent 2 个、会话 1 个、消息 2 条、技能 1 个、记忆 2 条、
知识库 2 个且检索可命中；工具因与 B 库内置的 `artifact.read` 同名被正确跳过。
