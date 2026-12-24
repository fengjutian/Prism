# Prism 工具能力矩阵

2026-12-24，默认租户，网站复刻专家。只读查询本地注册表，共 110 个唯一名称，110 个启用。截图为 86 项放行、24 项受限制。下表是变更前使用工作区源码和桌面目录配置在同一注册表上离线重算的结果，不代表运行中的旧服务。普通对话未附加团队工作区、模式过滤或特定任务范围。配置允许不保证依赖、浏览器、网络、目标仓库或执行器可用。

| 模块 | 注册 | 策略允许 | 初始候选 |
| --- | ---: | ---: | ---: |
| 协作与任务 | 6 | 4 | 4 |
| 产物交付 | 4 | 4 | 2 |
| 内容与通用 | 7 | 3 | 3 |
| 浏览器 | 22 | 22 | 22 |
| 定时任务 | 4 | 3 | 3 |
| 桌面与执行 | 10 | 2 | 2 |
| Git | 7 | 7 | 0 |
| 知识与记忆 | 4 | 4 | 4 |
| 项目文件 | 15 | 15 | 10 |
| 运行诊断 | 4 | 4 | 4 |
| 技能管理 | 5 | 0 | 0 |
| 预览与验证 | 15 | 14 | 5 |
| 托管工作区 | 7 | 6 | 6 |
| 合计 | 110 | 88 | 65 |

其中 106 个内置工具、3 个插件和 1 个执行器。23 个已允许但不在初始候选中的工具，2 个按需出现在产物上下文，另 21 个是目录与 Git 过滤不一致。后续新增工具和修复效果见[开发清单](tool-roadmap.md)。

## 修复复核

同一份注册表、同一 Agent 的策略允许数保持在 88。普通对话候选由 65 增至 86，恢复 Git 7 项、项目文件 5 项、预览与验证 9 项。剩下 artifact.list 与 artifact.read 仍按运行上下文提供。skill.list 可以单独授权，技能安装、删除和外部来源检查未开放。详见[可筛选的前后对照表](tool-matrix.csv)。

## 逐项明细

只读与审批列是数据库标记。动态审批、目录配置及独立策略可能增加限制。候选列仅说明可进入模型工具目录，按需加载可能只先提供引用。说明取自注册描述的首句。

| 模块 | 工具 | 能力 | 只读 | 审批 | 策略 | 初始候选 |
| --- | --- | --- | --- | --- | --- | --- |
| 协作与任务 | `agent.explain_tool_access` | 检查指定工具在当前 Agent 的注册、启用、绑定、策略裁决和本轮可见状态 | 是 | 否 | 允许 | 是 |
| 协作与任务 | `agent_list` | 列出当前租户里的 Agent（id / 名字 / 描述 / 模型），用于决定把任务派给谁 | 是 | 否 | 允许 | 是 |
| 协作与任务 | `ask_user_question` | 在真正的决策岔路口请用户做选择，然后等待回答再继续 | 否 | 是 | 允许 | 是 |
| 协作与任务 | `spawn_subagent` | 把一部分工作派给另一个 Agent，让它独立完成并只把最终回答给你 | 否 | 否 | 受限制 | 否 |
| 协作与任务 | `spawn_subagents` | 并行派发一组独立子任务 | 否 | 否 | 受限制 | 否 |
| 协作与任务 | `write_todos` | 维护任务待办清单：传入完整清单（不是增量），返回各状态计数 | 否 | 否 | 允许 | 是 |
| 产物交付 | `artifact.files` | 列出本会话生成过的产物（截图、文档、表格、压缩包等），带 artifact_id 与下载地址 | 是 | 否 | 允许 | 是 |
| 产物交付 | `artifact.list` | 列出本会话里被旁路的大工具结果（时间倒序，带 preview），用来找回忘记的 invocation_id | 是 | 否 | 允许 | 按需 |
| 产物交付 | `artifact.read` | 读取被旁路的大工具结果的一段切片（按字符偏移取） | 是 | 否 | 允许 | 按需 |
| 产物交付 | `send_file_to_user` | 把一份已经生成的产物交付给用户（截图、文档、表格、压缩包等） | 否 | 否 | 允许 | 是 |
| 内容与通用 | `base64_codec` | Base64 编码 / 解码（UTF-8 文本） | 是 | 否 | 未授权 | 否 |
| 内容与通用 | `chart_card` | 把一组标签与数值渲染成柱状图 / 折线图 / 饼图卡片（自带界面，SVG 绘制） | 是 | 否 | 未授权 | 否 |
| 内容与通用 | `current_time` | 获取当前时间，返回日期、时区偏移与星期（英文 + 中文） | 是 | 否 | 允许 | 是 |
| 内容与通用 | `echo` | 回显传入的文本 | 否 | 否 | 允许 | 是 |
| 内容与通用 | `video.slideshow` | 把多张图片产物或一份 pptx 产物合成无声 MP4 幻灯片视频并登记为产物 | 否 | 否 | 受限制 | 否 |
| 内容与通用 | `web_fetch` | 打开一个公网 URL 并抽取正文纯文本，用于读官方文档、搜索结果页面或待复刻的原站 | 是 | 否 | 允许 | 是 |
| 内容与通用 | `word_count` | 统计一段文本的字符数、行数与词数 | 是 | 否 | 未授权 | 否 |
| 浏览器 | `browser.capture_layout` | 读取最近一次 DOM 树中元素 ref 的位置、尺寸和计算样式 | 是 | 否 | 允许 | 是 |
| 浏览器 | `browser.capture_state` | 同一次操作记录当前页面 URL、视口、DOM 树和截图产物 | 是 | 否 | 允许 | 是 |
| 浏览器 | `browser.click` | 点击一个元素（按 dom_tree 给出的 ref） | 否 | 否 | 允许 | 是 |
| 浏览器 | `browser.compare_screenshots` | 比较同尺寸 PNG 原站与复刻截图 | 是 | 否 | 允许 | 是 |
| 浏览器 | `browser.dom_tree` | 导出当前页面的多级 DOM，元素带稳定 ref | 是 | 否 | 允许 | 是 |
| 浏览器 | `browser.explain_click` | 检查 DOM ref 在当前文档可见区域中心的点击命中、遮挡和禁用状态 | 是 | 否 | 允许 | 是 |
| 浏览器 | `browser.fill` | 把输入框的值**整体替换**成给定文本（比 type 快，适合填表） | 否 | 否 | 允许 | 是 |
| 浏览器 | `browser.go_back` | 后退一页（等价于浏览器后退键） | 是 | 否 | 允许 | 是 |
| 浏览器 | `browser.go_forward` | 前进一页 | 是 | 否 | 允许 | 是 |
| 浏览器 | `browser.hover` | 把鼠标移到某个元素上（触发 hover 才出现的菜单/提示） | 是 | 否 | 允许 | 是 |
| 浏览器 | `browser.inspect_assets` | 检查指定元素实际选中的图片、固有及显示尺寸，以及 Chromium 实际用于渲染文字的字体 | 是 | 否 | 允许 | 是 |
| 浏览器 | `browser.navigate` | 在浏览器里打开一个网址（http/https） | 是 | 否 | 允许 | 是 |
| 浏览器 | `browser.network_summary` | 汇总当前文档的资源类型、状态及加载耗时 | 是 | 否 | 允许 | 是 |
| 浏览器 | `browser.press` | 按一个键（Enter / Tab / Escape / ArrowDown 等） | 否 | 否 | 允许 | 是 |
| 浏览器 | `browser.reload` | 重新加载当前页面 | 是 | 否 | 允许 | 是 |
| 浏览器 | `browser.screenshot` | 截取当前页面，图片会作为产物保存（可在产物中心查看，并回灌给视觉模型） | 是 | 否 | 允许 | 是 |
| 浏览器 | `browser.scroll` | 滚动页面（或某个容器） | 是 | 否 | 允许 | 是 |
| 浏览器 | `browser.select` | 在 &lt;select> 下拉框里选中一个选项（按选项 value） | 否 | 否 | 允许 | 是 |
| 浏览器 | `browser.set_viewport` | 按 CSS 像素设置当前标签页视口并返回实际尺寸 | 否 | 否 | 允许 | 是 |
| 浏览器 | `browser.type` | 像人一样逐字符输入（追加到当前光标位置），适合需要触发输入事件的场景 | 否 | 否 | 允许 | 是 |
| 浏览器 | `browser.wait` | 等到页面满足某个条件：URL 含某段、出现某段文本、或某个选择器出现 | 是 | 否 | 允许 | 是 |
| 浏览器 | `browser.wait_for_stable` | 等待目标可见、字体和可见图片加载完成，采样布局连续稳定至少 300 毫秒 | 是 | 否 | 允许 | 是 |
| 定时任务 | `cronjob.create` | 给这个 Agent 创建一个定时任务：按 cron 表达式周期性执行一段提示词 | 否 | 否 | 允许 | 是 |
| 定时任务 | `cronjob.delete` | 删除这个 Agent 的一条定时任务 | 否 | 否 | 允许 | 是 |
| 定时任务 | `cronjob.list` | 列出这个 Agent 的定时任务（名称、cron、是否启用、下次执行时间、最近结果） | 是 | 否 | 允许 | 是 |
| 定时任务 | `cronjob.update` | 修改这个 Agent 的一条定时任务（名称 / 提示词 / cron / 是否启用） | 否 | 否 | 未授权 | 否 |
| 桌面与执行 | `desktop.backend_status` | 查看当前 Agent Core 的进程 ID、启动时间、版本、提交和本地目录配置状态 | 是 | 否 | 允许 | 是 |
| 桌面与执行 | `desktop.installed_software` | 列出运行 Agent Core 的这台电脑上已安装的软件（Windows 卸载注册表、macOS 应用包、Linux dpkg/r… | 是 | 否 | 允许 | 是 |
| 桌面与执行 | `filesystem.external` | 在管理员指定的额外项目目录中读取或更新 UTF-8 文件 | 否 | 是 | 受限制 | 否 |
| 桌面与执行 | `filesystem.private` | 只读管理员逐个指定的个人文本文件 | 否 | 是 | 受限制 | 否 |
| 桌面与执行 | `host.exec` | 执行管理员预设的宿主机命令 | 否 | 是 | 受限制 | 否 |
| 桌面与执行 | `network.access` | 通过平台网络出口读取管理员指定的 HTTPS 资源，不改变其他工具的网络权限 | 否 | 是 | 受限制 | 否 |
| 桌面与执行 | `package.install` | 执行管理员预设的项目依赖安装操作 | 否 | 是 | 受限制 | 否 |
| 桌面与执行 | `service.manage` | 执行管理员预设的开发服务启动、停止、重启或状态查询 | 否 | 是 | 受限制 | 否 |
| 桌面与执行 | `shell.exec` | 在一次性隔离容器中使用 sh 执行命令并返回输出 | 否 | 否 | 受限制 | 否 |
| 桌面与执行 | `system.config` | 执行管理员预设的系统配置查询或修改操作 | 否 | 是 | 受限制 | 否 |
| Git | `git.commit` | 提交暂存区里的内容 | 否 | 否 | 允许 | 被过滤 |
| Git | `git.diff` | 查看一个文件的差异内容 | 是 | 否 | 允许 | 被过滤 |
| Git | `git.log` | 查看最近的提交记录（哈希、作者、日期、标题） | 是 | 否 | 允许 | 被过滤 |
| Git | `git.show` | 查看指定提交的变更，或读取该提交中的指定文件 | 是 | 否 | 允许 | 被过滤 |
| Git | `git.stage` | 把文件加入暂存区（不提交） | 否 | 否 | 允许 | 被过滤 |
| Git | `git.status` | 查看仓库状态：当前分支、领先/落后、哪些文件改了（新增/修改/删除） | 是 | 否 | 允许 | 被过滤 |
| Git | `git.unstage` | 把文件移出暂存区（文件内容不变） | 否 | 否 | 允许 | 被过滤 |
| 知识与记忆 | `knowledge_search` | 检索一个知识库的分块，返回带 citation 的命中 | 是 | 否 | 允许 | 是 |
| 知识与记忆 | `memory_get` | 按 id 读取一条记忆的完整内容与来源证据 | 是 | 否 | 允许 | 是 |
| 知识与记忆 | `memory_save` | 把一条值得跨会话记住的事实写入长期记忆 | 否 | 否 | 允许 | 是 |
| 知识与记忆 | `memory_search` | 在长期记忆里检索与问题相关的事实 | 是 | 否 | 允许 | 是 |
| 项目文件 | `local_directory.create` | Create a new UTF-8 text file in an existing folder inside the aut… | 否 | 否 | 允许 | 是 |
| 项目文件 | `local_directory.download` | Download a public HTTP(S) resource to a new file in an existing a… | 否 | 否 | 允许 | 被过滤 |
| 项目文件 | `local_directory.edit` | Replace one unique text snippet in an existing UTF-8 file, or eve… | 否 | 否 | 允许 | 是 |
| 项目文件 | `local_directory.glob` | 按通配模式查找文件，例如 **/*.tsx、src/**/*.css | 是 | 否 | 允许 | 是 |
| 项目文件 | `local_directory.grep` | 在授权目录里按正则搜索文件内容，返回 路径 / 行号 / 该行文本 | 是 | 否 | 允许 | 是 |
| 项目文件 | `local_directory.list` | 列出授权目录里的文件与子目录（相对路径、最多 4 层） | 是 | 否 | 允许 | 是 |
| 项目文件 | `local_directory.mkdir` | Create one directory inside the authorized local directory. Its p… | 否 | 否 | 允许 | 是 |
| 项目文件 | `local_directory.modify` | Replace the contents of an existing UTF-8 text file in the author… | 否 | 否 | 允许 | 是 |
| 项目文件 | `local_directory.move` | Move a regular file within the authorized workspace without overw… | 否 | 否 | 允许 | 是 |
| 项目文件 | `local_directory.read` | Read a UTF-8 text file from the authorized local directory. Use a… | 是 | 否 | 允许 | 是 |
| 项目文件 | `local_directory.read_document` | Extract plain text from a PDF, Word, Excel, HTML or text file in … | 是 | 否 | 允许 | 被过滤 |
| 项目文件 | `local_directory.read_many` | 批量读取文本 | 是 | 否 | 允许 | 被过滤 |
| 项目文件 | `local_directory.stat` | Read a regular file's size and modification time in the authorize… | 是 | 否 | 允许 | 是 |
| 项目文件 | `workspace.check_links` | Check local resource references in one HTML or CSS file. Use a re… | 是 | 否 | 允许 | 被过滤 |
| 项目文件 | `workspace.export_zip` | Package selected workspace files into a new ZIP file, preserving … | 否 | 否 | 允许 | 被过滤 |
| 运行诊断 | `run.compare` | 比较本会话两次运行的耗时、调用次数、重复读取和首次不同的调用 | 是 | 否 | 允许 | 是 |
| 运行诊断 | `run.compare_tools` | 比较同一会话两次运行最后一次模型请求的直接工具与待搜索工具 | 是 | 否 | 允许 | 是 |
| 运行诊断 | `run.explain_stop` | 解释当前会话中指定运行的停止原因 | 是 | 否 | 允许 | 是 |
| 运行诊断 | `run.timeline` | 查看本会话一次运行的工具调用耗时与重复读取 | 是 | 否 | 允许 | 是 |
| 技能管理 | `skill.inspect` | 检查一个技能来源（地址、git 仓库或 skillhub:slug），看它包含哪些技能、名字与体积是多少 | 是 | 否 | 受限制 | 否 |
| 技能管理 | `skill.install` | 从来源安装技能到当前租户 | 否 | 否 | 受限制 | 否 |
| 技能管理 | `skill.list` | 列出当前租户已安装的技能（名称、描述、启用状态） | 是 | 否 | 受限制 | 否 |
| 技能管理 | `skill.remove` | 删除当前租户的一个技能（按名称） | 否 | 否 | 受限制 | 否 |
| 技能管理 | `skill.search` | 在技能市场（SkillHub）里搜索可安装的技能包 | 是 | 否 | 受限制 | 否 |
| 预览与验证 | `workspace.check_accessibility` | 检查预览页面按钮的可访问名称与 Tab 顺序 | 是 | 否 | 允许 | 被过滤 |
| 预览与验证 | `workspace.check_responsive` | 对手机、平板、桌面视口分别检查横向溢出并保存截图 | 是 | 否 | 允许 | 被过滤 |
| 预览与验证 | `workspace.compare_interaction` | 在本地预览重放点击或 Esc，并与原站观察到的可见性或焦点逐步比较 | 否 | 否 | 允许 | 被过滤 |
| 预览与验证 | `workspace.compare_layout` | 比较预览中的元素与 browser.capture_layout 返回的参考布局 | 是 | 否 | 允许 | 是 |
| 预览与验证 | `workspace.preview.bundle` | 从 HTML 入口递归收集静态依赖并报告缺项 | 是 | 否 | 允许 | 被过滤 |
| 预览与验证 | `workspace.preview.diagnose` | 在独立浏览器中诊断当前静态预览的 HTTP 错误、JS 异常和可见元素 | 是 | 否 | 允许 | 被过滤 |
| 预览与验证 | `workspace.preview.start` | 预览选定的静态文件快照 | 否 | 否 | 允许 | 是 |
| 预览与验证 | `workspace.preview.status` | 查看当前 Agent 的静态预览入口和服务状态 | 是 | 否 | 允许 | 是 |
| 预览与验证 | `workspace.preview.stop` | 关闭当前 Agent 的静态预览 | 否 | 否 | 允许 | 是 |
| 预览与验证 | `workspace.preview_freshness` | 对比当前预览快照与授权项目文件，报告已变更、删除及未进入快照的依赖 | 是 | 否 | 允许 | 被过滤 |
| 预览与验证 | `workspace.preview_refresh` | 重新收集当前预览入口的依赖并原址刷新，失败时保留旧快照 | 否 | 否 | 允许 | 被过滤 |
| 预览与验证 | `workspace.run_script` | 在离线执行器里运行所选项目文件的 npm 脚本 | 否 | 否 | 受限制 | 否 |
| 预览与验证 | `workspace.smoke_test` | 在当前预览上依序填写、点击或断言元素可见 | 否 | 否 | 允许 | 是 |
| 预览与验证 | `workspace.trace_style` | 追踪预览中一个 CSS 选择器对应元素的指定属性，返回计算值、直接匹配的声明和源码位置 | 是 | 否 | 允许 | 被过滤 |
| 预览与验证 | `workspace.verify_links` | 检查当前预览入口页面的站内链接、页内锚点和静态资源引用 | 是 | 否 | 允许 | 被过滤 |
| 托管工作区 | `workspace.managed_deliver` | 把当前工作区文件登记为产物，返回下载链接 | 否 | 否 | 允许 | 是 |
| 托管工作区 | `workspace.managed_edit` | 将文件中唯一匹配的 old 替换为 new | 否 | 否 | 允许 | 是 |
| 托管工作区 | `workspace.managed_list` | 列出当前工作区文件 | 是 | 否 | 允许 | 是 |
| 托管工作区 | `workspace.managed_read` | 读取工作区文件，二进制可选 base64 | 是 | 否 | 允许 | 是 |
| 托管工作区 | `workspace.managed_run` | 在离线沙箱运行工作区脚本 | 否 | 否 | 受限制 | 否 |
| 托管工作区 | `workspace.managed_search` | 按文件名通配符和可选正文片段搜索工作区 | 是 | 否 | 允许 | 是 |
| 托管工作区 | `workspace.managed_write` | 创建或覆盖工作区文件，二进制可选 base64 | 否 | 否 | 允许 | 是 |
