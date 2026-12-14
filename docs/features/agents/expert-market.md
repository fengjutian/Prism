# 专家市场发布

> 对标：Octop `infra/agents/experts`（11 文件 / 11k 行，含市场发布）。本项目只做
> **「签名包 + 安装记录」的最小集合**，不照搬内容运营体系。
> 状态：**已实现**（发布 / 列表 / 详情 / 安装 / 升级 / 卸载；包内无可执行代码）。
> 设计稿：[planned-backlog.md](../planning/planned-backlog.md) §5。

## 1. 包格式

单个 JSON 文件（≤ 2 MB）：

```json
{
  "name": "ops-pack",
  "version": "1.0.0",
  "description": "运维专家包",
  "author": "tester",
  "skills": [{"name": "sop", "description": "巡检规范", "instructions": "…"}],
  "agents": [{
    "name": "巡检助手",
    "system_prompt": "你是巡检助手",
    "skills": ["sop"],
    "welcome_message": "你好",
    "quick_prompts": [{"title": "看磁盘"}]
  }]
}
```

- **只有提示词、技能文本与元数据**，没有可执行文件——需要代码走插件/执行器。
- 包名 `2–80` 位小写字母/数字/`.-_`；版本号 `x.y.z`。
- 本轮**不支持知识库资源**（`knowledge` 字段会被 422 拒绝）。
- 可选签名：multipart 的 `signature` 字段，值为附件字节的
  `HMAC-SHA256(SECRETS_KEY)` 十六进制；未签名包仍可安装（记录 `signed=false`）。

## 2. 数据

| 表 | 作用 |
|---|---|
| `expert_packages` | 逻辑包（租户内唯一名称） |
| `expert_package_versions` | 版本 + manifest + sha256 + 存储 key + 签名状态 |
| `expert_installations` | 租户安装记录 + 它创建的资源快照（用于安全卸载） |

包原件存进 `StorageBackend`：`expert-packages/<package_id>/<version>.json`。

## 3. 接口

| 端点 | 权限 | 说明 |
|---|---|---|
| `POST /api/v1/expert-packages/publish` | `write:agents` + admin | multipart（`file` + 可选 `signature`） |
| `GET /api/v1/expert-packages` | `read` | 列表（最新版本、签名、已安装版本） |
| `GET /api/v1/expert-packages/{name}` | `read` | 详情 + 版本列表 |
| `POST /api/v1/expert-packages/{name}/install` | `write:agents` + admin | `{version?}`，落成普通 Agent/Skill |
| `POST /api/v1/expert-packages/{name}/upgrade` | `write:agents` + admin | `{version?}`，原地更新并保留资源 ID |
| `POST /api/v1/expert-packages/{name}/uninstall` | `write:agents` + admin | 只删没被改过的资源 |

审计：`expert.publish` / `expert.install` / `expert.upgrade` / `expert.uninstall`。

## 4. 安装语义

1. 同租户**已安装** → 409（使用升级端点）；
2. 包内技能与租户已有技能**同名** → 409（不覆盖用户内容）；
3. Agent 直接新建，`skill_names` 指向包内技能名；
4. 安装记录保存资源 ID 与专家包管理的字段。旧安装记录的缺失字段由原版本清单补齐后用于升级比较。

**升级**按名称对应资源，更新包管理的字段并保留已有资源 ID，也可添加资源。目标必须是比当前安装版本更新的发布。
如果包管理的字段已被修改、资源已删除、新技能与现有技能重名，或目标版本要求删除或改名，整次升级返回 409。

**卸载**逐字段比对快照：改过的资源跳过并列在 `skipped` 里，不静默覆盖。

## 5. 边界

- **市场按租户隔离**：发布进当前租户，别的租户看不到（跨租户分发留给远端 registry）。
- **不做付费 / CDN / 远端 registry**：先本地市场。
- **不做知识库资源**：本轮只支持 agents / skills。
- **签名用 HMAC 而不是 ed25519**：不引入新依赖；密钥是服务端 `SECRETS_KEY`。
  未签名包允许安装，但 `signed=false` 会显示在列表里。
- **不做 zip 解包**：单 JSON 从根上没有解包穿越/符号链接攻击面。

## 6. 前端

组织页「专家市场」页签：

- 平台/租户 admin 可上传 JSON 发布；
- 列表显示最新版本、签名标记、已安装版本；
- 安装 / 升级 / 卸载（卸载前确认，提示只删未修改资源）。

## 7. 测试

`backend/tests/agents/test_expert_market.py`：发布/幂等/版本冲突、安装建 Agent+Skill、
重复安装 409、同名技能 409、卸载删除、修改过的资源被跳过、签名校验（正确/错误）、
非法 manifest、developer 403、租户隔离、审计，以及升级保留资源 ID 和遇到修改时回滚。

前端 `ExpertMarketPanel.test.tsx`：列表渲染、权限显隐和升级调用。
