# 机器人创建器

> 对标：Octop `gateway/bot_creators`
> 状态：**后端创建会话与完成建渠道已实现**；安装 `lark-oapi` 时可走扫码创建，
> 未安装时回退手动填写凭据。前端创建向导仍未做。

## 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/agents/{agent_id}/bot-creators` | 列出可用平台、是否需要手动创建、设置步骤 |
| POST | `/api/v1/agents/{agent_id}/bot-creators/sessions` | 开始创建会话；`platform=feishu`（`lark` 也接受） |
| GET | `/api/v1/agents/{agent_id}/bot-creators/sessions/{session_id}` | 轮询状态、二维码 URL、事件与创建结果 |
| POST | `/api/v1/agents/{agent_id}/bot-creators/sessions/{session_id}/complete` | 用会话凭据或手动 `app_id` / `app_secret` 创建 `feishu` 渠道 |

会话 15 分钟过期，保存在当前进程内（与 Octop 的扫码注册会话一致，多副本部署需要
粘性路由）。`lark-oapi` 是可选依赖；没有它时接口仍可完成手动创建。创建成功的渠道
凭据由现有渠道加密逻辑落库，响应不返回 `app_secret`。

前端渠道页的「机器人创建器」提供创建会话、轮询状态、打开授权链接、填写凭据和
完成建渠道的向导。当前直接在页面显示授权 URL，没有绘制二维码图片。

实现：`backend/app/services/channels/bot_creators.py`。
