# 视频可播放性 · 验收证据

- 验收结论：待验证
- 口径：视频链路（`media.generate_video`、`video.slideshow`、封面帧优先）已实现；但「浏览器能播」不能假设。

## video-range-playback · 验证 FileResponse 对 Range 请求的响应

- 状态：待验证
- 原因：**视频可播放性未验证**——`FileResponse` 是否响应 `Range` 取决于 Starlette 版本，不假设「浏览器能播」。
- 前置：一个已生成的视频产物（`media.generate_video` 或 `video.slideshow`）、前端媒体块（`delivery.py` 返回 `type: "image"` 的同类路径）。
- 复现步骤：对视频产物发起带 `Range: bytes=0-` 的请求 → 确认返回 206 与 `Content-Range` → 在对话内用播放器拖动进度条 → 确认能拖动而不重新下载。
- 影响面：目前交付链路只保证「封面帧 + 下载链接」；进度条拖动（依赖 Range）这一条没有证据。
