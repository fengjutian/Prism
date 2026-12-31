# 语音 STT / TTS

> 对标：Octop `infra/voice`、`api/routers/voice`
> 状态：**基础能力 + 实时流式 + 音色管理已实现**（`VOICE_STREAM_ENABLED` 默认关）。

## 接口

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/api/v1/voice/status` | 读 | 返回 STT/TTS 是否配置、当前模型与默认音色 |
| POST | `/api/v1/voice/transcribe` | 写 Agent | `multipart/form-data`，字段 `file`、可选 `language`；走 OpenAI 兼容 `/audio/transcriptions` |
| POST | `/api/v1/voice/synthesize` | 写 Agent | JSON `{text, voice?, voice_id?, format?}`；走 OpenAI 兼容 `/audio/speech`，返回音频字节 |
| GET | `/api/v1/voice/voices` | 读 | 列出当前租户音色 |
| POST | `/api/v1/voice/voices` | 写 Agent | 创建音色：`name` / `provider_voice` / `language` / `is_default` |
| PATCH | `/api/v1/voice/voices/{id}` | 写 Agent | 修改音色 |
| DELETE | `/api/v1/voice/voices/{id}` | 写 Agent | 删除音色 |
| WS | `/api/v1/voice/stream?token=&language=` | 写 Agent | 实时音频块转写：发送二进制音频块，接收 `partial` / `final` |

配置：

```dotenv
VOICE_BASE_URL=
VOICE_API_KEY=
VOICE_STT_BASE_URL=
VOICE_STT_API_KEY=
VOICE_TTS_BASE_URL=
VOICE_TTS_API_KEY=
VOICE_STT_MODEL=whisper-1
VOICE_TTS_MODEL=tts-1
VOICE_TTS_VOICE=alloy
VOICE_STREAM_ENABLED=false
VOICE_STREAM_PARTIAL_INTERVAL_SECONDS=1.5
```

转写和合成可分别接入不同的 OpenAI 兼容服务。每项服务的独立地址和密钥都留空时，沿用
`VOICE_BASE_URL` 和 `VOICE_API_KEY`。只填其中一项会停用该服务，防止把共享密钥发送给其他供应商。
例如，仅为转写设置 `VOICE_STT_BASE_URL` 和 `VOICE_STT_API_KEY`，合成仍使用共享配置。
修改后重启后端，通过 `GET /api/v1/voice/status` 检查配置状态。

## 主备切换

在后端分别设置 `VOICE_STT_BACKUP_BASE_URL`、`VOICE_STT_BACKUP_API_KEY`、`VOICE_STT_BACKUP_MODEL`。合成使用相同的三个字段，将 STT 换成 TTS。备用服务必须支持相同的音频格式和音色标识。重启后，在设置的语音页选择主服务、备用服务或自动切换。

默认仅使用主服务。在线修改需要启用 `RUNTIME_SETTINGS_ENABLED` 和策略写权限。环境变量 `VOICE_STT_ROUTE` 和 `VOICE_TTS_ROUTE` 可分别锁定为 `primary`、`backup` 或 `auto`。自动模式会在网络错误、408、429、5xx 时向备用服务重发一次，请确认两个服务都获准接收数据。每次新请求仍然先尝试主服务。

实时流用 WebSocket 接收 `MediaRecorder` 的二进制块，按间隔用当前 STT 对累计音频做滚动转写：
`partial` 帧给实时预览，客户端发送 `{"type":"stop"}` 后返回 `final`。当前实现不是 provider
原生流式协议，而是“滚动整段转写”；需要 `VOICE_STREAM_ENABLED=true` 且 STT 已配置。

音色管理：`voice_profiles` 表按租户存 `name / provider_voice / language / is_default`；
`synthesize` 传 `voice_id` 时用该音色的 provider voice，未传时使用默认音色，最后回退
`VOICE_TTS_VOICE`。

Agent 工具：配置 STT 后注册 `voice.transcribe`，输入一个音频产物的 `artifact_id`，
返回转写文本。TTS 仍可使用 `media.generate_audio`。

前端聊天输入框在 `/voice/status` 报告 STT 已配置且浏览器支持 `MediaRecorder` 时显示
「语音」按钮：开启实时流时走 WebSocket 边录边显示 `partial`，结束后追加 `final`；
未开启或连接失败时回退到录音结束后上传 `/voice/transcribe`。

实现：`backend/app/services/voice.py`、`backend/app/api/v1/integrations/voice.py`。
