# 二进制读取守卫 + 图片工作区中间件

> 对标对象：Octop `infra/agents/middleware/binary_read_guard.py`、`infra/agents/middleware/workspace_image.py`
> 状态：**已实现**（字节入口守卫 + 产物图片回灌模型）

## 1. 问题

### 1.1 二进制被当文本读

文本解码链的最后兜底是 **latin-1**，而 latin-1 对**任意**字节都不会失败：

```python
# backend/app/services/knowledge_base/parsing.py
def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gbk", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
```

于是任何二进制（PNG / PDF / ELF……）都能被「解码」成一段乱码文本。两条真实的路径：

| 路径 | 后果 |
|---|---|
| `knowledge_base/parsing.py` 的 `_decode`（`.txt/.md/.csv/.log/.rst/.html` 走这里） | 名为 `a.txt` 的 PNG 被切块进知识库，检索出来全是乱码 |
| `chat_attachments.py` 的 `extract_text(filename, data)` | 名为 `a.txt` 的二进制附件，乱码被写进 `Message.content`，**直接进模型上下文** |

而且**没有任何告警**——解码「成功」了。

### 1.2 模型看不见工具产出的图片

工具（隔离执行器）在工作区里画了图、导出了图表，产物只是「一个文件路径 + 大小 + sha256」。模型拿到的只有 stdout/stderr 文本与产物元数据，**看不到图**。

## 2. 根因

### 2.1 守卫：判据选错了

判「这是不是二进制」不能用「解码失败」——latin-1 永不失败，那正是漏洞的根源。也不能单靠扩展名——`a.txt` 里装的可以是 PNG。

参考实现（Octop 的 `binary_read_guard.py`）拦在 `read_file` 工具读文件之前，靠的是**扩展名 + MIME 类型 + inbound 附件目录**三重启发式。

**本仓库没有 `read_file` 工具，也没有 LangChain 中间件层**（`tooling/tool_executor.py` 的 `BUILTIN_IMPLEMENTATIONS` 只有 `echo` / `current_time`）。所以等价物必须落在**字节进入系统的两个入口**上，而不是工具执行层——工具执行层只搬运元数据与 stdout 文本，**那里没有字节可拦**。

### 2.2 图片：缺的是「模型请求那一刻」的展开

Octop 的 `workspace_image.py` 在构造模型请求的那一刻展开 `workspace://` 图片引用并压尺寸，base64 与缩放副本**从不**落进 LangGraph 状态或 dashboard 历史。

本仓库的对应落点就是「产物图片 → 下一轮模型请求」。

## 3. 方案

### 3.1 判定顺序

`backend/app/services/binary_guard.py`：

1. **魔数（magic bytes）—— 主判据。** 文件头是确定的，比扩展名可靠。识别 PNG / JPEG / GIF / WEBP / BMP / TIFF / ICO / PDF / ZIP / GZIP / 7z / RAR / ELF / PE / OGG / FLAC / MP4 / WAV / AVI / HEIF-AVIF。
2. **NUL 字节启发式 —— 兜底。** 前 8 KiB 内出现 `b"\x00"` ⇒ 判二进制。这条能抓到魔数表以外的格式（私有格式、编译产物、部分序列化数据）。
3. **扩展名 —— 只用来把类别名说准**，**不参与**「是不是二进制」的判断。`.docx` 的 ZIP 说成 `office`（也认 ZIP 头里的 `word/` / `xl/` / `ppt/`）；没有图片魔数时，`.png` 命名的纯文本仍判「不是二进制」——否则 `is_image` 会被扩展名骗。

**刻意不用「解码失败」当判据。**

**已知取舍**（写进了模块 docstring）：`BM` / `MZ` 是两字节签名，以这两个字母开头的文本会被误判——这里选择「宁可多拦一次」；UTF-16 文本含 NUL，会被判二进制（这是「NUL ⇒ 二进制」的直接后果）。

### 3.2 两个入口的接入

守卫插在**解码之前**，其余逻辑一行没动：

- `knowledge_base/parsing.py` 的 `_decode(data, filename)`：先判二进制，是则 415；否则**原样保留** utf-8-sig → utf-8 → gbk → latin-1 的兜底链（**文本文件的行为一个字节都不能变**）；
- `chat_attachments.py` 的 `extract_text`：**图片分支在其之前 `continue`**，不受影响——图片走的是 `_image_type()` → data URL → 视觉模型那条路。

拦截时抛 `AppError(ErrorCode.VALIDATION_ERROR, ..., status_code=415)`，与既有 `parsing.py` 的 `unsupported_type_error()` 语义一致。消息里带**文件名与判定依据**，**绝不回显字节内容**。

### 3.3 图片工作区中间件

`backend/app/services/workspace_image.py`：

- `collect_workspace_images(db, artifact_ids)` —— 从工具结果的 `artifacts[].artifact_id` 取产物 id → `db.get(ToolArtifact)` + `stored_path()`（走 ORM 租户过滤 + 目录包含性校验，**不自己拼路径读文件**）→ `is_image()` 只认魔数 → 压进上限；
- `fit_image()` —— 超过字节上限先缩放（Pillow），缩放后仍超就**不放这张**；
- `to_image_url()` —— 生成 `data:{media_type};base64,...`。

接入点 `backend/app/services/agent_runtime.py` 的 `_attach_workspace_images()`：接在「工具执行完、下一轮建模前」（`_run_loop` 与 `_respond_stream` 各一处）。它把图片挂到 `state.messages` 末尾的一条 user 消息上，附带一句说明文字（产物路径），provider 在构造请求时把 `image_urls` 展开成多模态内容块。

**字节的生命周期**：只在构造模型请求的那一刻存在。

- 不进 `Message.content`；
- 不进 `ToolInvocation.result`；
- 不进检查点（`_pause_for_approval` 本来就剥 `image_urls`）；
- RunEvent 只记**张数与路径**，不记字节。

**视觉模型不可用时安静跳过**——`require_vision_model` 抛 `AppError` 就直接 return，不报错、不中断这次运行。

### 3.4 配置

| 项 | 默认 | 说明 |
|---|---|---|
| `workspace_image_enabled` | `True` | 总开关 |
| `workspace_image_max_bytes` | 4 MiB | 单张进模型前的字节上限 |
| `workspace_image_max_count` | 4 | 单次工具调用最多回灌几张 |
| `workspace_image_max_edge` | 1568 | 缩放后的最长边上限（像素） |

Pillow 缺失时降级为「只按字节上限判断、不缩放」，超限图片直接不放。

## 4. 边界与已知限制

**不做什么：**

- **不拦截执行器 stdout 的有损解码。** `rust-executor/src/docker.rs` 的 `String::from_utf8_lossy` 会把 stdout 里的二进制变成 U+FFFD 替换字符进工具结果。彻底解决要改执行器协议（新增二进制标记位），成本高，本批次不做。
- **不做「模型主动读文件」的守卫**——本仓库没有这种工具。
- **不回显字节内容**，任何情况下都不回显。
- **不让图片进前端 SSE。** 回灌的图片目前只在模型请求里；前端看到的是产物路径与「模型看到了几张图」这件事。

**已知限制：**

- 判据是启发式的，会有误判：`BM` / `MZ` 两字节签名、UTF-16 文本（含 NUL）。取舍写在模块 docstring 里。
- 图片回灌只覆盖**本租户已登记的产物**——`stored_path()` 走 ORM 过滤，别的租户的产物拿不到。

## 5. 实现位置

| 位置 | 内容 |
|---|---|
| `backend/app/services/binary_guard.py` | `detect_binary` / `is_image` / `assert_text_readable` / `describe_binary` / `image_media_type` |
| `backend/app/services/workspace_image.py` | `WorkspaceImage` / `collect_workspace_images` / `fit_image` / `to_image_url` |
| `backend/app/services/knowledge_base/parsing.py` | 解码前的守卫 |
| `backend/app/services/chat_attachments.py` | 附件文本分支的守卫 |
| `backend/app/services/agent_runtime.py` | `_attach_workspace_images()`：产物图片回灌 |
| `backend/requirements.txt` | `pillow`（缩放的硬依赖） |
| `backend/tests/test_binary_guard.py` | 44 条用例 |

## 6. 测试

`backend/tests/test_binary_guard.py` 覆盖：

1. **真二进制夹具**：字节手工构造的 PNG / PDF / ZIP / ELF / PE / GIF / 含 NUL 的随机字节 —— 全部判为二进制；
2. **伪装**：把 PNG 字节命名成 `a.txt` → 仍然判二进制（证明不是靠扩展名）；
3. **真文本不被误伤**：UTF-8 中文、GBK 文本、纯 ASCII、空文件、`{}` JSON → 判为非二进制；
4. **接入点行为**：给 `parsing.py` / `chat_attachments.py` 各喂一个二进制文件 → 415 且消息里**不含**文件字节内容；喂正常文本 → 解码结果与改造前**逐字节相同**（测试里放了一份改造前的解码链副本做对照）；
5. **图片守卫不误伤**：`chat_attachments` 的图片附件仍然走视觉分支，不被 415 拦下；
6. **图片中间件**：图片识别、数量上限、字节上限、`fit_image` 超限返回 `None`、运行时回灌、文本模型安静跳过。
