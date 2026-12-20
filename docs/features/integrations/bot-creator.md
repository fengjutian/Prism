# 机器人创建器

> 对标：Octop `gateway/bot_creators`
> 状态：**扫码创建链路已实现**（前端向导 + `lark-oapi.register_app` 真实扫码 + 二维码图片）；
> 未安装 `lark-oapi` 时回退手动填写凭据。

## 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/v1/agents/{agent_id}/bot-creators` | 列出可用平台、是否需要手动创建、设置步骤 |
| POST | `/api/v1/agents/{agent_id}/bot-creators/sessions` | 开始创建会话；`platform=feishu`（`lark` 也接受） |
| GET | `/api/v1/agents/{agent_id}/bot-creators/sessions/{session_id}` | 轮询状态、二维码 URL、事件与创建结果 |
| GET | `/api/v1/agents/{agent_id}/bot-creators/sessions/{session_id}/qr` | 生成扫码二维码 PNG |
| POST | `/api/v1/agents/{agent_id}/bot-creators/sessions/{session_id}/complete` | 用会话凭据或手动 `app_id` / `app_secret` 创建 `feishu` 渠道 |

会话 15 分钟过期，保存在当前进程内（与 Octop 的扫码注册会话一致，多副本部署需要
粘性路由）。`lark-oapi` 是真实扫码创建依赖（见 `backend/requirements-channels.txt`）；
没有它时接口仍可完成手动创建。创建成功的渠道凭据由现有渠道加密逻辑落库，响应不返回
`app_secret`。

前端渠道页的「机器人创建器」提供创建会话、轮询状态、渲染二维码图片、打开授权链接、
填写凭据和完成建渠道的向导。后端使用 `lark_oapi.register_app(on_qr_code=..., cancel_event=...)`
读取授权链接并等待扫码，扫码成功后自动回填 App ID / App Secret。

实现：`backend/app/services/channels/bot_creators.py`。
