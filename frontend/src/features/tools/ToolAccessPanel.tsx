import {useState} from "react";
import {App, AutoComplete, Button, Empty, Inline, Input, Select, Table, Tag, Tooltip} from "@prism/ui";
import type {TableColumnsType} from "@prism/ui";
import {RefreshCw, Search} from "lucide-react";
import {api} from "../../api";
import {usePreferences} from "../../preferences/Preferences";
import type {Agent, AgentTool} from "../../types";

const projectFiles = [
  "code.symbols",
  "code.definition",
  "code.references",
  "code.syntax_check",
  "local_directory.list",
  "local_directory.read",
  "local_directory.read_many",
  "local_directory.stat",
  "local_directory.glob",
  "local_directory.grep",
  "local_directory.edit",
  "local_directory.modify",
  "local_directory.create",
  "local_directory.mkdir",
  "local_directory.move",
];
const projectInfo = [
  "shell.capabilities",
  "shell.which",
  "shell.environment",
  "shell.project.detect",
  "shell.scripts",
];
const backgroundTasks = [
  "shell.task.start",
  "shell.task.list",
  "shell.task.status",
  "shell.task.output",
  "shell.task.wait",
  "shell.task.cancel",
];
const kitTools = {
  website: [
    ...projectFiles,
    "browser.navigate",
    "browser.dom_tree",
    "browser.capture_layout",
    "browser.screenshot",
    "browser.set_viewport",
    "browser.inspect_assets",
    "browser.compare_screenshots",
    "browser.wait_for_stable",
    "browser.network_summary",
    "browser.console_logs",
    "browser.failed_requests",
    "browser.slow_requests",
    "workspace.preview.bundle",
    "workspace.preview.start",
    "workspace.preview.status",
    "workspace.preview.stop",
    "workspace.preview.diagnose",
    "workspace.preview_refresh",
    "workspace.compare_layout",
    "workspace.check_responsive",
    "workspace.check_accessibility",
    "workspace.trace_style",
    "workspace.verify_links",
    "workspace.export_zip",
  ],
  files: projectFiles,
  fileChecks: ["file.checksum", "file.compare", "file.duplicates"],
  pageAudit: [
    "browser.tabs",
    "browser.page_info",
    "browser.headings",
    "browser.landmarks",
    "browser.forms",
    "browser.labels",
    "browser.buttons",
    "browser.links",
    "browser.downloads",
    "browser.tables",
    "browser.images",
    "browser.alt_missing",
    "browser.focus_order",
    "browser.active_element",
    "browser.dialogs",
    "browser.frames",
    "browser.media",
    "browser.scroll_areas",
    "browser.performance",
    "browser.resources",
  ],
  designAudit: [
    "browser.web_colors",
    "browser.web_fonts",
    "browser.web_spacing",
    "browser.web_radii",
    "browser.web_shadows",
    "browser.web_tokens",
    "browser.web_breakpoints",
    "browser.web_overflow",
    "browser.web_sticky",
    "browser.web_grids",
    "browser.web_flex",
    "browser.web_typography",
    "browser.web_contrast",
    "browser.web_targets",
    "browser.web_fragments",
    "browser.web_metadata",
    "browser.web_outline",
    "browser.web_viewport",
  ],
  nativeWindow: [
    "desktop.window_info",
    "desktop.controls",
    "desktop.find_control",
    "desktop.wait_control",
    "desktop.focus",
    "desktop.move",
    "desktop.resize",
    "desktop.minimize",
    "desktop.maximize",
    "desktop.restore",
    "desktop.center",
    "desktop.tile",
    "desktop.dpi",
  ],
  uiReview: [
    "desktop.changed_region",
    "desktop.sample_color",
    "desktop.contrast",
    "desktop.locate_color",
    "desktop.scale_point",
    "desktop.monitor_map",
    "desktop.hit_test",
    "desktop.overlap",
    "desktop.tab_sequence",
    "desktop.accessibility",
    "desktop.ui_diff",
    "desktop.ui_tree",
  ],
  buildReports: [
    "shell.log_tail",
    "shell.log_errors",
    "shell.log_levels",
    "shell.log_search",
    "shell.log_timeline",
    "shell.log_repeat",
    "shell.tracebacks",
    "shell.junit",
    "shell.coverage_report",
    "shell.npm_dependencies",
    "shell.npm_engines",
    "shell.npm_workspaces",
    "shell.lock_versions",
    "shell.python_requirements",
    "shell.python_project",
    "shell.cargo_manifest",
    "shell.env_names",
    "shell.path_tools",
  ],
  sourceReview: [
    "code.imports",
    "code.call_graph",
    "code.complexity",
    "code.docstrings",
    "code.signatures",
    "code.inheritance",
    "code.decorators",
    "code.exceptions",
    "code.async_points",
    "code.unused_imports",
    "code.long_functions",
    "code.duplicates",
    "code.module_graph",
    "code.cycles",
    "code.impact",
    "code.tests",
    "code.assertions",
    "code.todos",
    "code.metrics",
    "code.outline",
    "code.ast",
    "code.json_format",
    "code.toml_check",
    "code.patch_summary",
    "code.whitespace",
  ],
  gitReview: [
    "git.current",
    "git.head_id",
    "git.parents",
    "git.merge_base",
    "git.divergence",
    "git.range_log",
    "git.range_stats",
    "git.range_files",
    "git.renames",
    "git.directory_stats",
    "git.contributors",
    "git.merges",
    "git.roots",
    "git.recent_branches",
    "git.contains",
    "git.tag_points",
    "git.file_history",
    "git.index_modes",
  ],
  sqliteReview: [
    "database.views",
    "database.triggers",
    "database.index_inventory",
    "database.encoding",
    "database.integrity",
    "database.fk_check",
    "database.relationships",
    "database.primary_key",
    "database.defaults",
    "database.generated",
    "database.unique_keys",
    "database.null_counts",
    "database.distinct_count",
    "database.frequencies",
    "database.duplicates",
    "database.range",
    "database.numeric",
    "database.types",
    "database.lengths",
    "database.blank",
    "database.top",
    "database.bottom",
    "database.histogram",
    "database.group_sum",
    "database.search",
  ],
  websiteReview: [
    "site.snapshot",
    "site.layout",
    "site.design_tokens",
    "site.responsive",
    "site.visual_diff",
    "site.layout_diff",
    "site.diff_image",
    "site.regression",
    "site.report",
    "site.repair_plan",
    "site.repair_verify",
    "site.delivery_check",
    "site.seo_check",
    "site.accessibility",
    "site.assets",
  ],
  workflowReview: [
    "workflow.validate",
    "workflow.plan",
    "workflow.requirements",
    "workflow.lint",
    "workflow.diff",
    "workflow.diagram",
    "workflow.normalize",
  ],
  apiLab: [
    "api.mock_start",
    "api.mock_status",
    "api.mock_stop",
    "api.mock_history",
    "api.mock_routes",
    "api.request",
    "api.assert_response",
    "api.test_suite",
    "api.test_report",
    "api.example_gaps",
    "api.example_check",
    "api.test_template",
  ],
  contractReview: [
    "api.summary",
    "api.operations",
    "api.tags",
    "api.parameters",
    "api.request_types",
    "api.responses",
    "api.deprecated",
    "api.operation_ids",
    "api.path_params",
    "api.local_refs",
    "api.models",
    "api.required",
    "api.enums",
    "api.examples",
    "api.diff",
    "api.mock",
    "api.markdown",
    "api.validate",
    "api.json_diff",
    "api.infer",
  ],
  filePro: [
    "file.snapshot",
    "file.restore",
    "file.incremental",
    "file.sync_plan",
    "file.tree",
    "file.manifest",
    "file.replace_batch",
    "file.find_large",
    "file.find_empty",
    "file.sequence",
    "file.flatten",
    "file.concat_text",
  ],
  pdfPro: [
    "pdf.bookmarks",
    "pdf.set_bookmarks",
    "pdf.annotations",
    "pdf.annotate",
    "pdf.fields",
    "pdf.fill",
    "pdf.redact",
    "pdf.highlight",
    "pdf.split",
    "pdf.searchable",
  ],
  wordPro: [
    "word.toc",
    "word.style",
    "word.page_break",
    "word.comment",
    "word.comments",
    "word.mail_merge",
    "word.margins",
    "word.landscape",
    "word.page_numbers",
    "word.links",
    "word.table_csv",
    "word.statistics",
  ],
  excelPro: [
    "excel.pivot",
    "excel.groupby",
    "excel.join",
    "excel.lookup",
    "excel.deduplicate",
    "excel.conditional_format",
    "excel.split",
    "excel.compare",
    "excel.clean",
    "excel.dashboard",
    "excel.protect",
    "excel.transpose",
    "excel.profile",
    "excel.sort",
    "excel.hide",
    "excel.print",
  ],
  pptPro: [
    "ppt.masters",
    "ppt.palette",
    "ppt.align",
    "ppt.chart",
    "ppt.merge",
    "ppt.duplicate",
    "ppt.delete",
    "ppt.reorder",
    "ppt.background",
    "ppt.numbers",
    "ppt.textbox",
    "ppt.notes_export",
  ],
  visioPro: [
    "visio.create",
    "visio.read",
    "visio.add_shape",
    "visio.connect",
    "visio.layout",
    "visio.export",
  ],
  diagramPro: [
    "diagram.uml",
    "diagram.er",
    "diagram.swimlane",
    "diagram.organization",
    "diagram.gantt",
    "diagram.network",
    "diagram.architecture",
    "diagram.mermaid",
  ],
  convertPro: [
    "convert.markdown_html",
    "convert.html_text",
    "convert.html_word",
    "convert.word_html",
    "convert.text_epub",
    "convert.epub_text",
    "convert.text_odt",
    "convert.odt_text",
    "convert.text_rtf",
    "convert.excel_html",
    "convert.csv_excel",
    "convert.ppt_html",
  ],
  ocrPro: [
    "ocr.layout",
    "ocr.invoice",
    "ocr.contact",
    "ocr.table",
    "ocr.batch",
    "ocr.json",
    "ocr.low_confidence",
    "ocr.search",
    "ocr.overlay",
    "ocr.markdown",
  ],
  imagePro: [
    "image.remove_background",
    "image.trim",
    "image.pad",
    "image.exif",
    "image.strip",
    "image.batch_resize",
    "image.grayscale",
    "image.blur",
    "image.sharpen",
    "image.pixelate",
    "image.palette",
    "image.difference",
    "image.icon",
    "image.print_sheet",
  ],
  filePlus: [
    "file.inventory",
    "file.rename_batch",
    "file.classify",
    "file.split",
    "file.merge",
    "file.transcode",
    "file.text_diff",
  ],
  pdfPlus: [
    "pdf.render",
    "pdf.ocr",
    "pdf.tables",
    "pdf.watermark",
    "pdf.number",
    "pdf.compress",
    "pdf.delete_pages",
  ],
  wordPlus: ["word.template", "word.headings", "word.header_footer", "word.picture", "word.compare"],
  excelPlus: [
    "excel.freeze",
    "excel.filter",
    "excel.style",
    "excel.chart",
    "excel.validation",
    "excel.formulas",
    "excel.stack",
  ],
  pptPlus: ["ppt.set_notes", "ppt.picture", "ppt.table", "ppt.template", "ppt.outline"],
  convertPlus: [
    "convert.office_pdf",
    "convert.word_markdown",
    "convert.markdown_word",
    "convert.ppt_markdown",
    "convert.pdf_text",
  ],
  imagePlus: [
    "image.watermark",
    "image.contact_sheet",
    "image.compress",
    "image.enhance",
    "image.flip",
    "image.ocr",
  ],
  videoPlus: ["video.concat", "video.speed", "video.transcode", "video.audio", "video.crop", "video.rotate"],
  audioPlus: [
    "audio.info",
    "audio.convert",
    "audio.trim",
    "audio.concat",
    "audio.volume",
    "audio.normalize",
    "audio.denoise",
  ],
  diagramPlus: ["diagram.flow", "diagram.sequence", "diagram.mindmap", "diagram.drawio"],
  mailPlus: ["mail.read", "mail.attachments", "mail.export_attachments", "mail.draft"],
  calendarPlus: ["calendar.read", "calendar.create", "calendar.conflicts", "calendar.merge"],
  tables: [
    "data.inspect",
    "data.convert",
    "data.merge",
    "data.deduplicate",
    "data.select",
    "data.filter",
    "data.sort",
  ],
  git: [
    "git.status",
    "git.log",
    "git.diff",
    "git.show",
    "git.branches",
    "git.tags",
    "git.tracked_files",
    "git.staged_files",
    "git.conflicts",
    "git.untracked_files",
    "git.deleted_files",
    "git.changed_files",
  ],
  python: [
    "shell.environment",
    "shell.which",
    "shell.project.detect",
    "shell.python.test",
    "shell.python.coverage",
    "shell.python.last_failed",
    "shell.python.lint_stats",
    "shell.python.deps_check",
    "shell.python.fmt_check",
    "shell.python.collect",
    "shell.python.packages",
    "shell.python.slow_tests",
    "shell.python.pytest",
    "shell.python.build",
    "shell.python.lint",
    "shell.python.typecheck",
  ],
  java: [
    "shell.environment",
    "shell.which",
    "shell.project.detect",
    "shell.maven.validate",
    "shell.maven.compile",
    "shell.maven.test",
    "shell.maven.package",
    "shell.maven.verify",
    "shell.gradle.classes",
    "shell.gradle.test",
    "shell.gradle.build",
    "shell.gradle.tasks",
    "shell.gradle.dependencies",
  ],
  go: [
    "shell.environment",
    "shell.which",
    "shell.project.detect",
    "shell.go.build",
    "shell.go.test",
    "shell.go.modules",
    "shell.go.verify",
    "shell.go.collect",
    "shell.go.benchmark",
    "shell.go.coverage",
    "shell.go.vet",
    "shell.go.packages",
  ],
  rust: [
    "shell.environment",
    "shell.which",
    "shell.project.detect",
    "shell.rust.check",
    "shell.rust.tree",
    "shell.rust.duplicates",
    "shell.rust.all_targets",
    "shell.rust.doc",
    "shell.rust.doctest",
    "shell.rust.build",
    "shell.rust.test",
    "shell.rust.release",
    "shell.rust.features",
    "shell.rust.collect",
    "shell.rust.clippy",
    "shell.rust.fmt_check",
  ],
  pdf: ["pdf.info", "pdf.text", "pdf.select", "pdf.merge", "pdf.rotate", "pdf.images"],
  word: [
    "word.info",
    "word.read",
    "word.tables",
    "word.create",
    "word.append",
    "word.replace",
    "word.add_table",
  ],
  excel: [
    "excel.sheets",
    "excel.read",
    "excel.create",
    "excel.write",
    "excel.add_sheet",
    "excel.csv",
    "excel.summary",
  ],
  ppt: ["ppt.info", "ppt.read", "ppt.notes", "ppt.create", "ppt.append", "ppt.replace"],
  image: ["image.info", "image.resize", "image.crop", "image.rotate", "image.convert", "image.join"],
  archive7z: [
    "archive7z.create",
    "archive7z.list",
    "archive7z.read_text",
    "archive7z.verify",
    "archive7z.extract",
  ],
  rar: ["rar.list", "rar.read_text", "rar.verify", "rar.extract"],
  zip_aes: ["zip_aes.create", "zip_aes.list", "zip_aes.read_text", "zip_aes.verify", "zip_aes.extract"],
  tar: [
    "tar.create",
    "tar.list",
    "tar.read_text",
    "tar.extract",
    "tar.to_zip",
    "zip.to_tar",
    "gzip.compress",
    "gzip.decompress",
    "gzip.verify",
  ],
  zip: ["zip.list", "zip.verify", "zip.read_text", "zip.create", "zip.extract", "zip.add", "zip.remove"],
  video: ["video.info", "video.frame", "video.trim", "video.resize", "video.mute", "video.gif"],
  sqlite: [
    "database.tables",
    "database.schema",
    "database.indexes",
    "database.count",
    "database.storage",
    "database.quick_check",
    "database.foreign_keys",
    "database.query",
    "database.explain",
  ],
  development: [
    ...projectInfo,
    "shell.install",
    "shell.build",
    "shell.port.allocate",
    "shell.dev.start",
    "shell.dev.restart",
    "shell.dev.health",
    "shell.dev.diagnose",
    ...backgroundTasks,
    "shell.dev.logs",
    "shell.dev.status",
    "shell.dev.stop",
  ],
  checks: [...projectInfo, ...backgroundTasks, "shell.test", "shell.typecheck", "shell.lint"],
};

interface Props {
  agents: Agent[];
  agentId: string;
  onAgent: (id: string) => void;
  tools: AgentTool[];
  writable: boolean;
  busy: boolean;
  setBusy: (busy: boolean) => void;
  reload: (id: string) => Promise<AgentTool[] | undefined>;
  initialQuery: string;
}

function status(tool: AgentTool) {
  if (!tool.enabled) return "off";
  if (tool.policy_blocked) return "blocked";
  return tool.allowed ? "allow" : "deny";
}

function group(tool: AgentTool) {
  return tool.name.includes(".") ? tool.name.split(".")[0] : "";
}

const businessGroups = {
  artifacts: "files",
  workspace: "files",
  office: "office",
  archives: "archives",
  media: "media",
  browser: "web",
  web: "web",
  execution: "dev",
  git: "dev",
  data: "data",
  drawing: "drawing",
  communication: "communication",
  agents: "agents",
  automation: "agents",
  knowledge: "knowledge",
  skills: "extensions",
  integrations: "extensions",
  general: "other",
} as const;

function categoryOf(row: AgentTool) {
  if (row.category && Object.hasOwn(businessGroups, row.category))
    return businessGroups[row.category as keyof typeof businessGroups];
  if (row.execution_type === "plugin" || row.execution_type === "mcp") return "extensions";
  if (row.name === "workspace.export_zip") return "archives";
  if (
    row.name.startsWith("workspace.preview.") ||
    row.name.startsWith("workspace.check_") ||
    row.name.startsWith("workspace.compare_")
  )
    return "web";
  const prefix = row.name.split(/[._]/)[0];
  if (["local", "workspace", "artifact", "file", "send"].includes(prefix)) return "files";
  if (["pdf", "word", "excel", "ppt", "office"].includes(prefix)) return "office";
  if (["zip", "tar", "rar", "archive7z", "gzip"].includes(prefix)) return "archives";
  if (["media", "video", "audio", "image", "voice"].includes(prefix)) return "media";
  if (["browser", "web", "http"].includes(prefix)) return "web";
  if (["code", "shell", "git"].includes(prefix)) return "dev";
  if (["data", "database", "csv", "json", "base64", "chart"].includes(prefix)) return "data";
  if (["agent", "run", "cronjob", "spawn", "task", "write", "ask"].includes(prefix)) return "agents";
  if (["knowledge", "memory", "kb"].includes(prefix)) return "knowledge";
  return "other";
}

export function ToolAccessPanel({
  agents,
  agentId,
  onAgent,
  tools,
  writable,
  busy,
  setBusy,
  reload,
  initialQuery,
}: Props) {
  const {t} = usePreferences();
  const {message} = App.useApp();
  const [agentQuery, setAgentQuery] = useState<string>();
  const options = agents.map((agent) => ({
    id: agent.id,
    value: agents.some((other) => other.id !== agent.id && other.name === agent.name)
      ? t("{0}（{1}）", agent.name, agent.id)
      : agent.name,
  }));
  const activeName = options.find((option) => option.id === agentId)?.value ?? "";
  const agentSearch = agentQuery?.trim().toLowerCase();
  const [query, search] = useState(initialQuery);
  const [filter, select] = useState("all");
  const [family, choose] = useState("*");
  const [category, browse] = useState("all");
  const [mode, setMode] = useState("all");
  const categories = {
    all: t("全部分类"),
    files: t("文件与目录"),
    office: t("文档与表格"),
    archives: t("压缩与解压"),
    media: t("图片与音视频"),
    web: t("网页与浏览器"),
    dev: t("软件开发"),
    data: t("数据与数据库"),
    drawing: t("绘图"),
    communication: t("邮件与日历"),
    agents: t("智能体与任务"),
    knowledge: t("知识与记忆"),
    extensions: t("外部扩展"),
    other: t("通用与其他"),
  };
  const [kit, setKit] = useState<keyof typeof kitTools>();
  const fileWarning = t("读取授权目录内的文件，编辑结果保存为新产物，不覆盖原文件。");
  const executionWarning = t("项目脚本可访问目录外文件和网络，每次执行仍需审批。");
  const kits = {
    website: [t("网站复刻"), t("会浏览网站、修改项目文件并启动静态预览。")],
    files: [t("项目文件编辑"), t("可创建、移动和修改授权目录内的文件。")],
    fileChecks: [t("文件核对"), t("只读比对文件内容、计算校验值并查找重复文件。")],
    tables: [t("表格数据处理"), fileWarning],
    filePlus: [t("文件批量整理"), fileWarning],
    filePro: [t("文件备份与比对"), fileWarning],
    pageAudit: [t("浏览器页面检查"), t("仅检查当前浏览器会话，不提交表单。")],
    designAudit: [t("网站设计审查"), t("仅检查当前浏览器会话，不提交表单。")],
    nativeWindow: [t("已绑定窗口操作"), t("需管理员绑定 Windows 窗口，每次操作都需要审批。")],
    uiReview: [t("桌面布局分析"), t("仅处理所选截图和控件清单。")],
    buildReports: [t("构建日志与环境"), t("读取项目日志和依赖清单，请先清理敏感内容。")],
    sourceReview: [t("源码静态分析"), t("静态分析所选源码，不运行项目。")],
    gitReview: [t("Git历史分析"), t("仅查询授权仓库的本地历史。")],
    sqliteReview: [t("SQLite数据分析"), t("只读分析授权目录中的 SQLite 副本。")],
    contractReview: [t("API契约检查"), t("离线分析 JSON 契约和样本，不发送请求。")],
    apiLab: [t("本地 API 测试"), t("仅连接本 Agent 的临时 Mock 服务。示例可能包含敏感信息，请先脱敏。")],
    websiteReview: [t("网站复刻与验收"), t("仅渲染授权目录内的静态页面，外部请求和页面脚本已禁用。")],
    workflowReview: [t("工作流分析"), t("只检查工作流定义，不执行其中的步骤。")],
    pdfPro: [t("PDF表单与标注"), fileWarning],
    wordPro: [t("Word排版与套打"), fileWarning],
    excelPro: [t("Excel分析与整理"), fileWarning],
    pptPro: [t("PPT布局与图表"), fileWarning],
    visioPro: [t("Visio基础绘图"), fileWarning],
    diagramPro: [t("结构图与甘特图"), fileWarning],
    convertPro: [t("电子书与网页转换"), fileWarning],
    ocrPro: [t("OCR结构化识别"), fileWarning],
    imagePro: [t("图片修整与排版"), fileWarning],
    pdfPlus: [t("PDF专业处理"), fileWarning],
    wordPlus: [t("Word高级编辑"), fileWarning],
    excelPlus: [t("Excel高级处理"), fileWarning],
    pptPlus: [t("PPT高级编辑"), fileWarning],
    convertPlus: [t("文档格式转换"), fileWarning],
    imagePlus: [t("图片专业处理"), fileWarning],
    videoPlus: [t("视频高级处理"), fileWarning],
    audioPlus: [t("音频编辑"), fileWarning],
    diagramPlus: [t("流程图与绘图"), fileWarning],
    mailPlus: [t("邮件文件"), fileWarning],
    calendarPlus: [t("日历文件"), fileWarning],
    git: [t("Git 只读"), t("可查看仓库状态、历史、差异、分支、标签和文件路径。")],
    python: [t("Python 开发"), executionWarning],
    rust: [t("Rust 开发"), executionWarning],
    go: [t("Go 开发"), executionWarning],
    pdf: [t("PDF 文档"), fileWarning],
    word: [t("Word 文档"), fileWarning],
    excel: [t("Excel 表格"), fileWarning],
    ppt: [t("PPT 演示"), fileWarning],
    image: [t("图片处理"), fileWarning],
    tar: [t("TAR 与 GZIP"), fileWarning],
    archive7z: [t("7z 归档"), fileWarning],
    rar: [t("RAR 读取"), fileWarning],
    zip_aes: [t("加密 ZIP"), fileWarning],
    zip: [t("ZIP 压缩包"), fileWarning],
    video: [t("视频处理"), fileWarning],
    java: [t("Java 开发"), executionWarning],
    sqlite: [t("SQLite 只读"), t("可查询授权目录内的数据库副本，查询结果可能包含敏感业务数据。")],
    development: [t("本机开发"), executionWarning],
    checks: [t("项目验证"), executionWarning],
  };
  const [selected, check] = useState<string[]>([]);
  const [issues, report] = useState<string[]>([]);
  const keyword = query.trim().toLowerCase();
  const catalog = kit
    ? tools.filter((row) => row.execution_type === "builtin" && kitTools[kit].includes(row.name))
    : tools.filter((row) => category === "all" || categoryOf(row) === category);
  const groups = Array.from(new Set(catalog.map(group))).sort();
  const missing = (row: AgentTool) => !!row.missing_dependencies?.length;
  const scope = catalog.filter(
    (row) =>
      (family === "*" || family === group(row)) &&
      (mode === "all" ||
        (mode === "read" && row.read_only === true) ||
        (mode === "write" && row.read_only === false) ||
        (mode === "approval" && row.requires_approval) ||
        (mode === "missing" && missing(row))) &&
      [
        row.name,
        row.description,
        row.execution_type,
        row.reason,
        categories[categoryOf(row)],
        ...(row.missing_dependencies ?? []),
      ].some((value) => value?.toLowerCase().includes(keyword)),
  );
  const counts = scope.reduce<Record<string, number>>((acc, row) => {
    const key = status(row);
    acc[key] = (acc[key] ?? 0) + 1;
    return acc;
  }, {});
  const visible = scope.filter((row) => filter === "all" || filter === status(row));
  const pending = visible.filter((row) => status(row) === "deny" && !missing(row));
  const readPending = pending.filter((row) => row.read_only === true);
  const selectable = visible.filter((row) =>
    row.allowed ? row.enabled && !row.policy_blocked : status(row) === "deny" && !missing(row),
  );
  const editable = (row: AgentTool) => row.enabled && !row.policy_blocked;
  const selectedRows = visible.filter((row) => selected.includes(row.name) && editable(row));
  const allow = selectedRows.filter((row) => !row.allowed);
  const deny = selectedRows.filter((row) => row.allowed);
  function clear() {
    setKit(undefined);
    browse("all");
    setMode("all");
    report([]);
    check([]);
    choose("*");
    search("");
    select("all");
  }
  async function apply(rows: AgentTool[], effect: "allow" | "deny") {
    if (busy || !agentId || !activeName || !writable || !rows.length) return;
    const names = rows.map((row) => row.name);
    setBusy(true);
    report([]);
    try {
      await api.changeToolAccess(agentId, names, effect);
      const latest = await reload(agentId);
      if (!latest) {
        message.warning(t("授权规则已保存，但刷新失败"));
        return;
      }
      const failed = names.filter(
        (name) =>
          !latest.some((item) => item.name === name && item.enabled && item.allowed === (effect === "allow")),
      );
      check([]);
      report(failed);
      if (failed.length) {
        message.warning(
          t("实际生效 {0}/{1} 项，请查看未生效原因", names.length - failed.length, names.length),
        );
      } else {
        message.success(
          effect === "allow" ? t("已允许 {0} 个工具", names.length) : t("已拒绝 {0} 个工具", names.length),
        );
      }
    } catch (error) {
      message.error(error instanceof Error ? error.message : t("授权规则保存失败"));
    } finally {
      setBusy(false);
    }
  }
  const columns: TableColumnsType<AgentTool> = [
    {
      title: t("工具"),
      key: "name",
      render: (_, row) => (
        <div className="access-name">
          <div>
            <b>{row.name}</b>{" "}
            {row.read_only !== undefined && <Tag>{row.read_only ? t("只读工具") : t("写入或执行")}</Tag>}
            {row.requires_approval && <Tag color="warning">{t("需审批")}</Tag>}
          </div>
          <Tooltip title={row.description}>
            <span className="muted">{row.description}</span>
          </Tooltip>
        </div>
      ),
    },
    {
      title: t("状态"),
      key: "status",
      width: 112,
      render: (_, row) =>
        !row.enabled ? (
          <Tag>{t("已停用")}</Tag>
        ) : row.policy_blocked ? (
          <Tag color="warning">{t("受限制")}</Tag>
        ) : row.allowed ? (
          <Tag color="success">{t("已放行")}</Tag>
        ) : (
          <Tag>{t("未放行")}</Tag>
        ),
    },
    {
      title: t("裁决原因"),
      key: "reason",
      render: (_, row) => (
        <div className="access-reason">
          {issues.includes(row.name) && <Tag color="warning">{t("未生效")}</Tag>}
          {missing(row) && (
            <div>
              <Tag color="warning">
                {t("缺少 {0}，安装后刷新检查。", row.missing_dependencies?.join(", ") ?? "")}
              </Tag>
            </div>
          )}
          {row.reason}
        </div>
      ),
    },
    {
      title: t("授权"),
      key: "action",
      align: "right",
      width: 105,
      render: (_, row) =>
        !writable || !editable(row) ? (
          <span className="muted">—</span>
        ) : (
          <Button
            size="small"
            disabled={busy}
            danger={row.allowed}
            aria-label={row.allowed ? t("拒绝使用 {0}", row.name) : t("允许使用 {0}", row.name)}
            onClick={() => void apply([row], row.allowed ? "deny" : "allow")}
          >
            {row.allowed ? t("拒绝") : t("允许")}
          </Button>
        ),
    },
  ];
  return (
    <section className="access-panel">
      <aside className="tool-center-nav">
        <b>{t("业务分类")}</b>
        {Object.entries(categories).map(([key, label]) => {
          const count = key === "all" ? tools.length : tools.filter((row) => categoryOf(row) === key).length;
          if (!count && key !== "all") return null;
          const active = !kit && category === key;
          return (
            <Button
              key={key}
              size="small"
              type={active ? "primary" : "default"}
              disabled={busy}
              aria-pressed={active}
              onClick={() => {
                clear();
                browse(key);
              }}
            >
              {label}
              <span>{count}</span>
            </Button>
          );
        })}
        <b>{t("工具包")}</b>
        {(Object.keys(kits) as (keyof typeof kits)[]).map((key) => {
          const count = tools.filter(
            (row) => row.execution_type === "builtin" && kitTools[key].includes(row.name),
          ).length;
          if (!count && kit !== key) return null;
          return (
            <Button
              key={key}
              size="small"
              disabled={busy}
              aria-pressed={kit === key}
              type={kit === key ? "primary" : "default"}
              onClick={() => {
                clear();
                if (kit !== key) setKit(key);
              }}
            >
              {kits[key][0]}
              <span>{count}</span>
            </Button>
          );
        })}
      </aside>
      <div className="tool-center-main">
        <div className="policy-toolbar">
          <AutoComplete
            id="agent-select"
            aria-label={t("选择智能体")}
            placeholder={t("搜索智能体")}
            value={agentQuery ?? activeName}
            disabled={busy}
            className="access-agent"
            onFocus={(event) => event.currentTarget.select()}
            onBlur={() => setAgentQuery(undefined)}
            onChange={setAgentQuery}
            onSelect={(value) => {
              const target = options.find((option) => option.value === value);
              setAgentQuery(undefined);
              if (target) onAgent(target.id);
            }}
            options={options.filter(
              (option) =>
                !agentSearch ||
                option.value.toLowerCase().includes(agentSearch) ||
                option.id.toLowerCase().includes(agentSearch),
            )}
          />
          <div className="access-search">
            <Input
              allowClear
              prefix={<Search size={15} />}
              value={query}
              aria-label={t("搜索工具")}
              placeholder={t("搜索工具名称、描述或类型")}
              onChange={(e) => {
                search(e.target.value);
                select("all");
                check([]);
              }}
            />
          </div>
          <Select
            aria-label={t("工具分组")}
            value={family || "__other"}
            style={{width: 164}}
            options={[
              {value: "*", label: t("全部分组")},
              ...groups.map((value) => ({value: value || "__other", label: value || t("其他")})),
            ]}
            onChange={(value) => {
              choose(value === "__other" ? "" : value);
              select("all");
              check([]);
            }}
          />
          <Select
            aria-label={t("操作筛选")}
            style={{width: 145}}
            value={mode}
            options={[
              {value: "all", label: t("全部操作")},
              {value: "read", label: t("只读工具")},
              {value: "write", label: t("写入或执行")},
              {value: "approval", label: t("需审批")},
              {value: "missing", label: t("缺少组件")},
            ]}
            onChange={(value) => {
              setMode(value);
              check([]);
              select("all");
            }}
          />
          <Button
            icon={<RefreshCw size={15} />}
            aria-label={t("刷新")}
            disabled={busy}
            onClick={() => {
              check([]);
              report([]);
              void reload(agentId);
            }}
          />
        </div>
        <div className="access-actions">
          <Inline size={6} wrap>
            <b>{kit ? kits[kit][0] : categories[category as keyof typeof categories]}</b>
            {t("匹配 {0} 项", visible.length)}
            {visible.some((row) => missing(row) && status(row) === "deny") && (
              <span className="muted">{t("已跳过缺少组件的待授权工具。")}</span>
            )}
          </Inline>
          {writable && (
            <Inline size={6} wrap>
              <Button
                size="small"
                disabled={busy || !readPending.length}
                onClick={() => check(readPending.map((row) => row.name))}
              >
                {t("预选只读项")}
              </Button>
              <Button
                size="small"
                disabled={busy || !pending.length}
                onClick={() => {
                  check(pending.map((row) => row.name));
                }}
              >
                {t("仅选择待授权项")}
              </Button>
            </Inline>
          )}
        </div>
        {kit && (
          <div role="status" className="access-reason">
            <b>{kits[kit][1]}</b>{" "}
            {t(
              "待授权 {0} 项，已放行 {1} 项，受限或停用 {2} 项，未注册 {3} 项",
              counts.deny ?? 0,
              counts.allow ?? 0,
              (counts.blocked ?? 0) + (counts.off ?? 0),
              kitTools[kit].length - catalog.length,
            )}
          </div>
        )}
        {allow.length > 0 && (
          <div className="tool-center-preview">
            {t("将允许：{0}", allow.map((row) => row.name).join(", "))}
          </div>
        )}
        <div className="access-actions">
          <Inline size={6} wrap>
            {[
              ["all", t("全部工具")],
              ["allow", t("已放行")],
              ["deny", t("未放行")],
              ["blocked", t("受限制")],
              ["off", t("已停用")],
            ].map(([value, label]) => (
              <Button
                key={value}
                size="small"
                type={filter === value ? "primary" : "default"}
                aria-pressed={filter === value}
                onClick={() => {
                  select(value);
                  check([]);
                }}
              >
                {label} {value === "all" ? scope.length : (counts[value] ?? 0)}
              </Button>
            ))}
          </Inline>
          {selectedRows.length > 0 && writable ? (
            <Inline wrap size={6}>
              <span>{t("已选 {0} 项", selectedRows.length)}</span>
              <Button
                size="small"
                disabled={busy || !allow.length}
                onClick={() => void apply(allow, "allow")}
              >
                {t("批量允许")} ({allow.length})
              </Button>
              <Button
                size="small"
                danger
                disabled={busy || !deny.length}
                onClick={() => void apply(deny, "deny")}
              >
                {t("批量拒绝")} ({deny.length})
              </Button>
              <Button size="small" disabled={busy} onClick={() => check([])}>
                {t("取消选择")}
              </Button>
            </Inline>
          ) : (
            <Inline size={6} wrap>
              {(kit ||
                category !== "all" ||
                mode !== "all" ||
                query ||
                family !== "*" ||
                filter !== "all") && (
                <Button size="small" onClick={clear}>
                  {t("清除筛选")}
                </Button>
              )}
              {!kit && writable && selectable.length > 0 && (
                <Button size="small" disabled={busy} onClick={() => check(selectable.map((row) => row.name))}>
                  {t("选择可修改的 {0} 项", selectable.length)}
                </Button>
              )}
            </Inline>
          )}
        </div>
        <Table<AgentTool>
          rowKey="name"
          size="small"
          rowSelection={
            writable
              ? {
                  selectedRowKeys: selected,
                  onChange: (keys) => check(keys),
                  getCheckboxProps: (row) => ({disabled: busy || !editable(row)}),
                }
              : undefined
          }
          columns={columns}
          dataSource={visible}
          pagination={false}
          scroll={{x: 680, y: "max(280px, calc(100dvh - 405px))"}}
          locale={{
            emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description={t("没有匹配的工具")} />,
          }}
        />
      </div>
    </section>
  );
}
