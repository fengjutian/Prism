# Office 文档解析（docx / xlsx）

> 对标：Octop 的 `infra/knowledge/parse.py`
> 状态：**已实现**

配套：[知识库 RAG](knowledge-base.md)（知识库上传立刻受益）。

## 1. 问题：最常见的两种办公文档读不了

知识库上传支持 `.txt` / `.md` / `.csv` / `.log` / `.html` / `.pdf`。
但实际要导入的东西里,占比最高的两类是 **Word 文档**和 **Excel 表格**——
合同、方案、报表、清单。

它们当时直接 415 拒绝。「不猜测」是对的,但拒绝得太干脆:
用户手里就是一份 `.docx`,让他自己去另存为 `.txt` 是把成本推给用户。

## 2. 根因：不是格式难,是依赖重

`.docx` 和 `.xlsx` 都是 **zip + XML**:

- `.docx` → `word/document.xml`(WordprocessingML);
- `.xlsx` → `xl/workbook.xml` + `xl/sharedStrings.xml` + `xl/worksheets/sheetN.xml`(SpreadsheetML)。

社区常用的 `python-docx` / `openpyxl` 是**很好的库,但我们不需要它们**:
它们能解析的东西,标准库的 `zipfile` + `xml.etree` 也能解析出正文。

而引依赖的代价在这个仓库里是真实的:`python-multipart` 缺失曾经让
**整个应用启动失败**(所以上传路由要单独一个模块、条件注册,见
`backend/app/api/knowledge_upload.py` 的注释)。多引两个解析库,
就多两个「装不上就功能不可用」的点。

## 3. 方案:标准库解析,零新依赖

`backend/app/services/parsing.py` 新增:

| 格式 | 怎么读 | 抽出什么 |
|---|---|---|
| `.docx` | `word/document.xml` | 段落一行;表格渲染成制表符分隔的行 |
| `.xlsx` | `workbook.xml` + `sharedStrings.xml` + 各 sheet | `## 工作表名` + 制表符分隔的单元格 |

关键实现点:

**共享字符串**。xlsx 的字符串大多不直接存在单元格里,而是存在
`sharedStrings.xml` 里,单元格里只存索引(`t="s"`)。不解析这张表,
所有文字都会变成裸数字。

**列位置**。单元格的引用(`r="C5"`)决定了它在第几列。跳过空单元格时
必须补上空位,否则后面的列会整体左移——表格会错位。

**公式**。不自己算,但 Excel 存盘时会写缓存值(`<f>公式</f><v>结果</v>`),
那个缓存值要能读出来。

**旧格式明确拒绝**。`.doc` / `.xls` 是 OLE 复合文档,不是 zip,解不了。
但拒绝时给一句能照做的提示:「请另存为 .docx/.xlsx 后再上传」。

## 4. 边界:防 zip 炸弹

这是 Office 解析**特有的**风险:一个几十 KB 的压缩包能解压出几百 MB。

只看上传文件的大小挡不住——所以另设两道闸:

- 整个压缩包**解压后**的总大小上限(`MAX_OFFICE_UNCOMPRESSED_BYTES`,32 MB);
- 单个成员(如 `word/document.xml`)的大小上限(16 MB)。

另外还有两个输出侧的闸:抽出来的文本总长度上限、每个工作表的行数上限。

## 5. 明确不做

- **不还原样式**。字体、颜色、编号、多级列表都不管——只要正文。
- **不算公式**。读缓存值;没有缓存值(比如程序生成的 xlsx)就是空的。
- **不读图片**。`.docx` 里的图片被忽略(要 OCR 是另一件事)。
- **不支持 `.doc` / `.xls` / `.ppt`**。旧格式与 PPT 都不在范围内。
- **不引 `python-docx` / `openpyxl`**。这是刻意的取舍:少两个依赖点。
- **不做宏、OLE 对象、嵌入文档**。只读 zip 里的 XML。

## 6. 实现位置

| 关注点 | 位置 |
|---|---|
| 解析实现 | `backend/app/services/parsing.py` `_extract_docx` / `_extract_xlsx` |
| zip 炸弹防护 | 同上 `_open_office_archive` / `_read_member` |
| 入口 | 同上 `extract_text` |
| 上传路由 | `backend/app/api/knowledge_upload.py` |

## 7. 测试

夹具用 `zipfile` **现生成**最小 OOXML,不留二进制文件——这样"文件长什么样"
在测试里是看得见的,而不是一个改不动也读不懂的 blob。

- docx:段落顺序、表格制表符分隔、空段落跳过、不是 zip、缺 `document.xml`；
- xlsx:共享字符串、数字、工作表顺序、公式缓存值、缺 `workbook.xml`；
- zip 炸弹:解压后 40 MB 的成员被拒(413);
- 旧格式:415 且带"另存为"提示;
- **真实文件**:装了 `python-docx` / `openpyxl` 时,现生成**真实**文档再解析
  （没装就跳过）——手写 OOXML 未必覆盖真实库的写法。

最后一条是关键:本仓库的解析器是照着"最小 OOXML"写的,只有拿
python-docx / openpyxl 真正存出来的文件过一遍,才发现不了写法差异。
