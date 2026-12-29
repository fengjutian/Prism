# 两批本地工具清单

## 使用示例

在授权工作目录内准备输入文件后，按需选择工具。

| 任务 | 工具 | 参数示例 |
|---|---|---|
| 备份交付文件 | `file.snapshot` | `{"files":["report.docx","data.xlsx"]}` |
| 核对备份后变更 | `file.sync_plan` | `{"files":["report.docx","data.xlsx"],"baseline":"base.zip"}` |
| 按部门、月份汇总金额 | `excel.pivot` | `{"path":"data.xlsx","sheet":"销售","column":1,"metric":2,"series":3}` |
| 批量套打 | `word.mail_merge` | `{"path":"report.docx","records":[{"{{姓名}}":"张三"},{"{{姓名}}":"李四"}]}` |
| 提取扫描页并生成文字层 | `pdf.searchable` | `{"path":"scan.pdf","page":1}` |
| 可编辑流程图 | `visio.create` | `{"steps":["收件","复核","归档"]}` |
| 泳道审批流程图 | `visio.create_flow` | `{"flow":{"lanes":["员工","主管"],"nodes":[{"id":"start","text":"开始","lane":1,"kind":"start"},{"id":"review","text":"审批","lane":2,"kind":"decision"}],"edges":[{"from":"start","to":"review","label":"提交"}]}}` |
| 实体关系图 | `diagram.er` | `{"nodes":["客户|编号","订单|客户编号"],"edges":[[1,2]]}` |

快照输出位于产物中心。用作 baseline 前需将其保存到已授权目录。清单用于检查内容一致性，不证明文件来源。Excel 分组、透视、去重、拆分等导出新表，要求先将公式转换为值；join 使用左表指定列的标题匹配右表唯一键。Word 模板占位符需位于同一格式片段内。

## 范围和限制

默认通过工具中心按组授权。只读工具返回结构化结果，其余生成独立产物，均沿用目录隔离、授权和审计。只处理可信输入。每个输入及产物最多 16 MiB，累计输入最多 32 MiB。仅处理明确列出的文件，不扫描其他目录。路径相对已授权项目。

- 快照包含 files 中最多 199 个文件，baseline 指向此前的快照 ZIP。恢复会校验内容并输出副本。增量包只包含新增及修改文件。缺失仅代表本次没有选中，不会删除。
- 行列、页码和图形编号从 1 开始。颜色用 #RRGGBB。Word 目录域需在编辑器中更新。Excel 数据转换输出静态表，不计算公式。PPT 合并及复制以文本为主。
- PDF 功能依赖 PyMuPDF。redact 只处理匹配的可搜索文字，仍需人工检查图片、隐藏信息及元数据。OCR 需要本地 RapidOCR，表格及票据仅作候选识别。PDF 搜索层按单页生成。
- Visio 读取首页，编辑和导出仅适用于本工具创建的简单矩形及连线图。nodes 按顺序编号，edges 是起点和终点编号对。tasks 使用 label、start、duration，时间单位为天。Mermaid 输出源码。`visio.create_flow` 接受 lanes/nodes/edges，节点 kind 支持 start、end、task、decision，边可带 label；它生成可编辑的泳道、判断节点和分支标签。`visio.flow_read` 可以读回同一份结构化 flow，`visio.flow_validate` 检查节点、泳道、连线和判断条件；结构化 flow 的导出保留泳道和边标签。旧版 add_shape/connect/layout 只适用于简单图，遇到结构化文件会拒绝编辑以避免丢失泳道。Windows 上安装 Microsoft Visio 时，`visio.create_native_flow` 会优先生成原生泳道容器、动态连接线和自动布线；`visio.create_native_flow_pages` 支持多页，`visio.flow_patch` 支持按节点/边增量修改，`visio.page_add` / `visio.page_delete` / `visio.page_rename` / `visio.page_reorder` / `visio.page_duplicate` 支持原生多页的增删、改名、排序和复制；节点/连线/泳道的常见原子编辑（`visio.node_delete`、`visio.edge_delete`、`visio.node_rename`、`visio.lane_*`）会复用增量修改逻辑并重新生成文件。`visio.export_pdf` / `visio.export_png` / `visio.export_svg` / `visio.export_json` / `visio.export_mermaid` / `visio.render` 支持分页导出、DPI、预览和结构反导；`visio.import_json` / `visio.import_csv` / `visio.import_mermaid` / `visio.import_bpmn` 支持从常用格式导入基础流程结构；`visio.check_flow` / `visio.check_lanes` / `visio.check_links` / `visio.flow_diff` 提供结构、泳道、连接和版本差异分析；`visio.flow_extract` / `visio.flow_extract_subflow` / `visio.flow_merge` 支持按泳道、子流程提取和结构合并；`visio.shape_data_get` / `visio.shape_data_set` 读写结构化 flow 中 nodes[].data 的节点自定义属性；`visio.set_alt_text` 读写节点/连线 alt 和 lane_alt；`visio.add_comment` / `visio.add_link` 当前把批注和链接保存在 flow 的 comments/links 元数据中，`visio.inspect` 和 `visio.audit` 会读取这些元数据。`visio.check_contrast` 基于 VSDX 形状的 FillForegnd 和文字颜色计算对比度，`visio.check_reading_order` 比较节点存储顺序与空间阅读顺序。对原生 VSDX，`visio.add_comment` / `visio.add_link` 会同时写入 Visio 原生批注和超链接；`visio.add_page_link` 用页名写入跨页超链接。`visio.layer_*` 写入 Visio 图层，`visio.stencil_list` / `visio.master_list` / `visio.master_use` 和 `visio.template_list` / `visio.template_use` 读取或使用本机 Visio Content 中的 Stencil、Master 和模板。`visio.connector_route` 设置原生连接线的正交、直线或曲线外观，`visio.connector_waypoints` 为逐条连线写入手工路径点，`visio.connector_glue` 重新吸附连接线；`visio.page_fit` 按内容调整页面尺寸，`visio.set_page` 设置纸张、方向、页边距、文档页眉页脚和背景色，`visio.apply_theme` 统一节点和连线配色、字体与字号，`visio.add_title` / `visio.add_legend` 添加标题和图例。对原生 VSDX 执行流程级再生成（如 `visio.flow_patch`、`visio.node_style`、`visio.node_move`）时，会尽量保留页面设置、页眉页脚、主题/形状样式、标题、图例、背景、路由、图层、原生批注和超链接；flow 中显式设置的节点/连线样式字段优先于原生样式。手工路径点保存在 flow 的连线 waypoints 中，当前由原生 Visio 生成器绘制。原生文件会附带 `prism/flow.json` 语义部件和 alt 文本，供回读、校验和无障碍检查。
- Visio 导入格式：JSON 可直接传 flow 对象或 `{"pages":[...]}`；CSV 使用 `type,lane,id,text,kind,from,to,label` 表头，节点行填写 id/text/lane，连线行填写 from/to，`type` 可省略；Mermaid 解析 `flowchart/graph`、`subgraph` 泳道和 `-->`/`-.->`/`==>` 边；BPMN 解析 laneSet、流程节点和 sequenceFlow。Node kind 映射为 start/end/task/decision，无法确定时按 task 处理。
- 格式转换仅保留基础结构，HTML 不加载外部资源，RTF、ODT 和 EPUB 输出以文字为主。图片去背景针对纯色，像素化仅为视觉效果。

| 工具 | 功能 | 参数 | 输出 |
|---|---|---|---|
| `file.snapshot` | ZIP快照含校验清单 | files | 产物 |
| `file.restore` | 从快照校验并恢复为ZIP副本 | path | 产物 |
| `file.incremental` | 对比快照生成增量备份包 | files baseline | 产物 |
| `file.sync_plan` | 预览相对快照新增变更及缺失项 | files baseline | 只读 |
| `file.tree` | 按指定路径生成目录树 | files | 只读 |
| `file.manifest` | 导出SHA256交付清单 | files | 产物 |
| `file.replace_batch` | 批量替换UTF8文本并打包 | files old new | 产物 |
| `file.find_large` | 按大小阈值筛选文件 | files threshold | 只读 |
| `file.find_empty` | 筛选空文件 | files | 只读 |
| `file.sequence` | 批量编号打包 | files prefix | 产物 |
| `file.flatten` | 扁平化目录并打包 | files | 产物 |
| `file.concat_text` | 拼接UTF8文本带来源标题 | files | 产物 |
| `pdf.bookmarks` | 读取PDF书签 | path | 只读 |
| `pdf.set_bookmarks` | 按页标题重建PDF书签 | path labels | 产物 |
| `pdf.annotations` | 列出PDF批注 | path | 只读 |
| `pdf.annotate` | 添加文字批注 | path page x y text | 产物 |
| `pdf.fields` | 读取PDF表单字段 | path | 只读 |
| `pdf.fill` | 填写PDF文本表单 | path replacements | 产物 |
| `pdf.redact` | 精确匹配并移除PDF可搜索文字 | path old | 产物 |
| `pdf.highlight` | 高亮匹配的PDF文字 | path old | 产物 |
| `pdf.split` | 按页拆分为ZIP | path | 产物 |
| `pdf.searchable` | 单页扫描件重建可搜索PDF | path page | 产物 |
| `word.toc` | 生成Word目录域 | path | 产物 |
| `word.style` | 设置正文默认字体字号 | path family points | 产物 |
| `word.page_break` | 追加分页及段落 | path text | 产物 |
| `word.comment` | 给匹配段落添加批注 | path old text | 产物 |
| `word.comments` | 读取Word批注 | path | 只读 |
| `word.mail_merge` | 按记录批量套打Word文档 | path records | 产物 |
| `word.margins` | 设置页边距毫米 | path margin | 产物 |
| `word.landscape` | 横向页面布局 | path | 产物 |
| `word.page_numbers` | 页脚追加页码域 | path | 产物 |
| `word.links` | 提取正文超链接 | path | 只读 |
| `word.table_csv` | 导出指定表格CSV | path index | 产物 |
| `word.statistics` | 统计字数段落和表格 | path | 只读 |
| `excel.pivot` | 生成交叉汇总表数值求和 | path sheet column series metric | 产物 |
| `excel.groupby` | 按列分组求和 | path sheet column series | 产物 |
| `excel.join` | 按同名列左连接两个工作表 | path sheet other column | 产物 |
| `excel.lookup` | 精确查找并返回匹配行 | path sheet column old | 只读 |
| `excel.deduplicate` | 按列去重保留首行 | path sheet column | 产物 |
| `excel.conditional_format` | 高亮大于阈值的数值 | path sheet column cutoff | 产物 |
| `excel.split` | 按列分组拆分工作簿ZIP | path sheet column | 产物 |
| `excel.compare` | 对比两份工作簿同名表 | paths sheet | 只读 |
| `excel.clean` | 清理单元格首尾空白和空行 | path sheet | 产物 |
| `excel.dashboard` | 汇总统计与柱状图 | path sheet column series | 产物 |
| `excel.protect` | 启用工作表防误编辑保护 | path sheet | 产物 |
| `excel.transpose` | 转置工作表 | path sheet | 产物 |
| `excel.profile` | 统计列空值与数值范围 | path sheet | 只读 |
| `excel.sort` | 按指定列升序排列 | path sheet column | 产物 |
| `excel.hide` | 隐藏指定列 | path sheet column | 产物 |
| `excel.print` | 设置横向单页宽打印 | path sheet | 产物 |
| `ppt.masters` | 列出母版和布局 | path | 只读 |
| `ppt.palette` | 统一标题和正文配色 | path color | 产物 |
| `ppt.align` | 整页形状左对齐 | path page | 产物 |
| `ppt.chart` | 追加柱状图幻灯片 | path title labels amounts | 产物 |
| `ppt.merge` | 合并多份演示的文本内容为新幻灯片 | paths | 产物 |
| `ppt.duplicate` | 复制指定页文字和位置 | path page | 产物 |
| `ppt.delete` | 删除指定幻灯片 | path page | 产物 |
| `ppt.reorder` | 按完整页序重排幻灯片 | path pages | 产物 |
| `ppt.background` | 设置页面背景色 | path page color | 产物 |
| `ppt.numbers` | 追加幻灯片页码 | path | 产物 |
| `ppt.textbox` | 添加指定位置文本框毫米 | path page x y width height text | 产物 |
| `ppt.notes_export` | 导出全部备注为文本 | path | 产物 |
| `visio.create` | 生成基础可编辑VSDX流程图 | steps | 产物 |
| `visio.create_flow` | 按泳道、节点和连线生成可编辑VSDX流程图 | flow | 产物 |
| `visio.create_native_flow` | 用 Visio 原生泳道容器和动态连接线生成VSDX | flow | 产物 |
| `visio.create_native_flow_pages` | 生成多页 Visio 原生泳道流程图 | flow_pages | 产物 |
| `visio.flow_patch` | 增量修改VSDX中的结构化流程图 | path patch | 产物 |
| `visio.node_delete` | 删除流程节点及其关联连线 | path node | 产物 |
| `visio.edge_delete` | 删除流程连线 | path edge | 产物 |
| `visio.node_rename` | 修改节点文字 | path node text | 产物 |
| `visio.lane_add` | 追加泳道 | path lane_name | 产物 |
| `visio.lane_remove` | 删除指定泳道（泳道内不能有节点） | path index | 产物 |
| `visio.lane_rename` | 重命名泳道 | path index lane_name | 产物 |
| `visio.lane_reorder` | 调整泳道顺序 | path order | 产物 |
| `visio.page_add` | 向原生VSDX追加一页 | path flow | 产物 |
| `visio.page_delete` | 删除原生VSDX中的一页 | path page | 产物 |
| `visio.page_rename` | 重命名原生VSDX页面 | path page page_name | 产物 |
| `visio.page_reorder` | 调整原生VSDX页面顺序 | path order | 产物 |
| `visio.page_duplicate` | 复制原生VSDX页面 | path page | 产物 |
| `visio.flow_read` | 读取VSDX中的结构化流程图 | path | 只读 |
| `visio.flow_validate` | 校验VSDX流程图结构和语义 | path | 只读 |
| `visio.check_overlap` | 检查VSDX节点重叠和页面越界 | path | 只读 |
| `visio.inspect` | 读取页面、形状、连接、形状数据和超链接 | path | 只读 |
| `visio.shape_data_get` | 读取节点自定义属性 | path node | 只读 |
| `visio.shape_data_set` | 设置节点自定义属性 | path node data | 产物 |
| `visio.set_alt_text` | 设置节点、连线或泳道的 alt text | path alt_items | 产物 |
| `visio.check_contrast` | 检查节点文字与背景对比度 | path | 只读 |
| `visio.check_reading_order` | 检查节点阅读顺序 | path | 只读 |
| `visio.add_comment` | 添加流程批注 | path annotations | 产物 |
| `visio.add_link` | 添加流程超链接 | path links | 产物 |
| `visio.add_page_link` | 添加跨页超链接 | path page node to_page text | 产物 |
| `visio.audit` | 输出无障碍、结构、连接和页面设置报告 | path | 只读 |
| `visio.layer_list` | 列出页面图层 | path | 只读 |
| `visio.layer_add` | 新增图层 | path name | 产物 |
| `visio.layer_assign` | 将形状分配到图层 | path name targets | 产物 |
| `visio.layer_delete` | 删除图层 | path name | 产物 |
| `visio.stencil_list` | 列出可用原生Stencil | query | 只读 |
| `visio.master_list` | 列出Stencil或文档中的Master | stencil | 只读 |
| `visio.master_use` | 用指定Master创建VSDX | stencil master | 产物 |
| `visio.template_list` | 列出可用Visio模板 | query | 只读 |
| `visio.template_use` | 用指定模板创建VSDX | template | 产物 |
| `visio.connector_route` | 设置连接线路由（正交/直线/曲线） | path route_style | 产物 |
| `visio.connector_waypoints` | 为逐条连线设置手工路径点 | path waypoints | 产物 |
| `visio.connector_glue` | 确保连接线粘附到节点 | path | 产物 |
| `visio.page_fit` | 按内容自动调整页面尺寸 | path | 产物 |
| `visio.apply_theme` | 应用原生主题配色和字体 | path theme family points | 产物 |
| `visio.set_page` | 设置页面纸张、方向、边距、页眉页脚和背景 | path paper orientation page_margin page_width page_height header footer background | 产物 |
| `visio.add_legend` | 按泳道或节点类型生成图例 | path page legend_mode | 产物 |
| `visio.add_title` | 添加页面标题 | path page text points | 产物 |
| `visio.check_flow` | 检查开始/结束、可达性和判断分支 | path | 只读 |
| `visio.check_lanes` | 检查泳道分配和跨泳道连线 | path | 只读 |
| `visio.check_links` | 检查悬空、重复和未吸附连接线 | path | 只读 |
| `visio.flow_diff` | 比较两个VSDX的流程结构差异 | path baseline | 只读 |
| `visio.flow_extract` | 提取指定泳道为新的VSDX | path index | 产物 |
| `visio.flow_extract_subflow` | 从指定节点提取可达子流程 | path node | 产物 |
| `visio.flow_merge` | 合并两个VSDX的流程结构 | path baseline | 产物 |
| `visio.read` | 读取VSDX首页形状 | path | 只读 |
| `visio.add_shape` | 向基础VSDX追加矩形 | path title | 产物 |
| `visio.connect` | 在基础VSDX中添加连线 | path source target | 产物 |
| `visio.layout` | 基础VSDX按网格重排 | path | 产物 |
| `visio.import_json` | 从JSON流程图生成VSDX | path | 产物 |
| `visio.import_csv` | 从CSV节点/连线表生成VSDX | path | 产物 |
| `visio.import_mermaid` | 从Mermaid流程图生成VSDX | path | 产物 |
| `visio.import_bpmn` | 从BPMN XML生成VSDX | path | 产物 |
| `visio.export` | 基础VSDX导出SVG | path | 产物 |
| `visio.export_pdf` | 按页导出VSDX为PDF（需要 Microsoft Visio） | path pages | 产物 |
| `visio.export_png` | 按页导出VSDX为PNG并可指定DPI（需要 Microsoft Visio） | path page dpi | 产物 |
| `visio.export_svg` | 按页导出SVG并保留边标签 | path page | 产物 |
| `visio.export_json` | 导出结构化flow为JSON | path | 产物 |
| `visio.export_mermaid` | 导出结构化flow为Mermaid | path | 产物 |
| `visio.render` | 生成预览图，Visio缺失时回退SVG | path page | 产物 |
| `diagram.uml` | 生成类图SVG | nodes edges | 产物 |
| `diagram.er` | 生成实体关系图SVG | nodes edges | 产物 |
| `diagram.swimlane` | 生成泳道图SVG | nodes edges | 产物 |
| `diagram.organization` | 生成组织架构图SVG | nodes edges | 产物 |
| `diagram.gantt` | 生成甘特图SVG | tasks | 产物 |
| `diagram.network` | 生成网络拓扑SVG | nodes edges | 产物 |
| `diagram.architecture` | 生成架构分层SVG | nodes edges | 产物 |
| `diagram.mermaid` | 导出Mermaid流程图源码 | nodes edges | 产物 |
| `convert.markdown_html` | 基础Markdown转HTML | path | 产物 |
| `convert.html_text` | HTML提取纯文本 | path | 产物 |
| `convert.html_word` | HTML正文转Word | path | 产物 |
| `convert.word_html` | Word正文与表格转HTML | path | 产物 |
| `convert.text_epub` | UTF8文本转EPUB | path title | 产物 |
| `convert.epub_text` | 按阅读顺序从EPUB提取文本 | path | 产物 |
| `convert.text_odt` | UTF8文本转ODT | path | 产物 |
| `convert.odt_text` | ODT段落转纯文本 | path | 产物 |
| `convert.text_rtf` | UTF8文本转RTF | path | 产物 |
| `convert.excel_html` | 工作表转HTML表格 | path sheet | 产物 |
| `convert.csv_excel` | UTF8CSV转Excel | path | 产物 |
| `convert.ppt_html` | PPT文本转HTML | path | 产物 |
| `ocr.layout` | OCR文字块及坐标 | path | 只读 |
| `ocr.invoice` | 票据号码日期金额候选 | path | 只读 |
| `ocr.contact` | 名片邮箱电话候选 | path | 只读 |
| `ocr.table` | OCR按行重建表格Excel | path | 产物 |
| `ocr.batch` | 批量图片识别导出文本 | paths | 产物 |
| `ocr.json` | 导出文字位置及置信度JSON | path | 产物 |
| `ocr.low_confidence` | 筛选低置信度识别块 | path confidence | 只读 |
| `ocr.search` | 查找文字并返回位置 | path old | 只读 |
| `ocr.overlay` | 绘制OCR区域预览 | path | 产物 |
| `ocr.markdown` | 按行导出识别文本Markdown | path | 产物 |
| `image.remove_background` | 按颜色容差去除纯色背景 | path color tolerance | 产物 |
| `image.trim` | 自动裁掉同色边缘 | path | 产物 |
| `image.pad` | 居中扩展画布 | path width height color | 产物 |
| `image.exif` | 查看基础EXIF信息 | path | 只读 |
| `image.strip` | 去除元数据导出PNG | path | 产物 |
| `image.batch_resize` | 批量等比缩放输出ZIP | paths width height | 产物 |
| `image.grayscale` | 转灰度图 | path | 产物 |
| `image.blur` | 高斯模糊 | path radius | 产物 |
| `image.sharpen` | 锐化图片 | path | 产物 |
| `image.pixelate` | 指定区域像素化 | path x y width height | 产物 |
| `image.palette` | 提取主色板 | path | 只读 |
| `image.difference` | 生成两图差异图 | paths | 产物 |
| `image.icon` | 输出多尺寸ICO | path | 产物 |
| `image.print_sheet` | A4多图打印排版PDF | paths column | 产物 |
