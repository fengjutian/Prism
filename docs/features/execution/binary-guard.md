# 二进制读取守卫 + 图片工作区中间件

> 对标对象：Octop `infra/agents/middleware/binary_read_guard.py`、`infra/agents/middleware/workspace_image.py`
> 状态：**已实现**（字节入口守卫 + 执行器 stdout 守卫 + 产物图片回灌模型）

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

`backend/app/services/storage/binary_guard.py`：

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

`backend/app/services/artifacts/workspace_image.py`：

- `collect_workspace_images(db, artifact_ids)` —— 从工具结果的 `artifacts[].artifact_id` 取产物 id → `db.get(ToolArtifact)` + `stored_path()`（走 ORM 租户过滤 + 目录包含性校验，**不自己拼路径读文件**）→ `is_image()` 只认魔数 → 压进上限；
- `fit_image()` —— 超过字节上限先缩放（Pillow），缩放后仍超就**不放这张**；
- `to_image_url()` —— 生成 `data:{media_type};base64,...`。

接入点 `backend/app/services/agents/runtime/agent_runtime.py` 的 `_attach_workspace_images()`：由适配器 `app/services/agents/runtime/agent_harness.py` 的 `after_tools` 钩子调用（一轮工具全部跑完、下一轮建模前，**只有一处**）。它把图片挂到 `state.messages` 末尾的一条 user 消息上，附带一句说明文字（产物路径），provider 在构造请求时把 `image_urls` 展开成多模态内容块。

**字节的生命周期**：只在构造模型请求的那一刻存在。

- 不进 `Message.content`；
- 不进 `ToolInvocation.result`；
- 不进检查点（`_pause_for_approval` 本来就剥 `image_urls`）；
- RunEvent 只记**张数与路径**，不记字节。

**视觉模型不可用时安静跳过**——`require_vision_model` 抛 `AppError` 就直接 return，不报错、不中断这次运行。

但「安静」只对用户成立，对**模型**不能安静：否则它会以为工作区里没有图，然后在交付说明里
声称"已逐页核对版面"。所以注入消息与降级路径都写明事实（`_attach_workspace_images`）：

| 情况 | 模型收到什么 | 事件 |
|---|---|---|
| 送图成功 | `工具在工作区产出了 N 张图片（已附在本条消息里，最多回灌 4 张）：路径…。看得到就据实核对版面；看不到就不要声称看过。` | `workspace.image.attached`（count / paths） |
| 模型不支持图像 | `（提示）工具产出了 N 张图片，但当前模型不支持图像输入，所以没有附上。交付时不要声称核对过版面，如实说明「未做目视核对」。` | `workspace.image.skipped`（reason=vision_unavailable / count） |
| 开关关闭 / 没有图片 | 不注入任何消息 | 无事件 |

这张表把 `visually_reviewed` 从"模型的一句话"变成"平台至少知道送没送、送了几张"——
交付说明与事件对不上时，就是需要追查的地方。

### 3.4 配置

| 项 | 默认 | 说明 |
|---|---|---|
| `workspace_image_enabled` | `True` | 总开关 |
| `workspace_image_max_bytes` | 4 MiB | 单张进模型前的字节上限 |
| `workspace_image_max_count` | 4 | 单次工具调用最多回灌几张 |
| `workspace_image_max_edge` | 1568 | 缩放后的最长边上限（像素） |

Pillow 缺失时降级为「只按字节上限判断、不缩放」，超限图片直接不放。

### 3.5 执行器 stdout 的有损解码

守卫的第三处入口：**隔离执行器的 stdout / stderr**。

```rust
// rust-executor/src/docker.rs（改造前）
(String::from_utf8_lossy(&buffer).into_owned(), truncated)
```

`from_utf8_lossy` 把任意二进制输出变成 U+FFFD 替换字符——工具在容器里 `cat` 了一张 PNG，这段乱码就原样进了 `ToolInvocation.result`，**进而进模型上下文**。这条路径绕过了前面的字节入口守卫（守卫拦的是「读文件」，这里是「进程输出」）。

**Rust 侧改成严格 UTF-8 校验**（`rust-executor/src/protocol.rs` 的 `decode_output()`）：

| `from_utf8` 的结果 | 判定 | 处理 |
|---|---|---|
| `Ok(s)` | 文本 | 原样保留，`binary = false` |
| `Err(e)` 且 `e.error_len().is_none()` | **只是末尾被截断的半个字符**（不是二进制） | 切到 `e.valid_up_to()`，`binary = false` |
| `Err(e)` 且 `e.error_len().is_some()` | 真二进制 | `binary = true`，**内容不带出去** |

**协议新增两个字段**：`stdout_binary` / `stderr_binary`（`ExecutionResult` 内，`*_truncated` 之后）：

- 语义：该流是不是二进制。为 `true` 时对应的 `stdout` / `stderr` **已被清空**；
- `#[serde(default)]` ⇒ 旧 payload 反序列化按 `false`；
- **故意不** `skip_serializing_if`：字段必须总在 JSON 里——Python 侧靠「字段在不在」区分新旧执行器（缺省就会退回旧的 U+FFFD 猜测判定）。

**流式日志也修了。** 原来逐 chunk 做 `from_utf8_lossy`，一个多字节字符被管道切成两半时会被打成 U+FFFD（**假乱码**）。现在用 `StreamDecoder`：**按 UTF-8 边界拼接**（保留未完成的尾部字节，等下一个 chunk 再接），并识别二进制内容——判为二进制后，后续字节一律丢弃，只留一句占位说明。

**Firecracker 的 guest 通道同样处理。** `guest.rs` 不再逐行有损解码，而是把**原始字节**回传宿主（新增 `GuestFrame::LogBytes` 变体，十六进制编码），由**宿主统一判定**——不各判各的，否则 guest 与宿主两边的判据迟早对不上。

**Python 侧做清洗**（`backend/app/services/execution/executor_client.py`）：

- `ExecutorRun` 增加 `stdout_binary` / `stderr_binary`；
- `_resolve_output()`：新执行器直接读标志位；**旧执行器回退判定 = 文本里含 U+FFFD** 就当二进制；
- 二进制时 `stdout` / `stderr` 换成一句**固定的中文说明**，**原始内容一律不带出**；
- 文本路径**逐字节不变**。

清洗放在 `executor_client.py` 而不是 `tool_executor.py`：`tool_executor.py` 消费的就是 `run.stdout` / `run.stderr`，在 `ExecutorRun` 这一层就已经干净了，下游不用改。

**改协议要重建 initramfs。** Firecracker 的 `LogBytes` 帧需要 guest agent 与宿主同版本；旧 initramfs 的 guest 仍会 lossy 解码，宿主无法从中恢复出「这是二进制」。重建命令：`scripts/build-firecracker-initramfs.sh`。

## 4. 边界与已知限制

**不做什么：**

- **不做「模型主动读文件」的守卫**——本仓库没有这种工具。
- **不回显字节内容**，任何情况下都不回显。
- **不让图片进前端 SSE。** 回灌的图片目前只在模型请求里；前端看到的是产物路径与「模型看到了几张图」这件事。

**已知限制：**

- 判据是启发式的，会有误判：`BM` / `MZ` 两字节签名、UTF-16 文本（含 NUL）。取舍写在模块 docstring 里。
- 图片回灌只覆盖**本租户已登记的产物**——`stored_path()` 走 ORM 过滤，别的租户的产物拿不到。
- 执行器侧是**严格 UTF-8 校验**，不是魔数 + NUL 启发式——它拿不到「文件名」，也没有魔数表可查。所以一个「恰好是合法 UTF-8 的二进制」（比如纯 ASCII 的 base64 文本）会被当文本放过去。这是刻意的取舍：**执行器输出必须能当文本给人看**，所以判据是「能不能严格解码成 UTF-8」。
- 旧版执行器（没有二进制标记位）靠「含 U+FFFD」回退判定：合法文本里若本来就有 U+FFFD 字符，会被误判成二进制。
- 改协议后**必须重建 Firecracker initramfs**，否则 guest 与宿主版本不一致。

## 5. 实现位置

| 位置 | 内容 |
|---|---|
| `backend/app/services/storage/binary_guard.py` | `detect_binary` / `is_image` / `assert_text_readable` / `describe_binary` / `image_media_type` |
| `backend/app/services/artifacts/workspace_image.py` | `WorkspaceImage` / `collect_workspace_images` / `fit_image` / `to_image_url` |
| `backend/app/services/knowledge_base/parsing.py` | 解码前的守卫 |
| `backend/app/services/conversations/chat_attachments.py` | 附件文本分支的守卫 |
| `backend/app/services/agents/runtime/agent_runtime.py` | `_attach_workspace_images()`：产物图片回灌 |
| `backend/app/services/execution/executor_client.py` | 执行器输出的二进制清洗（`stdout_binary` / `stderr_binary`） |
| `rust-executor/src/protocol.rs` | `decode_output()`、`BINARY_OUTPUT_NOTICE`、`ExecutionResult` 的二进制标记位 |
| `rust-executor/src/docker.rs` | `read_capped()` 严格解码、`StreamDecoder`（UTF-8 边界拼接） |
| `rust-executor/src/guest.rs` / `firecracker.rs` | guest 原始字节回传（`GuestFrame::LogBytes`） |
| `backend/requirements.txt` | `pillow`（缩放的硬依赖） |
| `backend/tests/execution/test_binary_guard.py` | 44 条用例 |
| `backend/tests/execution/test_executor_binary_guard.py` | 7 条用例（执行器输出侧） |

## 6. 测试

`backend/tests/execution/test_binary_guard.py` 覆盖：

1. **真二进制夹具**：字节手工构造的 PNG / PDF / ZIP / ELF / PE / GIF / 含 NUL 的随机字节 —— 全部判为二进制；
2. **伪装**：把 PNG 字节命名成 `a.txt` → 仍然判二进制（证明不是靠扩展名）；
3. **真文本不被误伤**：UTF-8 中文、GBK 文本、纯 ASCII、空文件、`{}` JSON → 判为非二进制；
4. **接入点行为**：给 `parsing.py` / `chat_attachments.py` 各喂一个二进制文件 → 415 且消息里**不含**文件字节内容；喂正常文本 → 解码结果与改造前**逐字节相同**（测试里放了一份改造前的解码链副本做对照）；
5. **图片守卫不误伤**：`chat_attachments` 的图片附件仍然走视觉分支，不被 415 拦下；
6. **图片中间件**：图片识别、数量上限、字节上限、`fit_image` 超限返回 `None`、运行时回灌、文本模型安静跳过。

`backend/tests/execution/test_executor_binary_guard.py`（**7 条**）覆盖执行器输出侧：新执行器返回 `stdout_binary: true` ⇒ 原始二进制字节**不带出来**、`stdout_binary is True`；旧执行器返回含 U+FFFD 的 stdout ⇒ 同样判定并清洗；旧执行器返回正常文本 ⇒ stdout **逐字节不变**；末尾被截断的半个 UTF-8 字符 ⇒ 按 `valid_up_to` 截断，**不被误判为二进制**。

Rust 侧单测 **12 条**（`docker.rs` 6 + `protocol.rs` 6），`cargo test` 共 **73 条全绿**。

