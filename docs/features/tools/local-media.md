# 本机文档与媒体工具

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
