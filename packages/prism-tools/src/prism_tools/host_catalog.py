"""Host-only tools. Declarations never grant access or make a tool portable."""

# ruff: noqa: E501

from . import deck_catalog

# name: (description, argument keys, read_only, backend category)
TOOLS = {
    "agent.explain_tool_access": (
        "检查指定工具在当前 Agent 的注册、启用、绑定、策略裁决和本轮可见状态。",
        "tool_name",
        True,
        "agents",
    ),
    "agent_list": (
        "列出当前租户里的 Agent（id / 名字 / 描述 / 模型），用于决定把任务派给谁。派活时把 id 传给 spawn_subagent。",
        "query,limit",
        True,
        "agents",
    ),
    "artifact.files": (
        "列出本会话生成过的产物（截图、文档、表格、压缩包等），带 artifact_id 与下载地址。交付文件前先在这里找 id，不要凭记忆猜 artifact_id。",
        "limit",
        True,
        "artifacts",
    ),
    "ask_user_question": (
        "在真正的决策岔路口请用户做选择，然后等待回答再继续。只用在「答案无法从工作区或其它工具得到、猜错会浪费大量工作」的场合；能自己查到的信息不要问，寒暄与进度确认也不要问。",
        "questions",
        False,
        "agents",
    ),
    "browser.capture_state": (
        "同一次操作记录当前页面 URL、视口、DOM 树和截图产物。",
        "",
        True,
        "browser",
    ),
    "browser.click": (
        "点击一个元素（按 dom_tree 给出的 ref）。会改变页面状态；点击链接会跳转。点完如果页面变了，重新 dom_tree 再继续。",
        "ref",
        False,
        "browser",
    ),
    "browser.eval_js": (
        "在当前页面执行一段 JavaScript 并返回结果（需要运维打开 BROWSER_EVAL_JS_ENABLED，且每次调用都要人工审批）。只做 dom_tree 表达不了的事；能用 dom_tree 看到的就不要用它。",
        "expression",
        False,
        "browser",
    ),
    "browser.explain_click": (
        "检查 DOM ref 在当前文档可见区域中心的点击命中、遮挡和禁用状态。只诊断，不触发点击。",
        "ref",
        True,
        "browser",
    ),
    "browser.fill": (
        "把输入框的值**整体替换**成给定文本（比 type 快，适合填表）。不触发逐字符输入，需要模拟真实打字时才用 browser.type。",
        "ref,text",
        False,
        "browser",
    ),
    "browser.go_back": (
        "后退一页（等价于浏览器后退键）。返回后页面变了，重新 dom_tree。",
        "",
        True,
        "browser",
    ),
    "browser.go_forward": (
        "前进一页。",
        "",
        True,
        "browser",
    ),
    "browser.hover": (
        "把鼠标移到某个元素上（触发 hover 才出现的菜单/提示）。",
        "ref",
        True,
        "browser",
    ),
    "browser.press": (
        "按一个键（Enter / Tab / Escape / ArrowDown 等）。注意 Enter 可能在表单里提交——提交前先确认填的是对的。",
        "key",
        False,
        "browser",
    ),
    "browser.reload": (
        "重新加载当前页面。页面卡在旧状态、或等不到目标元素时用。",
        "",
        True,
        "browser",
    ),
    "browser.scroll": (
        "滚动页面（或某个容器）。页面很长、目标元素在可视区外时，先滚一段再 dom_tree，比整页 full 更省 token。",
        "direction,amount,ref",
        True,
        "browser",
    ),
    "browser.select": (
        "在 <select> 下拉框里选中一个选项（按选项 value）。",
        "ref,value",
        False,
        "browser",
    ),
    "browser.type": (
        "像人一样逐字符输入（追加到当前光标位置），适合需要触发输入事件的场景。",
        "ref,text",
        False,
        "browser",
    ),
    "browser.wait": (
        "等到页面满足某个条件：URL 含某段、出现某段文本、或某个选择器出现。三个条件至少给一个；等待超时返回 success=false，不要死循环重试。",
        "url_contains,text,selector,timeout_ms",
        True,
        "browser",
    ),
    "cronjob.create": (
        "给这个 Agent 创建一个定时任务：按 cron 表达式周期性执行一段提示词。schedule 是 UTC 的 5 段 cron（如 0 9 * * *）。",
        "name,prompt,schedule,enabled",
        False,
        "automation",
    ),
    "cronjob.delete": (
        "删除这个 Agent 的一条定时任务。",
        "job_id",
        False,
        "automation",
    ),
    "cronjob.list": (
        "列出这个 Agent 的定时任务（名称、cron、是否启用、下次执行时间、最近结果）。",
        "limit",
        True,
        "automation",
    ),
    "cronjob.update": (
        "修改这个 Agent 的一条定时任务（名称 / 提示词 / cron / 是否启用）。",
        "job_id,name,prompt,schedule,enabled",
        False,
        "automation",
    ),
    "current_time": (
        "获取当前时间，返回日期、时区偏移与星期（英文 + 中文）。涉及「今天几号」「周几」「现在几点」时用它，不要靠推算。",
        "tz",
        True,
        "general",
    ),
    "desktop.backend_status": (
        "查看当前 Agent Core 的进程 ID、启动时间、版本、提交和本地目录配置状态。",
        "",
        True,
        "execution",
    ),
    "desktop.installed_software": (
        "列出运行 Agent Core 的这台电脑上已安装的软件（Windows 卸载注册表、macOS 应用包、Linux dpkg/rpm/pacman/flatpak/snap）。只读，不改动任何软件。适合回答「电脑上装了什么」「有没有装某软件」；返回 name、version、publisher、source 等字段，默认按名称排序并分页。可用 query 过滤名称 / 版本 / 发行方 / 标识。注意：服务端部署时这里指后端宿主机，不是调用者自己的设备。",
        "query,limit,offset",
        True,
        "execution",
    ),
    "filesystem.external": (
        "在管理员指定的额外项目目录中读取或更新 UTF-8 文件。path 必须为相对路径。提供 text 将覆盖现有文件。 每次调用均需审批。",
        "operation,path,text",
        False,
        "general",
    ),
    "filesystem.private": (
        "只读管理员逐个指定的个人文本文件。文件内容将进入会话。 每次调用均需审批。",
        "operation",
        False,
        "general",
    ),
    "git.commit": (
        "提交暂存区里的内容。提交信息必须写清楚做了什么；include_unstaged=true 会先把工作区所有改动一起加进来。",
        "repo,message,include_unstaged",
        False,
        "git",
    ),
    "git.stage": (
        "把文件加入暂存区（不提交）。",
        "repo,paths",
        False,
        "git",
    ),
    "git.unstage": (
        "把文件移出暂存区（文件内容不变）。",
        "repo,paths",
        False,
        "git",
    ),
    "host.exec": (
        "执行管理员预设的宿主机命令。不能传入命令或额外参数。 每次调用均需审批。",
        "operation",
        False,
        "general",
    ),
    "local_directory.download": (
        "Download a public HTTP(S) resource to a new file in an existing authorized folder.",
        "url,path",
        False,
        "workspace",
    ),
    "local_directory.read_document": (
        "Read one file from the authorized directory into the conversation. PDF / Word / Excel / HTML are converted to plain text (max 12000 chars per call, use offset to read further). Images are attached to your next turn so you can see them, with OCR text as a fallback. Use a relative path.",
        "path,offset,limit",
        True,
        "workspace",
    ),
    "memory_get": (
        "按 id 读取一条记忆的完整内容与来源证据",
        "id",
        True,
        "knowledge",
    ),
    "memory_save": (
        "把一条值得跨会话记住的事实写入长期记忆",
        "content,tags",
        False,
        "knowledge",
    ),
    "memory_search": (
        "在长期记忆里检索与问题相关的事实",
        "query,limit",
        True,
        "knowledge",
    ),
    "network.access": (
        "通过平台网络出口读取管理员指定的 HTTPS 资源，不改变其他工具的网络权限。 每次调用均需审批。",
        "operation",
        False,
        "general",
    ),
    "package.install": (
        "执行管理员预设的项目依赖安装操作。 每次调用均需审批。",
        "operation",
        False,
        "general",
    ),
    "run.compare": (
        "比较本会话两次运行的耗时、调用次数、重复读取和首次不同的调用。",
        "before,after",
        True,
        "agents",
    ),
    "run.compare_tools": (
        "比较同一会话两次运行最后一次模型请求的直接工具与待搜索工具。",
        "before,after",
        True,
        "agents",
    ),
    "run.explain_stop": (
        "解释当前会话中指定运行的停止原因。省略 run_id 则检查上一次运行。",
        "run_id",
        True,
        "agents",
    ),
    "run.timeline": (
        "查看本会话一次运行的工具调用耗时与重复读取。默认检查上一轮。",
        "run_id",
        True,
        "agents",
    ),
    "send_file_to_user": (
        "把一份已经生成的产物交付给用户（截图、文档、表格、压缩包等）。返回可下载链接；在回复里把 download_url 原样写成 Markdown 链接。",
        "artifact_id,note",
        False,
        "artifacts",
    ),
    "service.manage": (
        "执行管理员预设的开发服务启动、停止、重启或状态查询。 每次调用均需审批。",
        "operation",
        False,
        "general",
    ),
    "shell.exec": (
        "在一次性隔离容器中使用 sh 执行命令并返回输出。需要启用执行器并授权。容器不挂载宿主项目目录；不要用此工具启动常驻预览服务。",
        "command",
        False,
        "execution",
    ),
    "spawn_subagent": (
        "把一部分工作派给另一个 Agent，让它独立完成并只把最终回答给你。agent_id 必须先通过 agent_list 查（不要把 id 猜出来），task 要写成自包含的任务描述——平台会附带父任务目标、最近上下文、计划与知识范围。",
        "agent_id,task,require_quality,reviewer_agent_id,quality_mode,max_expert_runs,token_budget,cost_budget_micros",
        False,
        "agents",
    ),
    "spawn_subagents": (
        "并行派发一组独立子任务；结果保持输入顺序，单项失败不会丢失其他结果。",
        "tasks,max_concurrency,task_timeout_seconds,total_timeout_seconds,token_budget,cost_budget_micros",
        False,
        "agents",
    ),
    "system.config": (
        "执行管理员预设的系统配置查询或修改操作。 每次调用均需审批。",
        "operation",
        False,
        "general",
    ),
    "video.slideshow": (
        "把多张图片产物或一份 pptx 产物合成无声 MP4 幻灯片视频并登记为产物；image_ids 与 pptx_id 二选一。后端需要 ffmpeg；pptx 还需要 LibreOffice，缺依赖时明确返回 422。返回 artifact_id 与封面图 artifact_id。",
        "image_ids,pptx_id,seconds_per_image",
        False,
        "media",
    ),
    "web_fetch": (
        "打开一个公网 URL 并抽取正文纯文本，用于读官方文档、搜索结果页面或待复刻的原站。不执行页面脚本、不跟随跳转；需要点击/填表时改用 browser.*。结果带 fetched_at（服务端抓取时间）与 content_sha256（正文指纹），做调研时把这两项填进证据表。",
        "url,max_chars",
        True,
        "web",
    ),
    "workspace.check_links": (
        "Check local resource references in one HTML or CSS file. Use a relative path.",
        "path",
        True,
        "workspace",
    ),
    "workspace.compare_interaction": (
        "在本地预览重放点击或 Esc，并与原站观察到的可见性或焦点逐步比较。observe 步骤可检查初始状态。",
        "steps",
        False,
        "workspace",
    ),
    "workspace.managed_deliver": (
        "把当前工作区文件登记为产物，返回下载链接。团队会话统一使用同一个授权工作区，路径必须相对。",
        "path",
        False,
        "workspace",
    ),
    "workspace.managed_edit": (
        "将文件中唯一匹配的 old 替换为 new。团队会话统一使用同一个授权工作区，路径必须相对。",
        "path,old,new,expected_sha256",
        False,
        "workspace",
    ),
    "workspace.managed_list": (
        "列出当前工作区文件。团队会话统一使用同一个授权工作区，路径必须相对。",
        "",
        True,
        "workspace",
    ),
    "workspace.managed_read": (
        "读取工作区文件，二进制可选 base64。团队会话统一使用同一个授权工作区，路径必须相对。",
        "path,encoding",
        True,
        "workspace",
    ),
    "workspace.managed_run": (
        "在离线沙箱运行工作区脚本。可选 output 将 /workspace/output 下的指定文件写回工作区同名路径。团队会话统一使用同一个授权工作区，路径必须相对。",
        "files,script,output",
        False,
        "workspace",
    ),
    "workspace.managed_search": (
        "按文件名通配符和可选正文片段搜索工作区。团队会话统一使用同一个授权工作区，路径必须相对。",
        "pattern,query",
        True,
        "workspace",
    ),
    "workspace.managed_write": (
        "创建或覆盖工作区文件，二进制可选 base64。团队会话统一使用同一个授权工作区，路径必须相对。",
        "path,text,encoding,expected_sha256",
        False,
        "workspace",
    ),
    "workspace.preview_freshness": (
        "对比当前预览快照与授权项目文件，报告已变更、删除及未进入快照的依赖。",
        "",
        True,
        "workspace",
    ),
    "workspace.run_script": (
        "在离线执行器里运行所选项目文件的 npm 脚本。镜像需包含 npm 和项目依赖。",
        "files,script",
        False,
        "workspace",
    ),
    "workspace.smoke_test": (
        "在当前预览上依序填写、点击或断言元素可见。selector 为 CSS 选择器；返回步骤结果和截图。",
        "steps",
        False,
        "workspace",
    ),
    "write_todos": (
        "维护任务待办清单：传入完整清单（不是增量），返回各状态计数。开始多步任务时先写一次，每完成一步再写一次；同一时间只保留一个 in_progress。清单会跨轮保留并在下一轮自动注入，不要重复粘贴整份清单。",
        "todos",
        False,
        "agents",
    ),
}

# Deck / PPT studio tools are executed by the host as well, so they belong here
# too: prism declares the contract, the host keeps the implementation. Merging
# them in means the catalog, the search intents and the agent tool center all
# know these tools exist — previously the 27 ppt.* tools were registered by the
# backend but invisible to the catalog.
TOOLS.update({name: (*contract, "office") for name, contract in deck_catalog.TOOLS.items()})
