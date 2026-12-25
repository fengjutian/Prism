# 高级文件与办公工具

另见[文件备份、专业排版、数据分析、绘图与识别工具](pro-local.md)。

工具中心提供 12 个授权组。建议先按任务选择需要的工具，保留目录隔离。邮件和日历分开授权。生成草稿不需要邮箱凭据。仅在开发环境部署时按更新后的 requirements/core.txt 安装 icalendar，按需安装 requirements/ocr.txt、LibreOffice 和 FFmpeg。

以下限制适用于第一版。

- 图像总像素不超过 2000 万。视频裁剪需要偶数像素坐标和尺寸，拼接统一为 640×360、24 帧每秒，不保留音轨。音视频总输入时长不超过 300 秒。
- 日历合并仅保留单次事件的基础字段，按 UID 保留较高 SEQUENCE，同版本保留首条。合并和冲突检测要求带时区的起止时间，不支持全天和重复事件。
- 外部程序在本机临时目录运行，不提供操作系统级沙箱。仅转换可信来源的文件。PDF 压缩可能无法缩小已压缩的文件。

在工具中心按需授权。输入是项目相对路径，path 表示单个文件，paths 表示有序文件列表，files 表示批量文件清单。单文件最多 16 MiB，合计最多 32 MiB，单个产物最多 16 MiB，实际还受平台预算限制。读取需要有效目录授权，输出需要编辑授权。所有写出都生成独立产物，不覆盖原文件。仅用于可信文件。

## file

| 工具 | 作用 | 参数 | 权限 |
| --- | --- | --- | --- |
| `file.inventory` | 文件清单、大小及类型统计 | files | 读取 |
| `file.rename_batch` | 按字面替换文件名并打包副本 | files old new | 生成产物 |
| `file.classify` | 按扩展名分类打包副本 | files | 生成产物 |
| `file.split` | 按固定字节分卷打包 | path chunk_bytes | 生成产物 |
| `file.merge` | 按输入顺序合并二进制分卷 | files | 生成产物 |
| `file.transcode` | 文本编码转换 | path source_encoding target_encoding | 生成产物 |
| `file.text_diff` | 比较两份 UTF-8 文本的逐行差异 | paths | 读取 |

## pdf

| 工具 | 作用 | 参数 | 权限 |
| --- | --- | --- | --- |
| `pdf.render` | PDF 页面渲染为 PNG | path page | 生成产物 |
| `pdf.ocr` | 扫描 PDF 单页 OCR 识别 | path page | 读取 |
| `pdf.tables` | 提取 PDF 单页表格 | path page | 读取 |
| `pdf.watermark` | 加盖单页 PDF 水印到各页 | path overlay | 生成产物 |
| `pdf.number` | 添加 PDF 页码 | path | 生成产物 |
| `pdf.compress` | 清理冗余对象并重新压缩 PDF | path | 生成产物 |
| `pdf.delete_pages` | 删除指定 PDF 页并导出副本 | path pages | 生成产物 |

## word

| 工具 | 作用 | 参数 | 权限 |
| --- | --- | --- | --- |
| `word.template` | 批量填充 Word 正文和表格模板 | path replacements | 生成产物 |
| `word.headings` | 读取 Word 标题大纲 | path | 读取 |
| `word.header_footer` | 设置 Word 页眉页脚 | path header footer | 生成产物 |
| `word.picture` | 向 Word 末尾插入图片 | path picture | 生成产物 |
| `word.compare` | 比较两份 Word 正文内容 | paths | 读取 |

## excel

| 工具 | 作用 | 参数 | 权限 |
| --- | --- | --- | --- |
| `excel.freeze` | 冻结表格行列 | path sheet row column | 生成产物 |
| `excel.filter` | 为工作表设置自动筛选区域 | path sheet | 生成产物 |
| `excel.style` | 设置表头样式与自适应列宽 | path sheet | 生成产物 |
| `excel.chart` | 用指定两列创建柱状图或折线图 | path sheet column series chart_type title | 生成产物 |
| `excel.validation` | 为指定列设置下拉选项 | path sheet column choices | 生成产物 |
| `excel.formulas` | 列出工作表中的公式及位置 | path sheet | 读取 |
| `excel.stack` | 合并相同表头的多个工作表 | path sheet | 生成产物 |

## ppt

| 工具 | 作用 | 参数 | 权限 |
| --- | --- | --- | --- |
| `ppt.set_notes` | 设置幻灯片演讲备注 | path page text | 生成产物 |
| `ppt.picture` | 向幻灯片指定位置插入图片 | path page picture x y width | 生成产物 |
| `ppt.table` | 追加表格幻灯片 | path rows title | 生成产物 |
| `ppt.template` | 批量填充幻灯片占位文本 | path replacements | 生成产物 |
| `ppt.outline` | 提取全部幻灯片标题 | path | 读取 |

## convert

| 工具 | 作用 | 参数 | 权限 |
| --- | --- | --- | --- |
| `convert.office_pdf` | Word Excel PPT 转 PDF | path | 生成产物 |
| `convert.word_markdown` | Word 正文标题和段落转 Markdown | path | 生成产物 |
| `convert.markdown_word` | Markdown 标题段落列表转 Word | path | 生成产物 |
| `convert.ppt_markdown` | PPT 逐页导出 Markdown | path | 生成产物 |
| `convert.pdf_text` | PDF 全文导出 UTF-8 文本 | path | 生成产物 |

## image

| 工具 | 作用 | 参数 | 权限 |
| --- | --- | --- | --- |
| `image.watermark` | 叠加右下角图片水印 | path picture opacity | 生成产物 |
| `image.contact_sheet` | 多图网格缩略图 | paths column width | 生成产物 |
| `image.compress` | 压缩为指定质量 JPEG | path quality | 生成产物 |
| `image.enhance` | 调整亮度与对比度 | path brightness contrast | 生成产物 |
| `image.flip` | 水平或垂直镜像 | path axis | 生成产物 |
| `image.ocr` | 图片文字 OCR 识别 | path | 读取 |

## video

| 工具 | 作用 | 参数 | 权限 |
| --- | --- | --- | --- |
| `video.concat` | 拼接多个 MP4 画面并统一尺寸，输出无声视频 | paths | 生成产物 |
| `video.speed` | 调整 MP4 播放速度并同步音轨 | path speed | 生成产物 |
| `video.transcode` | 转码 H.264 MP4 | path | 生成产物 |
| `video.audio` | 提取视频原有音轨为 WAV | path | 生成产物 |
| `video.crop` | 裁剪视频画面 | path x y width height | 生成产物 |
| `video.rotate` | 旋转视频画面 | path angle | 生成产物 |

## audio

| 工具 | 作用 | 参数 | 权限 |
| --- | --- | --- | --- |
| `audio.info` | 读取音频采样率声道与时长 | path | 读取 |
| `audio.convert` | 转换音频格式 | path audio_format | 生成产物 |
| `audio.trim` | 裁剪音频片段 | path seconds duration | 生成产物 |
| `audio.concat` | 拼接音频并统一采样率 | paths | 生成产物 |
| `audio.volume` | 调整音频增益 | path gain_db | 生成产物 |
| `audio.normalize` | 音频响度标准化 | path | 生成产物 |
| `audio.denoise` | 音频频域降噪 | path | 生成产物 |

## diagram

| 工具 | 作用 | 参数 | 权限 |
| --- | --- | --- | --- |
| `diagram.flow` | 生成 SVG 流程图 | steps | 生成产物 |
| `diagram.sequence` | 生成 SVG 时序图 | actors messages | 生成产物 |
| `diagram.mindmap` | 生成 SVG 思维导图 | title steps | 生成产物 |
| `diagram.drawio` | 生成可编辑 Draw.io 流程图 | steps | 生成产物 |

## mail

| 工具 | 作用 | 参数 | 权限 |
| --- | --- | --- | --- |
| `mail.read` | 读取 EML 邮件正文及基础信息 | path | 读取 |
| `mail.attachments` | 查看 EML 附件清单 | path | 读取 |
| `mail.export_attachments` | 将 EML 附件打包为 ZIP | path | 生成产物 |
| `mail.draft` | 生成 EML 邮件草稿，不发送 | recipient subject text | 生成产物 |

## calendar

| 工具 | 作用 | 参数 | 权限 |
| --- | --- | --- | --- |
| `calendar.read` | 读取 ICS 日历事件 | path | 读取 |
| `calendar.create` | 创建 ICS 日程文件，不发送邀请 | title start end location | 生成产物 |
| `calendar.conflicts` | 检测 ICS 单次日程冲突 | paths | 读取 |
| `calendar.merge` | 合并多个 ICS 日历并按 UID 去重 | paths | 生成产物 |

## 使用约定

- 文件批量改名、分类和分卷输出 ZIP。合并分卷按 files 顺序拼接，输出 bin。文本编码支持 utf-8、utf-8-sig、gb18030、utf-16。对比仅显示部分差异。
- 页码、行列号从 1 开始。模板 replacements 为对象，例如 `{"{{客户}}":"张三"}`。替换针对单个文本片段。Excel 冻结坐标是首个可滚动单元格，图表第一行为系列名，column 为类别列，series 为数值列。合并工作表的 sheet 为新表名。不执行公式。PPT 插图坐标与宽度单位为毫米。
- PDF 渲染、表格提取等需要 PyMuPDF。OCR 使用平台已配置的识别器。Office 转 PDF 需要 LibreOffice，限无外部引用或活动内容的常规 OOXML。Markdown 转换只处理基础结构。
- 音视频依赖 FFmpeg 和 FFprobe，输入视频为普通 MP4，音频为 WAV、MP3、FLAC、M4A 或 OGG。剪辑参数单位为秒，输出默认 WAV 或 MP4。流程图 steps 为有序字符串数组，时序图 actors 为参与者列表，messages 为 `[{"sender":"A","receiver":"B","text":"确认"}]`。
- 邮件与日历仅处理本地 EML、ICS。时间需要 ISO 8601 时区偏移，例如 2026-12-25T09:00:00+08:00。冲突检测仅适用于有明确开始结束的单次日程，不展开重复事件。没有连接邮箱或外部日历。
