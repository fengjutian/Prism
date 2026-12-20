# 语音 STT / TTS

> 对标：Octop `infra/voice`、`api/routers/voice`
> 状态：**基础能力已实现**；实时流式、Provider 管理与前端录音入口仍未做。

## 接口

| 方法 | 路径 | 权限 | 说明 |
|---|---|---|---|
| GET | `/api/v1/voice/status` | 读 | 返回 STT/TTS 是否配置、当前模型与默认音色 |
| POST | `/api/v1/voice/transcribe` | 写 Agent | `multipart/form-data`，字段 `file`、可选 `language`；走 OpenAI 兼容 `/audio/transcriptions` |
| POST | `/api/v1/voice/synthesize` | 写 Agent | JSON `{text, voice?, format?}`；走 OpenAI 兼容 `/audio/speech`，返回音频字节 |

配置：

```dotenv
VOICE_BASE_URL=
VOICE_API_KEY=
VOICE_STT_MODEL=whisper-1
VOICE_TTS_MODEL=tts-1
VOICE_TTS_VOICE=alloy
```

未配置时接口返回 503；STT 音频默认上限 25 MiB。合成支持 `mp3` / `wav` / `opus` /
`aac` / `flac`。

Agent 工具：配置 STT 后注册 `voice.transcribe`，输入一个音频产物的 `artifact_id`，
返回转写文本。TTS 仍可使用 `media.generate_audio`。

前端聊天输入框在 `/voice/status` 报告 STT 已配置且浏览器支持 `MediaRecorder` 时显示
「语音」按钮：录音结束后上传到 `/voice/transcribe`，转写文本追加到当前草稿。

实现：`backend/app/services/voice.py`、`backend/app/api/v1/integrations/voice.py`。
