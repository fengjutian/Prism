# prism-tools 0.2.0

Python 3.11+，可独立于 Prism 后端安装。589 项工具定义中，460 项有独立执行入口。portable 表示无需后端，运行时仍可能需要依赖、授权文件或外部程序。其余 129 项需要宿主，例如桌面操作、项目启动、实时浏览器会话。

## 安装和命令行

从仓库根目录按需安装。第一行只安装标准库版本，第二行包含常用扩展。

```powershell
python -m pip install ./packages/prism-tools
python -m pip install "./packages/prism-tools[office,developer,browser,workflow,mcp]"
python -m playwright install chromium
prism-tools --describe file.checksum
'{"path":"doc"}' | prism-tools --run file.checksum --args - --input doc=./README.md
```

可重复传入 --input 名称=路径。参数只引用逻辑名称。二进制结果以 type 和 base64 字段返回，不自动写入磁盘。

## Python

```python
from prism_tools import ToolRegistry

files = {"doc": b"hello"}
tools = ToolRegistry(allowed={"file.checksum"})
print(tools.execute("file.checksum", {"path": "doc"}, read_bytes=files.__getitem__))
```

调用方负责授权读取，建议只提供明确列出的文件。结果可能是结构化数据、(扩展名, 字节) 或命名文件列表。独立包不提供操作系统沙箱。处理不可信输入时应另行隔离进程。

## 能力和依赖

- 文件、CSV、JSON 和普通 ZIP 可使用基础包。7z、RAR 读取和 AES ZIP 需完整 7z 或 7zz。加密操作使用 password_ref，由 ToolRegistry(resolve_secret=...) 注入凭据解析函数。
- office 提供 PDF、Word、Excel、PPT、图片处理。ocr 增加文字识别。media 处理音视频需 FFmpeg 和 ffprobe，Office 转 PDF 需 LibreOffice 的 soffice。
- developer 支持代码分析。Git 只读查询需 Git 和调用方指定的可信仓库，通过 --repository 或 ToolRegistry(repository=...) 设置。数据库分析使用 SQLite 单文件快照，先合并 WAL。
- browser 在禁用页面脚本和外部请求的 Chromium 中分析提供的 HTML。工作流支持静态检查和比较，YAML 需 workflow 扩展。不会启动工作流。
- all 包含全部 Python 扩展，外部程序仍需单独安装。

## MCP Server

安装 mcp 扩展后运行 prism-tools-mcp，使用 stdio。默认只有 search_tools 和 describe_tool。客户端配置示例仅允许计算校验值。

```json
{"mcpServers":{"prism-tools":{"command":"prism-tools-mcp","args":["--allow","file.checksum"]}}}
```

重复 --allow 可增加可用工具。execute_tool 接收 name、arguments 和 files，files 为逻辑名称到 Base64 字符串的映射。最多 100 个附件，编码后共 8 MiB，响应上限 12 MiB。不会接受宿主路径授权、仓库、凭据解析或实时浏览器控制。
