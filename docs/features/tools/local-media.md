# 本机文档与媒体工具

[高级文件与办公工具清单](advanced-local.md)列出批量整理、格式转换、媒体编辑、绘图、邮件及日历工具的参数和限制。

## 文件核对与表格数据处理

仅处理授权目录中的普通文件。只读工具不写出文件，其他工具创建独立产物。文件比对偏移从零开始。文件查重最多 200 个指定文件，总计不超过 32 MiB。表格支持 UTF-8 CSV、TSV、JSON 对象数组和 JSONL，每行必须是字段一致的扁平记录。CSV 和 TSV 保持文本，排序按字典序。JSON 数字按数值排序。仅输出支持 XLSX，列名与单元格按字面值写入。分隔文本导出对公式前缀添加单引号。

| 工具 | 参数 | 功能 |
| --- | --- | --- |
| file.checksum | path | 文件 SHA-256 校验值和字节数 |
| file.compare | paths | 逐字节比较两个文件并报告首次差异位置 |
| file.duplicates | files | 在指定文件中查找重复内容 |
| data.inspect | path | 查看表格字段、行数和空值数量 |
| data.convert | path output | 转换 CSV、TSV、JSON 和 JSONL，可导出 XLSX |
| data.merge | paths output | 按表头合并多个表格 |
| data.deduplicate | path columns output | 按指定列去重，保留首行 |
| data.select | path columns output | 选择列并重新排序 |
| data.filter | path field value output | 按字段精确匹配筛选记录 |
| data.sort | path field descending output | 按字段升序或降序排列记录 |

例如 `data.deduplicate` 使用 `{"path":"orders.csv","columns":["id"],"output":"xlsx"}`。output 可选 csv、tsv、json、jsonl、xlsx。合并时各表字段集合必须相同，按首表列序写出。总计最多 10000 行、100 列、100000 个单元格，输入总计不超过 8 MiB。筛选无匹配时 JSON 返回空数组，CSV、TSV 和 XLSX 保留表头。

## 7z、RAR 和加密 ZIP

创建 AES ZIP 时请使用可打印 ASCII 密码。需要中文密码或隐藏文件名时，建议创建加密 7z。

在「7z 归档」「RAR 读取」「加密 ZIP」中授权。需要完整的 7-Zip 控制台程序，Windows 可放在 `%LOCALAPPDATA%\Prism\tools\7-Zip`（7z.exe 和 7z.dll），或安装到 Program Files。其他环境需把 7zz 或 7z 加入服务 PATH。7-Zip 不提供 RAR 编码，本组 RAR 仅支持单卷读取。

将已知密码保存在 Prism 凭据中并绑定给 Agent。password_ref 只接受完整的 `{{secret:ARCHIVE_PASSWORD}}` 引用。不要在对话或工具参数中填写密码明文。创建加密 ZIP 使用 AES-256，文件名可见。7z 创建时传入凭据还会加密文件名，省略则创建普通 7z。

| 工具 | 参数 |
| --- | --- |
| archive7z.create、zip_aes.create | `{"files":["docs/a.txt"],"password_ref":"{{secret:ARCHIVE_PASSWORD}}"}` |
| archive7z.list、rar.list、zip_aes.list | path，列出名称、大小和加密状态。未加密文件名可以不提供密码 |
| archive7z.verify、rar.verify、zip_aes.verify | path，解码检查全部文件，验证加密内容需要已授权凭据 |
| archive7z.read_text、rar.read_text、zip_aes.read_text | path、member，预览单个 UTF-8 文本 |
| archive7z.extract、rar.extract、zip_aes.extract | path，可选 members 文件名数组，省略则全部提取为独立产物 |

例如 `rar.extract` 使用 `{"path":"sample.rar","members":["docs/a.txt"],"password_ref":"{{secret:ARCHIVE_PASSWORD}}"}`。每个输入、输出文件最多 16 MiB，展开合计最多 32 MiB、最多 50 个文件。拒绝链接、非普通文件、分卷和冲突路径。只对可信归档使用。读取授权可查看、预览、校验，解压和创建还需要编辑权限。

## TAR 与 GZIP

在「TAR 与 GZIP」工具包分别授权。查看、文本预览和校验只需读取权限，其余操作需要编辑权限。所有结果写入产物中心，原件不变。路径使用项目相对路径。

| 工具 | 参数示例 | 结果 |
| --- | --- | --- |
| tar.create | `{"files":["docs/a.txt","b.csv"],"compression":"gzip"}` | 打包为 .tar.gz，compression 传 none 时生成 .tar |
| tar.list | `{"path":"docs.tgz"}` | 列出普通文件名和字节数 |
| tar.read_text | `{"path":"docs.tar","member":"docs/a.txt"}` | 预览 UTF-8 文本，最多 16000 字符 |
| tar.extract | `{"path":"docs.tar.gz","members":["b.csv"]}` | 选取文件，省略 members 时提取全部 |
| tar.to_zip | `{"path":"docs.tar.gz"}` | 生成 ZIP 副本 |
| zip.to_tar | `{"path":"docs.zip","compression":"none"}` | 生成 TAR 或 TAR.GZ 副本 |
| gzip.compress | `{"path":"report.csv"}` | 单文件压缩 |
| gzip.decompress | `{"path":"report.csv.gz"}` | 单文件解压，不使用压缩头内的文件名 |
| gzip.verify | `{"path":"report.csv.gz"}` | 检查单流 GZIP 的 CRC 和长度，返回解压字节数 |

TAR 支持 .tar、.tar.gz 和 .tgz。仅处理普通文件，忽略空目录，拒绝链接、设备、稀疏文件和越界路径。最多 200 项，每次提取最多 50 个文件。单文件及归档输入输出各限 16 MiB，TAR 解压后含头部和填充最多 32 MiB，另受产物预算限制。格式转换保留文件内容和相对路径，不保留权限、注释和时间戳。单文件 GZIP 不支持拼接流。

## ZIP 压缩包

在「ZIP 压缩包」工具包中按需授权。使用项目相对路径和正斜杠，成员名区分大小写。只读操作需要读取权限，其余操作需要编辑权限。输出为新产物，不写回项目。若要直接在项目内打包到指定位置，使用已有的 `workspace.export_zip`。

| 工具 | 参数示例 | 结果 |
| --- | --- | --- |
| zip.list | `{"path":"a.zip"}` | 列出文件及压缩前后大小 |
| zip.verify | `{"path":"a.zip"}` | 逐文件读取并校验 CRC，不验证来源 |
| zip.read_text | `{"path":"a.zip","member":"docs/a.txt"}` | 预览 UTF-8 文本，最多 16000 字符 |
| zip.create | `{"files":["docs/a.txt","b.csv"]}` | 按项目相对路径打包 |
| zip.extract | `{"path":"a.zip","members":["b.csv"]}` | 每个文件生成一个产物，省略 members 提取全部 |
| zip.add | `{"path":"a.zip","files":["new.txt"]}` | 追加文件，遇到同名项拒绝 |
| zip.remove | `{"path":"a.zip","members":["b.csv"]}` | 生成去掉指定文件的 ZIP 副本 |

仅支持未加密的存储或 Deflate 格式。最多 200 项，输入 ZIP、单个文件和输出 ZIP 各限 16 MiB，展开总量限 32 MiB。一次提取最多 50 个文件，另受产物预算约束。拒绝路径越界、特殊文件和冲突名称。重新打包只保留文件和相对路径，不保留空目录、注释及原始权限。

## 文档与媒体

这些工具按名称单独授权。需要当前 Agent 的本地目录授权，生成产物还需要编辑权限。输入 path 或 paths 是授权项目内相对路径，每个文件最多 16 MiB。输出保存到产物中心，不覆盖输入。暂不支持团队托管工作区。仅处理可信文件，复杂排版、签名、外部链接和嵌入对象可能无法保留。

PDF 页码、PPT 页码、Excel 行列从 1 开始。图片坐标从 0 开始，单位像素。视频时间单位为秒。视频需要 PATH 中的 ffmpeg 和 ffprobe。仅支持普通 MP4，剪辑和 GIF 最多 30 秒。Office 仅支持 docx、xlsx、pptx。Word 和 PPT 替换仅针对单个文本片段，不跨格式拼接。Excel 写入按字面值处理，读取公式不重新计算，统计跳过公式。

| 工具 | 用途 | 参数 | 权限 |
| --- | --- | --- | --- |
| `pdf.info` | PDF 页数和页面尺寸 | path | 读取 |
| `pdf.text` | PDF 按页提取文本 | path page | 读取 |
| `pdf.select` | PDF 提取或重排页面 | path pages | 生成副本 |
| `pdf.merge` | PDF 合并文件 | paths | 生成副本 |
| `pdf.rotate` | PDF 旋转指定页面 | path pages angle | 生成副本 |
| `pdf.images` | 图片合成 PDF | paths | 生成副本 |
| `word.info` | Word 统计段落和表格 | path | 读取 |
| `word.read` | Word 读取正文段落 | path | 读取 |
| `word.tables` | Word 读取表格 | path | 读取 |
| `word.create` | Word 创建文档 | title text | 生成副本 |
| `word.append` | Word 追加段落 | path text | 生成副本 |
| `word.replace` | Word 替换正文文字 | path old new | 生成副本 |
| `word.add_table` | Word 追加表格 | path rows | 生成副本 |
| `excel.sheets` | Excel 查看工作表和尺寸 | path | 读取 |
| `excel.read` | Excel 读取单元格区域 | path sheet row column height width | 读取 |
| `excel.create` | Excel 创建工作簿 | sheet rows | 生成副本 |
| `excel.write` | Excel 写入单元格区域 | path sheet row column rows | 生成副本 |
| `excel.add_sheet` | Excel 新增工作表 | path sheet rows | 生成副本 |
| `excel.csv` | Excel 导出 CSV | path sheet | 生成副本 |
| `excel.summary` | Excel 数值列统计 | path sheet column | 读取 |
| `ppt.info` | PPT 查看页数和画布尺寸 | path | 读取 |
| `ppt.read` | PPT 读取幻灯片文字 | path page | 读取 |
| `ppt.notes` | PPT 读取演讲备注 | path page | 读取 |
| `ppt.create` | PPT 创建演示文稿 | slides | 生成副本 |
| `ppt.append` | PPT 追加幻灯片 | path slides | 生成副本 |
| `ppt.replace` | PPT 替换幻灯片文本 | path old new | 生成副本 |
| `image.info` | 图片查看尺寸和格式 | path | 读取 |
| `image.resize` | 图片等比缩放 | path width height | 生成副本 |
| `image.crop` | 图片裁剪 | path x y width height | 生成副本 |
| `image.rotate` | 图片顺时针旋转 | path angle | 生成副本 |
| `image.convert` | 图片转换格式 | path format | 生成副本 |
| `image.join` | 图片横向拼接 | paths | 生成副本 |
| `video.info` | 视频查看编码尺寸和时长 | path | 读取 |
| `video.frame` | 视频提取指定帧 | path seconds | 生成副本 |
| `video.trim` | 视频剪辑片段 | path seconds duration | 生成副本 |
| `video.resize` | 视频等比缩放 | path width | 生成副本 |
| `video.mute` | 视频移除音轨 | path | 生成副本 |
| `video.gif` | 视频片段转 GIF | path seconds duration | 生成副本 |

例如 `excel.create` 使用 `{"sheet":"销售","rows":[["地区","数量"],["上海",12]]}`，`ppt.create` 使用 `{"slides":[{"title":"周报","text":"本周进展"}]}`，`pdf.select` 使用 `{"path":"report.pdf","pages":[3,1]}`。图片缩放在指定边界内等比缩小。
