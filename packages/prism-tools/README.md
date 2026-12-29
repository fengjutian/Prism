# prism-tools 0.3.0

Python 3.11+，可独立于 Prism 后端安装。769 项工具定义中，577 项有独立执行入口。portable 表示无需后端，运行时仍可能需要依赖、授权文件或外部程序。其余 192 项需要宿主，例如桌面操作、项目启动、实时浏览器会话和宿主平台管理工具。

## 安装和命令行

从仓库根目录按需安装。第一行只安装标准库版本，第二行包含常用扩展。

```powershell
python -m pip install ./packages/prism-tools
python -m pip install "./packages/prism-tools[office,developer,browser,workflow,knowledge,mcp]"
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
- knowledge 默认使用 BM25 与中文二元组分词，安装 knowledge 扩展后改用 jieba 分词；PDF 文本抽取需要 office 扩展。检索命中返回文件路径、起止行号和页码，向量检索可通过 ToolRegistry(embed=...) 的可选批量向量回调启用。
- browser 在禁用页面脚本和外部请求的 Chromium 中分析提供的 HTML。工作流支持静态检查和比较，YAML 需 workflow 扩展。不会启动工作流。
- all 包含全部 Python 扩展，外部程序仍需单独安装。

## Embedding 与持久化索引

`knowledge.*` 支持 OpenAI 兼容的 embedding 接口，可通过环境变量配置：

- `PRISM_TOOLS_EMBEDDING_BASE_URL`
- `PRISM_TOOLS_EMBEDDING_API_KEY`
- `PRISM_TOOLS_EMBEDDING_MODEL`
- `PRISM_TOOLS_EMBEDDING_DIMENSION`
- `PRISM_TOOLS_EMBEDDING_BATCH_SIZE`（默认 16）
- `PRISM_TOOLS_EMBEDDING_TIMEOUT_SECONDS`（默认 20）
- `PRISM_TOOLS_EMBEDDING_MAX_RETRIES`（默认 2）
- `PRISM_TOOLS_EMBEDDING_RETRY_BACKOFF_SECONDS`（默认 0.5）

也兼容 `KNOWLEDGE_REMOTE_EMBEDDING_*` 环境变量别名。可用 `ToolRegistry.from_env(knowledge_index=".prism-tools/knowledge.sqlite3")`，或在 Python 中直接传 `embedding=EmbeddingConfig(...)`。自定义 `embed` 回调建议同时传 `embedding_name`，用于隔离持久化向量。

持久化索引用 SQLite 保存 chunk 与向量。`knowledge.index` 是唯一写入方，按文件 SHA-256 判断文档是否变化，并按 embedding 模型身份保存向量；`knowledge.search / chunk / similar` 优先读取未变化文档的缓存。`PRISM_TOOLS_KNOWLEDGE_INDEX` 可用于 `from_env()` 默认索引路径。

## MCP Server

安装 mcp 扩展后运行 prism-tools-mcp，使用 stdio。默认只有 search_tools 和 describe_tool。客户端配置示例仅允许计算校验值。

```json
{"mcpServers":{"prism-tools":{"command":"prism-tools-mcp","args":["--allow","file.checksum"]}}}
```

重复 --allow 可增加可用工具。execute_tool 接收 name、arguments 和 files，files 为逻辑名称到 Base64 字符串的映射。最多 100 个附件，编码后共 8 MiB，响应上限 12 MiB。不会接受宿主路径授权、仓库、凭据解析或实时浏览器控制。

## 0.3.0 新增能力

新增 44 项独立操作，后端启动时会注册它们并归入各命名空间的 Insights 工具包，但不会自动授予任何 Agent 调用权限。用 --kit 加分组名列出参数。

```powershell
prism-tools --doctor
prism-tools --install office
prism-tools --kit knowledgeInsights
'{"paths":["a","b"],"query":"项目"}' | prism-tools --run knowledge.search --args - --input a=./README.md --input b=./docs/notes.md
```

--doctor 执行一次词频测试，检查已安装的 Python 依赖版本和 PATH 中的程序。它不测试每项工具或浏览器内核。--install 在当前 Python 环境运行 pip，只接受声明的扩展组，不安装外部程序。

| 分组 | 操作及限制 |
|---|---|
| fileInsights | 校验文件清单、文件签名识别、文件扩展名统计。manifest 为逻辑文件名到 SHA-256 的映射。 |
| textInsights | Unicode规范化、文本编码检测、词频统计、近似行匹配、保序行去重、换行符检测。无 BOM 时仅确认 UTF-8。 |
| knowledgeInsights | 文本分块、全文倒排索引、全文检索排序、文档相似度。按汉字和单词检索，不持久化。 |
| dataInsights | 交叉计数表、等值内连接、缺失值统计、宽表转长表、填充空值、数值分位数、主键冲突检查。输入 CSV 或扁平 JSON 数组。join 使用同名键，结果分 left 和 right。 |
| apiInsights | OpenAPI认证方案、缺少认证的操作、服务地址清单、响应状态矩阵。输入 OpenAPI JSON，不访问网络。 |
| pdfInsights | PDF链接清单、PDF字体清单、页面尺寸检查、疑似空白页检查。疑似空白页按内容流和注释初筛。 |
| wordInsights | 修订记录提取、模板占位符提取、脚注提取、书签清单。输入 DOCX，占位符使用 {{name}}。 |
| excelInsights | 命名范围清单、合并单元格清单、公式错误单元格、外部引用清单。读取 XLSX 中已保存的错误值，不计算公式。 |
| pptInsights | 隐藏幻灯片清单、图片替代文本检查、切换效果清单、动画节点统计。按 PPTX 内部部件名定位。 |
| ocrInsights | 扫描图旋转校正、扫描图二值化、扫描白边裁剪、扫描图对比度增强。仅做灰度预处理，旋转角度由调用方传入。 |

文本、知识库、数据和 API 分析合计输入上限为 1 MiB（编码探测除外）。PDF、Office 和扫描图预处理需要 office 扩展。
