# Agent 自定义头像

> 状态：已实现。对标清单「专家头像」那一项。
> 代码：`services/agents/catalog/avatars.py`、`api/v1/agents/avatar.py`、`api/v1/agents/avatar_upload.py`。

## 1. 问题

Agent 列表与聊天侧栏现在用 DiceBear 按 `agent.id` 生成确定性头像：离线、
无第三方请求、同一个 Agent 永远同一张脸。但它只是「占位」——用户没法把
自己团队的 Logo、专家人设图换上去。

## 2. 方案

### 2.1 存储

- 文件进 `StorageBackend`：`avatars/<tenant>/<agent_id>/<sha256>.<ext>`，
  本地后端与 WebDAV 后端都可用。
- 数据库只在 `agents` 上记四个字段：`avatar_key`、`avatar_content_type`、
  `avatar_sha256`、`avatar_updated_at`。**不存二进制**。
- key 里带 SHA-256：换头像必然换 key，旧文件在新文件写成功后删除。

### 2.2 校验

| 检查 | 规则 |
|---|---|
| 大小 | `AVATAR_MAX_BYTES`，默认 256 KB；先读 `max+1` 字节再判断，不把超大文件整个读进内存 |
| 类型 | 只认 **PNG / JPEG / WebP**，按文件头魔数判断；不信任 filename 与客户端 content-type |
| 解码 | Pillow 实际解码 + `verify()`，失败返回 415 |
| 尺寸 | 边长上限 `AVATAR_MAX_DIMENSION`（默认 4096），挡住「小体积、超大分辨率」的解压炸弹 |

**不收 SVG**：SVG 是可执行文档（`<script>`、外链、`foreignObject`）。头像
没有理由承担这种注入面；需要矢量就自己导出 PNG。

### 2.3 接口

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| PUT | `/api/v1/agents/{id}/avatar` | `write:agents` | multipart，字段名 `file`；返回更新后的 Agent |
| GET | `/api/v1/agents/{id}/avatar` | `read` | 返回二进制，带 `ETag`（内容 SHA）与 `Cache-Control: private` |
| DELETE | `/api/v1/agents/{id}/avatar` | `write:agents` | 204，同时删存储文件 |

- `GET` 支持 `If-None-Match` → 304，浏览器可长缓存。
- 三个端点都过 ABAC 的资源授权（读/写），跨租户一律 404。
- 上传/删除写审计：`agent.avatar.update` / `agent.avatar.delete`，只记
  content_type、字节数与 SHA，不记内容。
- multipart 依赖 `python-multipart`；缺失时上传端点降级为 501，
  读取/删除不受影响（与知识库上传同一套降级策略）。

### 2.4 前端

- `AgentAvatar`：有 `avatar_sha256` 时用鉴权请求拉 blob（浏览器 `<img>` 不带
  Authorization），没有就回退 `DiceAvatar`。
- 列表、侧栏、编辑抽屉统一用 `AgentAvatar`。
- Agent 编辑抽屉里可上传/移除；上传成功立即刷新预览与列表。

## 3. 边界（明确不做）

- **不做图床 / 外链 URL**：外链头像会引入 SSRF、隐私与失效问题；只收上传。
- **不做裁剪 / 缩放 / 格式转换**：存原图（经校验），显示层用 CSS 裁成方形。
- **不做头像审核**：内容审核属于独立的 Prompt/内容防火墙范围。
- **不进 AgentVersion 快照**：头像和欢迎语一样是呈现层，回滚配置不该回滚头像。
- **不做批量导入**：专家包带头像留到「专家市场发布」那一项一起设计。

## 4. 验证

`backend/tests/agents/test_agent_avatar.py`：

- 上传 → 读取字节一致、ETag/304 生效；
- 换头像只留一个新文件；
- 删除后 404、`avatar_sha256` 清空；
- SVG / 非图片 415、超限 413、超大尺寸 422；
- viewer 不能上传但能读、跨租户 404、审计有 `agent.avatar.update`。
