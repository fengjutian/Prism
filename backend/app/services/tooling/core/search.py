"""按需加载工具 schema：把「工具目录」和「工具正文」分开。

背景与设计见 docs/features/tools/progressive-tool-loading.md。三条不变量：

1. **默认不启用**：工具数低于阈值时调用方根本不会走到这里，payload 逐字节不变；
2. **不放宽权限**：deferred 只是「模型暂时看不到 schema」，能不能调仍由工具网关判；
3. **纯函数**：不碰数据库、不碰会话，方便单独测。
"""

from __future__ import annotations

import json
import re
from typing import Any

from app.services.knowledge_base.embeddings import EmbeddingProvider, cosine

TOOL_SEARCH_NAME = "tool_search"

# 模型看到的占位描述：告诉它「这个工具存在，但要先 tool_search」。
DEFERRED_SUFFIX = "\n\n[Deferred reference: call tool_search before use.]"

# 拉丁词按整词、CJK 按单字——与 octop-harness 的 decision/select.py 同口径。
# 下划线 / 点 / 连字符都当分隔符：`conn-github.create_issue` 要能被 `create issue` 命中。
_TOKEN_RE = re.compile(r"[A-Za-z0-9]+|[\u4e00-\u9fff]+")
_NAME_WEIGHT = 3
_DESCRIPTION_WEIGHT = 1

# Only rank existing candidates. An alias never supplies a new tool or grants access.
_INTENTS = {
    "code.symbols": ("代码结构", "符号列表", "列出函数", "list symbols"),
    "code.definition": ("跳转定义", "查找定义", "函数定义", "go to definition"),
    "code.references": ("查找引用", "哪里调用", "引用位置", "find references"),
    "code.syntax_check": ("语法检查", "检查语法", "语法错误", "syntax check"),
    "workspace.preview.start": ("静态预览", "预览网页", "static preview"),
    "workspace.compare_layout": ("对比布局", "布局对比", "compare layout"),
    "workspace.check_responsive": ("移动端适配", "响应式检查", "responsive test"),
    "browser.compare_screenshots": ("截图对比", "像素差异", "visual diff"),
    "browser.network_summary": ("网络请求", "请求摘要", "network requests"),
    "browser.console_logs": ("控制台报错", "控制台日志", "脚本异常", "console errors"),
    "browser.failed_requests": ("失败请求", "请求失败", "资源加载失败", "failed requests"),
    "browser.slow_requests": ("慢请求", "加载缓慢", "加载太慢", "slow requests"),
    "local_directory.grep": ("搜索代码", "查找文本", "search code"),
    "local_directory.read_many": ("批量读取", "读取多个文件", "read multiple files"),
    "git.status": ("改了哪些文件", "工作树状态", "git status"),
    "git.branches": ("分支列表", "查看分支", "list branches"),
    "git.tags": ("查看标签", "版本标签", "list tags"),
    "git.tracked_files": ("跟踪文件", "tracked files"),
    "git.staged_files": ("暂存文件", "暂存区", "staged files"),
    "git.conflicts": ("合并冲突", "冲突文件", "merge conflicts"),
    "git.untracked_files": ("未跟踪文件", "untracked files"),
    "git.deleted_files": ("未暂存删除", "已删除文件", "deleted files"),
    "pdf.info": ("PDF 页数和页面尺寸", "pdf info"),
    "pdf.text": ("PDF 按页提取文本", "pdf text"),
    "pdf.select": ("PDF 提取或重排页面", "pdf select"),
    "pdf.merge": ("PDF 合并文件", "pdf merge"),
    "pdf.rotate": ("PDF 旋转指定页面", "pdf rotate"),
    "pdf.images": ("图片合成 PDF", "pdf images"),
    "word.info": ("Word 统计段落和表格", "word info"),
    "word.read": ("Word 读取正文段落", "word read"),
    "word.tables": ("Word 读取表格", "word tables"),
    "word.create": ("Word 创建文档", "word create"),
    "word.append": ("Word 追加段落", "word append"),
    "word.replace": ("Word 替换正文文字", "word replace"),
    "word.add_table": ("Word 追加表格", "word add_table"),
    "excel.sheets": ("Excel 查看工作表和尺寸", "excel sheets"),
    "excel.read": ("Excel 读取单元格区域", "excel read"),
    "excel.create": ("Excel 创建工作簿", "excel create"),
    "excel.write": ("Excel 写入单元格区域", "excel write"),
    "excel.add_sheet": ("Excel 新增工作表", "excel add_sheet"),
    "excel.csv": ("Excel 导出 CSV", "excel csv"),
    "excel.summary": ("Excel 数值列统计", "excel summary"),
    "ppt.info": ("PPT 查看页数和画布尺寸", "ppt info"),
    "ppt.read": ("PPT 读取幻灯片文字", "ppt read"),
    "ppt.notes": ("PPT 读取演讲备注", "ppt notes"),
    "ppt.create": ("PPT 创建演示文稿", "ppt create"),
    "ppt.append": ("PPT 追加幻灯片", "ppt append"),
    "ppt.replace": ("PPT 替换幻灯片文本", "ppt replace"),
    "image.info": ("图片查看尺寸和格式", "image info"),
    "image.resize": ("图片等比缩放", "image resize"),
    "image.crop": ("图片裁剪", "image crop"),
    "image.rotate": ("图片顺时针旋转", "image rotate"),
    "image.convert": ("图片转换格式", "image convert"),
    "image.join": ("图片横向拼接", "image join"),
    "file.checksum": ("文件 SHA-256 校验值和字节数", "file hash"),
    "file.inventory": ("文件清单、大小及类型统计", "file inventory"),
    "file.snapshot": ("ZIP快照含校验清单", "file snapshot"),
    "file.restore": ("从快照校验并恢复为ZIP副本", "file restore"),
    "file.incremental": ("对比快照生成增量备份包", "file incremental"),
    "file.sync_plan": ("预览相对快照新增变更及缺失项", "file sync plan"),
    "file.tree": ("按指定路径生成目录树", "file tree"),
    "file.manifest": ("导出SHA256交付清单", "file manifest"),
    "file.replace_batch": ("批量替换UTF8文本并打包", "file replace batch"),
    "file.find_large": ("按大小阈值筛选文件", "file find large"),
    "file.find_empty": ("筛选空文件", "file find empty"),
    "file.sequence": ("批量编号打包", "file sequence"),
    "file.flatten": ("扁平化目录并打包", "file flatten"),
    "file.concat_text": ("拼接UTF8文本带来源标题", "file concat text"),
    "pdf.bookmarks": ("读取PDF书签", "pdf bookmarks"),
    "pdf.set_bookmarks": ("按页标题重建PDF书签", "pdf set bookmarks"),
    "pdf.annotations": ("列出PDF批注", "pdf annotations"),
    "pdf.annotate": ("添加文字批注", "pdf annotate"),
    "pdf.fields": ("读取PDF表单字段", "pdf fields"),
    "pdf.fill": ("填写PDF文本表单", "pdf fill"),
    "pdf.redact": ("精确匹配并移除PDF可搜索文字", "pdf redact"),
    "pdf.highlight": ("高亮匹配的PDF文字", "pdf highlight"),
    "pdf.split": ("按页拆分为ZIP", "pdf split"),
    "pdf.searchable": ("单页扫描件重建可搜索PDF", "pdf searchable"),
    "word.toc": ("生成Word目录域", "word toc"),
    "word.style": ("设置正文默认字体字号", "word style"),
    "word.page_break": ("追加分页及段落", "word page break"),
    "word.comment": ("给匹配段落添加批注", "word comment"),
    "word.comments": ("读取Word批注", "word comments"),
    "word.mail_merge": ("按记录批量套打Word文档", "word mail merge"),
    "word.margins": ("设置页边距毫米", "word margins"),
    "word.landscape": ("横向页面布局", "word landscape"),
    "word.page_numbers": ("页脚追加页码域", "word page numbers"),
    "word.links": ("提取正文超链接", "word links"),
    "word.table_csv": ("导出指定表格CSV", "word table csv"),
    "word.statistics": ("统计字数段落和表格", "word statistics"),
    "excel.pivot": ("生成交叉汇总表数值求和", "excel pivot"),
    "excel.groupby": ("按列分组求和", "excel groupby"),
    "excel.join": ("按同名列左连接两个工作表", "excel join"),
    "excel.lookup": ("精确查找并返回匹配行", "excel lookup"),
    "excel.deduplicate": ("按列去重保留首行", "excel deduplicate"),
    "excel.conditional_format": ("高亮大于阈值的数值", "excel conditional format"),
    "excel.split": ("按列分组拆分工作簿ZIP", "excel split"),
    "excel.compare": ("对比两份工作簿同名表", "excel compare"),
    "excel.clean": ("清理单元格首尾空白和空行", "excel clean"),
    "excel.dashboard": ("汇总统计与柱状图", "excel dashboard"),
    "excel.protect": ("启用工作表防误编辑保护", "excel protect"),
    "excel.transpose": ("转置工作表", "excel transpose"),
    "excel.profile": ("统计列空值与数值范围", "excel profile"),
    "excel.sort": ("按指定列升序排列", "excel sort"),
    "excel.hide": ("隐藏指定列", "excel hide"),
    "excel.print": ("设置横向单页宽打印", "excel print"),
    "ppt.masters": ("列出母版和布局", "ppt masters"),
    "ppt.palette": ("统一标题和正文配色", "ppt palette"),
    "ppt.align": ("整页形状左对齐", "ppt align"),
    "ppt.chart": ("追加柱状图幻灯片", "ppt chart"),
    "ppt.merge": ("合并多份演示的文本内容为新幻灯片", "ppt merge"),
    "ppt.duplicate": ("复制指定页文字和位置", "ppt duplicate"),
    "ppt.delete": ("删除指定幻灯片", "ppt delete"),
    "ppt.reorder": ("按完整页序重排幻灯片", "ppt reorder"),
    "ppt.background": ("设置页面背景色", "ppt background"),
    "ppt.numbers": ("追加幻灯片页码", "ppt numbers"),
    "ppt.textbox": ("添加指定位置文本框毫米", "ppt textbox"),
    "ppt.notes_export": ("导出全部备注为文本", "ppt notes export"),
    "visio.create": ("生成基础可编辑VSDX流程图", "visio create"),
    "visio.read": ("读取VSDX首页形状", "visio read"),
    "visio.add_shape": ("向基础VSDX追加矩形", "visio add shape"),
    "visio.connect": ("在基础VSDX中添加连线", "visio connect"),
    "visio.layout": ("基础VSDX按网格重排", "visio layout"),
    "visio.export": ("基础VSDX导出SVG", "visio export"),
    "diagram.uml": ("生成类图SVG", "diagram uml"),
    "diagram.er": ("生成实体关系图SVG", "diagram er"),
    "diagram.swimlane": ("生成泳道图SVG", "diagram swimlane"),
    "diagram.organization": ("生成组织架构图SVG", "diagram organization"),
    "diagram.gantt": ("生成甘特图SVG", "diagram gantt"),
    "diagram.network": ("生成网络拓扑SVG", "diagram network"),
    "diagram.architecture": ("生成架构分层SVG", "diagram architecture"),
    "diagram.mermaid": ("导出Mermaid流程图源码", "diagram mermaid"),
    "convert.markdown_html": ("基础Markdown转HTML", "convert markdown html"),
    "convert.html_text": ("HTML提取纯文本", "convert html text"),
    "convert.html_word": ("HTML正文转Word", "convert html word"),
    "convert.word_html": ("Word正文与表格转HTML", "convert word html"),
    "convert.text_epub": ("UTF8文本转EPUB", "convert text epub"),
    "convert.epub_text": ("按阅读顺序从EPUB提取文本", "convert epub text"),
    "convert.text_odt": ("UTF8文本转ODT", "convert text odt"),
    "convert.odt_text": ("ODT段落转纯文本", "convert odt text"),
    "convert.text_rtf": ("UTF8文本转RTF", "convert text rtf"),
    "convert.excel_html": ("工作表转HTML表格", "convert excel html"),
    "convert.csv_excel": ("UTF8CSV转Excel", "convert csv excel"),
    "convert.ppt_html": ("PPT文本转HTML", "convert ppt html"),
    "ocr.layout": ("OCR文字块及坐标", "ocr layout"),
    "ocr.invoice": ("票据号码日期金额候选", "ocr invoice"),
    "ocr.contact": ("名片邮箱电话候选", "ocr contact"),
    "ocr.table": ("OCR按行重建表格Excel", "ocr table"),
    "ocr.batch": ("批量图片识别导出文本", "ocr batch"),
    "ocr.json": ("导出文字位置及置信度JSON", "ocr json"),
    "ocr.low_confidence": ("筛选低置信度识别块", "ocr low confidence"),
    "ocr.search": ("查找文字并返回位置", "ocr search"),
    "ocr.overlay": ("绘制OCR区域预览", "ocr overlay"),
    "ocr.markdown": ("按行导出识别文本Markdown", "ocr markdown"),
    "image.remove_background": ("按颜色容差去除纯色背景", "image remove background"),
    "image.trim": ("自动裁掉同色边缘", "image trim"),
    "image.pad": ("居中扩展画布", "image pad"),
    "image.exif": ("查看基础EXIF信息", "image exif"),
    "image.strip": ("去除元数据导出PNG", "image strip"),
    "image.batch_resize": ("批量等比缩放输出ZIP", "image batch resize"),
    "image.grayscale": ("转灰度图", "image grayscale"),
    "image.blur": ("高斯模糊", "image blur"),
    "image.sharpen": ("锐化图片", "image sharpen"),
    "image.pixelate": ("指定区域像素化", "image pixelate"),
    "image.palette": ("提取主色板", "image palette"),
    "image.difference": ("生成两图差异图", "image difference"),
    "image.icon": ("输出多尺寸ICO", "image icon"),
    "image.print_sheet": ("A4多图打印排版PDF", "image print sheet"),
    "file.rename_batch": ("按字面替换文件名并打包副本", "file rename batch"),
    "file.classify": ("按扩展名分类打包副本", "file classify"),
    "file.split": ("按固定字节分卷打包", "file split"),
    "file.merge": ("按输入顺序合并二进制分卷", "file merge"),
    "file.transcode": ("文本编码转换", "file transcode"),
    "file.text_diff": ("比较两份 UTF-8 文本的逐行差异", "file text diff"),
    "pdf.render": ("PDF 页面渲染为 PNG", "pdf render"),
    "pdf.ocr": ("扫描 PDF 单页 OCR 识别", "pdf ocr"),
    "pdf.tables": ("提取 PDF 单页表格", "pdf tables"),
    "pdf.watermark": ("加盖单页 PDF 水印到各页", "pdf watermark"),
    "pdf.number": ("添加 PDF 页码", "pdf number"),
    "pdf.compress": ("清理冗余对象并重新压缩 PDF", "pdf compress"),
    "pdf.delete_pages": ("删除指定 PDF 页并导出副本", "pdf delete pages"),
    "word.template": ("批量填充 Word 正文和表格模板", "word template"),
    "word.headings": ("读取 Word 标题大纲", "word headings"),
    "word.header_footer": ("设置 Word 页眉页脚", "word header footer"),
    "word.picture": ("向 Word 末尾插入图片", "word picture"),
    "word.compare": ("比较两份 Word 正文内容", "word compare"),
    "excel.freeze": ("冻结表格行列", "excel freeze"),
    "excel.filter": ("为工作表设置自动筛选区域", "excel filter"),
    "excel.style": ("设置表头样式与自适应列宽", "excel style"),
    "excel.chart": ("用指定两列创建柱状图或折线图", "excel chart"),
    "excel.validation": ("为指定列设置下拉选项", "excel validation"),
    "excel.formulas": ("列出工作表中的公式及位置", "excel formulas"),
    "excel.stack": ("合并相同表头的多个工作表", "excel stack"),
    "ppt.set_notes": ("设置幻灯片演讲备注", "ppt set notes"),
    "ppt.picture": ("向幻灯片指定位置插入图片", "ppt picture"),
    "ppt.table": ("追加表格幻灯片", "ppt table"),
    "ppt.template": ("批量填充幻灯片占位文本", "ppt template"),
    "ppt.outline": ("提取全部幻灯片标题", "ppt outline"),
    "convert.office_pdf": ("Word Excel PPT 转 PDF", "convert office pdf"),
    "convert.word_markdown": ("Word 正文标题和段落转 Markdown", "convert word markdown"),
    "convert.markdown_word": ("Markdown 标题段落列表转 Word", "convert markdown word"),
    "convert.ppt_markdown": ("PPT 逐页导出 Markdown", "convert ppt markdown"),
    "convert.pdf_text": ("PDF 全文导出 UTF-8 文本", "convert pdf text"),
    "image.watermark": ("叠加右下角图片水印", "image watermark"),
    "image.contact_sheet": ("多图网格缩略图", "image contact sheet"),
    "image.compress": ("压缩为指定质量 JPEG", "image compress"),
    "image.enhance": ("调整亮度与对比度", "image enhance"),
    "image.flip": ("水平或垂直镜像", "image flip"),
    "image.ocr": ("图片文字 OCR 识别", "image ocr"),
    "video.concat": ("拼接多个 MP4 画面并统一尺寸，输出无声视频", "video concat"),
    "video.speed": ("调整 MP4 播放速度并同步音轨", "video speed"),
    "video.transcode": ("转码 H.264 MP4", "video transcode"),
    "video.audio": ("提取视频原有音轨为 WAV", "video audio"),
    "video.crop": ("裁剪视频画面", "video crop"),
    "video.rotate": ("旋转视频画面", "video rotate"),
    "audio.info": ("读取音频采样率声道与时长", "audio info"),
    "audio.convert": ("转换音频格式", "audio convert"),
    "audio.trim": ("裁剪音频片段", "audio trim"),
    "audio.concat": ("拼接音频并统一采样率", "audio concat"),
    "audio.volume": ("调整音频增益", "audio volume"),
    "audio.normalize": ("音频响度标准化", "audio normalize"),
    "audio.denoise": ("音频频域降噪", "audio denoise"),
    "diagram.flow": ("生成 SVG 流程图", "diagram flow"),
    "diagram.sequence": ("生成 SVG 时序图", "diagram sequence"),
    "diagram.mindmap": ("生成 SVG 思维导图", "diagram mindmap"),
    "diagram.drawio": ("生成可编辑 Draw.io 流程图", "diagram drawio"),
    "mail.read": ("读取 EML 邮件正文及基础信息", "mail read"),
    "mail.attachments": ("查看 EML 附件清单", "mail attachments"),
    "mail.export_attachments": ("将 EML 附件打包为 ZIP", "mail export attachments"),
    "mail.draft": ("生成 EML 邮件草稿，不发送", "mail draft"),
    "calendar.read": ("读取 ICS 日历事件", "calendar read"),
    "calendar.create": ("创建 ICS 日程文件，不发送邀请", "calendar create"),
    "calendar.conflicts": ("检测 ICS 单次日程冲突", "calendar conflicts"),
    "calendar.merge": ("合并多个 ICS 日历并按 UID 去重", "calendar merge"),
    "file.compare": ("逐字节比较两个文件并报告首次差异位置", "compare files"),
    "file.duplicates": ("在指定文件中查找重复内容", "duplicate files"),
    "data.inspect": ("查看表格字段、行数和空值数量", "table profile"),
    "data.convert": ("转换 CSV、TSV、JSON 和 JSONL，可导出 XLSX", "convert csv json excel"),
    "data.merge": ("按表头合并多个表格", "merge tables"),
    "data.deduplicate": ("按指定列去重，保留首行", "remove duplicates"),
    "data.select": ("选择列并重新排序", "select columns"),
    "data.filter": ("按字段精确匹配筛选记录", "filter rows"),
    "data.sort": ("按字段升序或降序排列记录", "sort rows"),
    "zip.list": ("查看压缩包", "压缩包清单", "list zip"),
    "zip.verify": ("压缩包完整性", "校验压缩包", "verify zip"),
    "zip.read_text": ("预览压缩文件", "read zip text"),
    "zip.create": ("打包文件", "创建压缩包", "compress files"),
    "tar.create": ("打包 TAR 或 TAR.GZ", "create tar"),
    "tar.list": ("查看 TAR 文件列表", "list tar"),
    "tar.read_text": ("预览 TAR 内 UTF-8 文本", "read tar text"),
    "archive7z.create": ("7z 创建", "7z create"),
    "archive7z.list": ("7z 查看文件清单", "7z list"),
    "archive7z.read_text": ("7z 预览 UTF-8 文本", "7z read_text"),
    "archive7z.verify": ("7z 校验文件完整性", "7z verify"),
    "archive7z.extract": ("7z 解压到产物中心", "7z extract"),
    "rar.list": ("RAR 查看文件清单", "rar list"),
    "rar.read_text": ("RAR 预览 UTF-8 文本", "rar read_text"),
    "rar.verify": ("RAR 校验文件完整性", "rar verify"),
    "rar.extract": ("RAR 解压到产物中心", "rar extract"),
    "zip_aes.create": ("加密 ZIP 创建", "encrypted zip create"),
    "zip_aes.list": ("加密 ZIP 查看文件清单", "encrypted zip list"),
    "zip_aes.read_text": ("加密 ZIP 预览 UTF-8 文本", "encrypted zip read_text"),
    "zip_aes.verify": ("加密 ZIP 校验文件完整性", "encrypted zip verify"),
    "zip_aes.extract": ("加密 ZIP 解压到产物中心", "encrypted zip extract"),
    "tar.extract": ("解压 TAR 或 TGZ 到产物中心", "extract tar"),
    "tar.to_zip": ("TAR 转 ZIP", "tar to zip"),
    "zip.to_tar": ("ZIP 转 TAR 或 TAR.GZ", "zip to tar"),
    "gzip.compress": ("GZIP 单文件压缩", "gzip compress"),
    "gzip.decompress": ("解压 GZ 单文件", "gunzip"),
    "gzip.verify": ("检查 GZIP 完整性", "gzip verify"),
    "zip.extract": ("解压", "解压缩", "unzip", "extract archive"),
    "zip.add": ("追加压缩文件", "add to zip"),
    "zip.remove": ("移除压缩包成员", "remove from zip"),
    "video.info": ("视频查看编码尺寸和时长", "video info"),
    "video.frame": ("视频提取指定帧", "video frame"),
    "video.trim": ("视频剪辑片段", "video trim"),
    "video.resize": ("视频等比缩放", "video resize"),
    "video.mute": ("视频移除音轨", "video mute"),
    "video.gif": ("视频片段转 GIF", "video gif"),
    "database.storage": ("数据库空间", "空闲页", "sqlite storage"),
    "database.quick_check": ("数据库完整性", "快速检查", "quick check"),
    "database.count": ("表行数", "统计记录数", "row count"),
    "database.foreign_keys": ("外键", "表关系", "foreign keys"),
    "git.changed_files": ("提交变更文件", "commit files"),
    "database.tables": ("列出数据表", "数据库表", "list tables"),
    "database.schema": ("表结构", "查看字段", "table schema"),
    "database.indexes": ("查看索引", "数据库索引", "list indexes"),
    "database.query": ("查询数据", "查询表", "sqlite query"),
    "database.explain": ("查询计划", "执行计划", "explain query"),
    "shell.python.test": ("python 测试", "python单元测试", "unittest"),
    "shell.python.deps_check": ("pip check", "python 依赖冲突"),
    "shell.python.fmt_check": ("ruff format", "python 格式检查"),
    "shell.python.collect": ("pytest collect", "列出测试用例"),
    "shell.python.packages": ("pip list", "已安装的包"),
    "shell.python.slow_tests": ("pytest durations", "慢测试"),
    "shell.rust.duplicates": ("cargo tree duplicates", "rust 重复依赖"),
    "shell.rust.all_targets": ("cargo check --all-targets", "rust 全目标检查"),
    "shell.rust.tree": ("cargo tree", "rust 依赖树"),
    "shell.rust.doc": ("cargo doc", "生成 rust 文档"),
    "shell.rust.doctest": ("cargo test --doc", "rust 文档测试"),
    "shell.python.pytest": ("pytest", "运行 pytest"),
    "shell.python.build": ("python 构建", "打包 wheel", "build wheel"),
    "shell.python.lint": ("ruff check", "python 静态检查"),
    "shell.python.typecheck": ("mypy", "python 类型检查"),
    "shell.rust.check": ("cargo check", "rust 编译检查"),
    "shell.python.coverage": ("python 覆盖率", "pytest cov"),
    "shell.python.last_failed": ("重跑失败测试", "pytest last failed"),
    "shell.python.lint_stats": ("ruff 统计", "lint statistics"),
    "shell.rust.release": ("rust 发布构建", "cargo build release"),
    "shell.rust.features": ("rust 特性树", "cargo tree features"),
    "shell.rust.collect": ("rust 测试列表", "cargo test list"),
    "shell.go.modules": ("go 模块依赖", "go list modules"),
    "shell.go.verify": ("go 依赖校验", "go mod verify"),
    "shell.go.collect": ("go 测试列表", "go test list"),
    "shell.go.benchmark": ("go 基准测试", "go benchmark"),
    "shell.go.build": ("go build", "构建 Go 模块全部包"),
    "shell.go.test": ("go test", "运行 Go 测试"),
    "shell.maven.validate": ("mvn validate", "Maven 校验项目配置", "java 校验项目配置"),
    "shell.maven.compile": ("mvn compile", "Maven 编译主源码", "java 编译主源码"),
    "shell.maven.test": ("mvn test", "Maven 运行单元测试", "java 运行单元测试"),
    "shell.maven.package": ("mvn package", "Maven 打包项目", "java 打包项目"),
    "shell.maven.verify": ("mvn verify", "Maven 运行验证阶段", "java 运行验证阶段"),
    "shell.gradle.classes": ("gradle classes", "Gradle 编译主类及资源", "java 编译主类及资源"),
    "shell.gradle.test": ("gradle test", "Gradle 运行测试", "java 运行测试"),
    "shell.gradle.build": ("gradle build", "Gradle 构建并检查项目", "java 构建并检查项目"),
    "shell.gradle.tasks": ("gradle tasks", "Gradle 列出可用任务", "java 列出可用任务"),
    "shell.gradle.dependencies": ("gradle dependencies", "Gradle 查看依赖树", "java 查看依赖树"),
    "shell.go.coverage": ("go test -cover", "统计 Go 测试覆盖率"),
    "shell.go.vet": ("go vet", "运行 Go 静态检查"),
    "shell.go.packages": ("go list", "列出 Go 模块中的包"),
    "shell.rust.build": ("cargo build", "构建 rust"),
    "shell.rust.test": ("cargo test", "rust 测试"),
    "shell.rust.clippy": ("cargo clippy", "rust 静态检查"),
    "shell.rust.fmt_check": ("cargo fmt", "rust 格式检查"),
    "shell.dev.start": ("启动开发服务", "启动项目", "npm run dev", "start dev server"),
    "shell.dev.logs": ("服务日志", "启动日志", "dev logs"),
    "shell.dev.restart": ("重启服务", "重启项目", "restart server"),
    "shell.dev.health": ("健康检查", "服务可用", "health check"),
    "shell.dev.diagnose": ("启动失败", "服务诊断", "diagnose server"),
    "shell.task.start": ("后台运行", "后台构建", "background task"),
    "shell.task.list": ("后台任务列表", "列出后台任务", "list background tasks"),
    "shell.task.status": ("后台任务状态", "构建进度", "task status"),
    "shell.task.output": ("后台任务输出", "构建日志", "task output"),
    "shell.task.wait": ("等待后台任务", "wait for task"),
    "shell.task.cancel": ("取消后台任务", "取消构建", "cancel task"),
    "shell.install": ("安装依赖", "install dependencies"),
    "shell.build": ("构建项目", "打包项目", "npm run build"),
    "shell.test": ("运行测试", "单元测试", "run tests"),
    "shell.typecheck": ("类型检查", "检查类型", "type check"),
    "shell.lint": ("静态检查", "代码规范", "run lint"),
}


def _function(spec: dict[str, Any]) -> dict[str, Any]:
    function = spec.get("function")
    return function if isinstance(function, dict) else {}


def spec_name(spec: dict[str, Any]) -> str:
    return str(_function(spec).get("name") or "")


def spec_chars(spec: dict[str, Any]) -> int:
    """一条 spec 在请求里大约占多少字符（名字 + 描述 + 参数 schema）。"""
    function = _function(spec)
    return (
        len(str(function.get("name") or ""))
        + len(str(function.get("description") or ""))
        + len(json.dumps(function.get("parameters") or {}, ensure_ascii=False))
    )


def total_chars(specs: list[dict[str, Any]]) -> int:
    return sum(spec_chars(spec) for spec in specs)


def should_defer(specs: list[dict[str, Any]], *, min_tools: int, min_chars: int) -> bool:
    """工具数或总字符超过阈值才启用分层。"""
    if min_tools <= 0 and min_chars <= 0:
        return False
    return len(specs) > min_tools or total_chars(specs) > min_chars


def split_specs(
    specs: list[dict[str, Any]],
    *,
    bound_names: set[str],
    min_tools: int,
    min_chars: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """返回 ``(core, deferred)``。

    - 不超阈值：``(specs, [])``，调用方应当完全走旧路径；
    - 超阈值：**显式绑定**给这个 Agent 的工具优先留在 core（用户明确选了它，
      每次都要去 tool_search 一次很反直觉），不够 ``min_tools`` 再按注册表顺序补；
    - 剩下的进 deferred，保持原有相对顺序（prompt 前缀更稳定）。
    """
    if not should_defer(specs, min_tools=min_tools, min_chars=min_chars):
        return list(specs), []

    core: list[dict[str, Any]] = [spec for spec in specs if spec_name(spec) in bound_names]
    core_names = {spec_name(spec) for spec in core}
    if len(core) < min_tools:
        for spec in specs:
            if len(core) >= min_tools:
                break
            name = spec_name(spec)
            if name in core_names:
                continue
            core.append(spec)
            core_names.add(name)
    deferred = [spec for spec in specs if spec_name(spec) not in core_names]
    return core, deferred


def deferred_reference(spec: dict[str, Any]) -> dict[str, Any]:
    """把一条完整 spec 压成「只有名字和一句话」的引用。

    参数 schema 给空对象：模型不会拿它去调用，只会看到这个工具**存在**。
    """
    function = _function(spec)
    description = str(function.get("description") or "")
    return {
        "type": "function",
        "function": {
            "name": spec_name(spec),
            "description": f"{description}{DEFERRED_SUFFIX}".strip(),
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    }


def tool_search_spec(top_k: int = 5) -> dict[str, Any]:
    """`tool_search` 自身的 schema：固定不变，免得每轮都刷新前缀。"""
    return {
        "type": "function",
        "function": {
            "name": TOOL_SEARCH_NAME,
            "description": (
                "按关键词检索尚未加载的工具，返回它们的完整参数 schema。"
                "工具列表里带 [Deferred reference] 的工具必须先调用它才能使用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "要做什么，用自然语言，比如「创建 issue」"},
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 10,
                        "default": top_k,
                    },
                },
                "required": ["query"],
                "additionalProperties": False,
            },
        },
    }


def _tokens(text: str) -> set[str]:
    found: set[str] = set()
    for token in _TOKEN_RE.findall(text or ""):
        if "\u4e00" <= token[0] <= "\u9fff":
            found.update(ch for ch in token if "\u4e00" <= ch <= "\u9fff")
        elif len(token) >= 2:
            found.add(token.lower())
    return found


def score(query: str, spec: dict[str, Any]) -> int:
    """名字命中权重 3、描述命中权重 1。"""
    wanted = _tokens(query)
    if not wanted:
        return 0
    function = _function(spec)
    name = str(function.get("name") or "").lower()
    normalized = " ".join(query.lower().split())
    if name == normalized:
        return 1000
    intent = any(phrase in normalized for phrase in _INTENTS.get(name, ()))
    name_hits = len(wanted & _tokens(name))
    description_hits = len(wanted & _tokens(str(function.get("description") or "")))
    return name_hits * _NAME_WEIGHT + description_hits * _DESCRIPTION_WEIGHT + (20 if intent else 0)


def search(catalog: list[dict[str, Any]], query: str, *, limit: int = 5) -> tuple[list[dict[str, Any]], bool]:
    """在 deferred 目录里检索。返回 ``(matches, matched)``。

    ``matched=False`` 表示没有任何命中、返回的是「目录前几条」——
    让模型至少知道大概有哪些能力，而不是拿到空结果后反复重试同一个词。
    """
    if not catalog or limit <= 0:
        return [], False
    ranked = sorted(
        ((score(query, spec), index, spec) for index, spec in enumerate(catalog)),
        key=lambda item: (-item[0], item[1]),
    )
    hits = [item for item in ranked if item[0] > 0][:limit]
    if hits:
        return [spec for _score, _index, spec in hits], True
    return catalog[:limit], False


def semantic_search(
    catalog: list[dict[str, Any]],
    query: str,
    *,
    provider: EmbeddingProvider,
    limit: int = 5,
) -> tuple[list[dict[str, Any]], bool]:
    """Rank deferred tools by embedding similarity, preserving catalog order for ties."""
    if not catalog or limit <= 0:
        return [], False
    texts = [query]
    for spec in catalog:
        function = _function(spec)
        texts.append(f"{function.get('name') or ''}\n{function.get('description') or ''}")
    vectors = provider.embed(texts)
    if len(vectors) != len(texts):
        raise ValueError("embedding provider returned an unexpected vector count")
    ranked = sorted(
        (
            (cosine(vectors[0], vector), index, spec)
            for index, (vector, spec) in enumerate(zip(vectors[1:], catalog, strict=True))
        ),
        key=lambda item: (-item[0], item[1]),
    )
    hits = [item for item in ranked if item[0] > 0][:limit]
    if hits:
        return [spec for _score, _index, spec in hits], True
    return catalog[:limit], False


def hybrid_search(
    catalog: list[dict[str, Any]],
    query: str,
    *,
    provider: EmbeddingProvider,
    lexical_weight: float = 0.35,
    limit: int = 5,
) -> tuple[list[dict[str, Any]], bool, list[dict[str, Any]]]:
    """Combine lexical and embedding scores and expose safe ranking reasons."""
    if not catalog or limit <= 0:
        return [], False, []
    weight = max(0.0, min(float(lexical_weight), 1.0))
    texts = [query]
    for spec in catalog:
        function = _function(spec)
        texts.append(f"{function.get('name') or ''}\n{function.get('description') or ''}")
    vectors = provider.embed(texts)
    if len(vectors) != len(texts):
        raise ValueError("embedding provider returned an unexpected vector count")
    lexical = [score(query, spec) for spec in catalog]
    lexical_max = max(lexical, default=0) or 1
    ranked = []
    for index, (spec, vector, lexical_score) in enumerate(zip(catalog, vectors[1:], lexical, strict=True)):
        semantic_score = cosine(vectors[0], vector)
        combined = weight * (lexical_score / lexical_max) + (1.0 - weight) * max(semantic_score, 0.0)
        if lexical_score > 0 and semantic_score > 0:
            reason = "hybrid"
        else:
            reason = "lexical" if lexical_score > 0 else "semantic"
        ranked.append(
            (
                combined,
                index,
                spec,
                {
                    "name": spec_name(spec),
                    "score": round(combined, 6),
                    "lexical_score": lexical_score,
                    "semantic_score": round(semantic_score, 6),
                    "reason": reason,
                },
            )
        )
    ranked.sort(key=lambda item: (-item[0], item[1]))
    hits = [item for item in ranked if item[0] > 0][:limit]
    if not hits:
        return (
            catalog[:limit],
            False,
            [{"name": spec_name(spec), "score": 0.0, "reason": "catalog_fallback"} for spec in catalog[:limit]],
        )
    return [item[2] for item in hits], True, [item[3] for item in hits]
