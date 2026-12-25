# 第三、四批开发工具

后续新增的 [本地 API 测试工具包](api-lab.md) 可在回环地址启动模拟接口、发送请求、执行断言并生成测试报告。下文的离线限制适用于原有 API 契约检查组。

## 工具中心与授权

注册后按任务选用浏览器页面检查、网站设计审查、已绑定窗口操作、桌面布局分析、构建日志与环境、源码静态分析、Git 历史分析、SQLite 数据分析、API 契约检查九个工具包。浏览器和 Git 分别沿用已有开关。其他离线工具要求当前 Agent 的有效项目授权，输出文件还需要编辑权限。授权仅提供调用资格，不保证每轮全部加载。

### Windows 绑定

请从 Agent 对话发起已绑定窗口操作。审批依赖对话运行的检查点，单独的工具调用接口会明确拒绝，避免生成不可恢复的审批单。下表中前 13 个窗口工具都需要额外的 binding 参数。

可选依赖见 `backend/requirements-window.txt`。窗口工具只支持 Windows 桌面交互会话。管理员在后端进程环境中配置 `PRISM_BOUND_WINDOW`，内容为 `agent_id:pid:start_ms:hwnd`。其中 start_ms 是目标进程创建时间的 Unix 毫秒整数（截断小数），hwnd 是顶层窗口句柄的十进制整数。只允许一个绑定。所有 13 个窗口工具均要求额外传入相同的 `binding`，逐次审批，执行时复查进程、窗口和 Agent。未配置时拒绝调用。不要将此值当作鉴权凭据。进程退出后请撤销配置，窗口句柄可能在同一进程内复用。操作仅限窗口状态、尺寸、位置和原生子控件元数据。异步状态变化返回 requested，可用 window_info 复核。

### 参数示例

| 任务 | 调用 | 参数 |
|---|---|---|
| 查页面溢出 | `browser.web_overflow` | `{}` |
| 读取测试摘要 | `shell.junit` | `{"path":"reports/junit.xml"}` |
| 估算模块影响 | `code.impact` | `{"paths":["main.py","rules.py"],"module":"rules"}` |
| 统计 Git 分歧 | `git.divergence` | `{"repo":"sample","base":"1a2b3c4","revision":"HEAD"}` |
| SQLite 汇总 | `database.group_sum` | `{"path":"demo.db","table":"orders","field":"region","measure":"amount"}` |
| 离线校验 | `api.validate` | `{"paths":["schema.json","sample.json"]}` |

校验仅支持 type、properties、required、items、布尔 additionalProperties 和描述字段。OpenAPI 报告按直接声明读取，不展开引用。静态分析不跟踪动态导入、别名调用和运行时分派。Git 列表最多 100 条，SQLite 普通报表最多 100 行。离线开发工具输入总计 4 MiB，Python 单个源码文件最多 512000 字节，桌面分析总计 16 MiB。窗口工具以外的 12 个 desktop 工具使用本地输入或显式坐标，无需窗口绑定。

## 工具清单


按任务选择工具包，逐个工具仍受网关策略约束。下表是源码清单，实际可见范围取决于部署开关、平台与授权。无需 Docker。

- 浏览器工具沿用当前 Agent 的浏览器会话和站点范围。固定页面检查不接受脚本、网址或表单值。仅分析当前主文档，不自动打开链接或下载资源。结果是有上限的样本。
- Windows 窗口操作默认关闭。需管理员绑定指定 Agent 和进程窗口，逐次审批。不能启动程序、发送按键、读取剪贴板或操作其他应用。离线控件清单为 JSON 数组，每项包含唯一 id，可用 parent、role、name、tab、bounds、enabled。矩形列表按底层到顶层排列，每项为 [x,y,width,height]。
- Shell 组分析已有日志、清单及工具可用性，不执行清单脚本。日志可能包含敏感信息，仅授权已清理文件。代码分析主要支持 Python，静态分析仅提供线索。模块图使用所选文件的文件名作为模块名。
- Git 沿用仓库授权，repo 为仓库标识，提交参数仅接受 HEAD 或十六进制提交 ID，路径为仓库相对路径。SQLite 仅分析非 WAL 离线副本，无法连接外部数据库。
- API 仅处理可信本地 OpenAPI 3 JSON、JSON 样本和基础类型约束。validate 的 paths 先放 Schema 再放样本。mock 导出响应示例文件，不启动网络服务。不会解析远程引用或发送请求。

## browser（20）

| 工具 | 说明 | 必填参数 |
|---|---|---|
| `browser.tabs` | 当前会话标签页来源和活动状态 | — |
| `browser.page_info` | 页面标题语言及视口 | — |
| `browser.headings` | 标题层次与跳级 | — |
| `browser.landmarks` | 语义区域分布 | — |
| `browser.forms` | 表单结构不含字段值 | — |
| `browser.labels` | 缺少关联标签的可见控件 | — |
| `browser.buttons` | 按钮可用性与可见状态 | — |
| `browser.links` | 链接文字与目标来源分类 | — |
| `browser.downloads` | 可下载链接清单 | — |
| `browser.tables` | 表格行列规模和表头 | — |
| `browser.images` | 图片加载与尺寸异常 | — |
| `browser.alt_missing` | 缺少替代文字的图像 | — |
| `browser.focus_order` | 页面键盘焦点顺序 | — |
| `browser.active_element` | 当前焦点控件及边界 | — |
| `browser.dialogs` | 活动对话框与模态属性 | — |
| `browser.frames` | 内嵌框架尺寸及来源 | — |
| `browser.media` | 媒体播放状态 | — |
| `browser.scroll_areas` | 内部滚动容器和剩余范围 | — |
| `browser.performance` | 页面导航性能时间 | — |
| `browser.resources` | 按类型汇总资源开销 | — |

## web（18）

| 工具 | 说明 | 必填参数 |
|---|---|---|
| `browser.web_colors` | 页面常用前景背景色 | — |
| `browser.web_fonts` | 字体族和字重分布 | — |
| `browser.web_spacing` | 外边距及内边距分布 | — |
| `browser.web_radii` | 圆角样式分布 | — |
| `browser.web_shadows` | 阴影样式分布 | — |
| `browser.web_tokens` | 提取页面设计令牌 | — |
| `browser.web_breakpoints` | 可读样式表媒体查询 | — |
| `browser.web_overflow` | 超出视口的元素 | — |
| `browser.web_sticky` | 固定及吸顶元素定位 | — |
| `browser.web_grids` | 网格容器与分栏 | — |
| `browser.web_flex` | 弹性布局方向与对齐 | — |
| `browser.web_typography` | 标题和段落字号行高 | — |
| `browser.web_contrast` | 纯色文字对比度初检 | — |
| `browser.web_targets` | 小尺寸交互目标 | — |
| `browser.web_fragments` | 页内锚点缺失检查 | — |
| `browser.web_metadata` | 页面摘要和社交分享标签 | — |
| `browser.web_outline` | 重复组件结构统计 | — |
| `browser.web_viewport` | 移动端视口与水平滚动检测 | — |

## desktop（25）

| 工具 | 说明 | 必填参数 |
|---|---|---|
| `desktop.window_info` | 已绑定窗口状态 | — |
| `desktop.controls` | 已绑定窗口原生控件树 | — |
| `desktop.find_control` | 按原生控件类名定位 | class_name |
| `desktop.wait_control` | 等待指定类名控件 | class_name |
| `desktop.focus` | 激活绑定窗口 | — |
| `desktop.move` | 移动绑定窗口 | x y |
| `desktop.resize` | 调整绑定窗口大小 | width height |
| `desktop.minimize` | 最小化绑定窗口 | — |
| `desktop.maximize` | 最大化绑定窗口 | — |
| `desktop.restore` | 还原绑定窗口 | — |
| `desktop.center` | 居中绑定窗口 | — |
| `desktop.tile` | 绑定窗口左右半屏布局 | side |
| `desktop.dpi` | 绑定窗口缩放和显示器范围 | — |
| `desktop.changed_region` | 两份桌面截图变化范围 | paths |
| `desktop.sample_color` | 截图指定坐标取色 | path x y |
| `desktop.contrast` | 截图采样两点对比度 | path x y x2 y2 |
| `desktop.locate_color` | 在截图定位颜色范围 | path color tolerance |
| `desktop.scale_point` | 逻辑坐标转设备像素 | x y dpi |
| `desktop.monitor_map` | 导出屏幕布局覆盖及间隙 | rects |
| `desktop.hit_test` | 按层叠顺序定位矩形控件 | rects x y |
| `desktop.overlap` | 计算遮挡面积和占比 | rects |
| `desktop.tab_sequence` | 导出控件清单的键盘遍历顺序 | path |
| `desktop.accessibility` | 控件清单无名称交互项 | path |
| `desktop.ui_diff` | 对比两份控件清单位置与状态 | paths |
| `desktop.ui_tree` | 从控件清单构建层级 | path |

## shell（18）

| 工具 | 说明 | 必填参数 |
|---|---|---|
| `shell.log_tail` | 日志尾部窗口 | path lines |
| `shell.log_errors` | 日志错误和异常行 | path |
| `shell.log_levels` | 日志级别分布 | path |
| `shell.log_search` | 日志字面搜索 | path needle |
| `shell.log_timeline` | 按分钟汇总日志行 | path |
| `shell.log_repeat` | 高频重复日志样式 | path |
| `shell.tracebacks` | Python异常堆栈定位 | path |
| `shell.junit` | JUnit失败用例与耗时 | path |
| `shell.coverage_report` | 解析覆盖率XML低覆盖文件 | path |
| `shell.npm_dependencies` | npm直接依赖分组 | path |
| `shell.npm_engines` | npm运行时版本约束 | path |
| `shell.npm_workspaces` | npm工作区声明 | path |
| `shell.lock_versions` | npm锁文件多版本依赖 | path |
| `shell.python_requirements` | 依赖清单版本固定情况 | path |
| `shell.python_project` | pyproject构建和入口点 | path |
| `shell.cargo_manifest` | Cargo目标和功能声明 | path |
| `shell.env_names` | 环境模板变量名差异不返回值 | paths |
| `shell.path_tools` | 检查固定开发程序是否可用 | — |

## code（25）

| 工具 | 说明 | 必填参数 |
|---|---|---|
| `code.imports` | Python静态导入 | path |
| `code.call_graph` | Python函数调用边 | path |
| `code.complexity` | Python函数分支复杂度估计 | path |
| `code.docstrings` | Python公开定义文档缺口 | path |
| `code.signatures` | Python函数签名 | path |
| `code.inheritance` | Python类继承关系 | path |
| `code.decorators` | Python装饰器引用 | path |
| `code.exceptions` | Python异常处理与抛出类型 | path |
| `code.async_points` | Python异步等待位置 | path |
| `code.unused_imports` | Python未引用导入候选 | path |
| `code.long_functions` | 按行数列出过长函数 | path lines |
| `code.duplicates` | Python重复函数体候选 | paths |
| `code.module_graph` | Python多文件导入图 | paths |
| `code.cycles` | Python模块循环导入 | paths |
| `code.impact` | Python变更模块上游引用 | paths module |
| `code.tests` | Python测试函数清单 | path |
| `code.assertions` | Python断言位置 | path |
| `code.todos` | 源码待办注释索引 | path |
| `code.metrics` | 源码行与注释统计 | path |
| `code.outline` | Python模块公开接口Markdown | path |
| `code.ast` | Python语法树节点直方图 | path |
| `code.json_format` | 格式化JSON副本 | path |
| `code.toml_check` | 验证TOML并列出顶层键 | path |
| `code.patch_summary` | 统一差异文件增删统计 | path |
| `code.whitespace` | 源码空白和行尾诊断 | path |

## git（18）

| 工具 | 说明 | 必填参数 |
|---|---|---|
| `git.current` | 当前分支名 | repo |
| `git.head_id` | 当前提交ID | repo |
| `git.parents` | 提交及直接父节点 | repo revision |
| `git.merge_base` | 两提交共同祖先 | repo base revision |
| `git.divergence` | 两提交独有提交数 | repo base revision |
| `git.range_log` | 两提交之间的提交记录 | repo base revision |
| `git.range_stats` | 两提交增删行数 | repo base revision |
| `git.range_files` | 两提交路径和状态差异 | repo base revision |
| `git.renames` | 两提交间重命名候选 | repo base revision |
| `git.directory_stats` | 按目录统计变更占比 | repo base revision |
| `git.contributors` | 作者提交频次 | repo |
| `git.merges` | 合并提交清单 | repo |
| `git.roots` | 初始提交清单 | repo |
| `git.recent_branches` | 最近更新的本地分支 | repo |
| `git.contains` | 包含提交的本地分支 | repo revision |
| `git.tag_points` | 指向提交的标签 | repo revision |
| `git.file_history` | 路径提交历史 | repo path |
| `git.index_modes` | 暂存区模式与对象 | repo |

## database（25）

| 工具 | 说明 | 必填参数 |
|---|---|---|
| `database.views` | SQLite视图清单 | path |
| `database.triggers` | SQLite触发器及关联表 | path |
| `database.index_inventory` | SQLite全库索引分布 | path |
| `database.encoding` | SQLite编码和用户版本 | path |
| `database.integrity` | SQLite完整性详细检查 | path |
| `database.fk_check` | SQLite外键违规检查 | path |
| `database.relationships` | SQLite普通表关系图 | path |
| `database.primary_key` | SQLite复合主键顺序 | path table |
| `database.defaults` | SQLite列默认值声明 | path table |
| `database.generated` | SQLite生成列清单 | path table |
| `database.unique_keys` | SQLite唯一索引列 | path table |
| `database.null_counts` | SQLite各列空值计数 | path table |
| `database.distinct_count` | SQLite列基数 | path table field |
| `database.frequencies` | SQLite列高频值 | path table field |
| `database.duplicates` | SQLite重复值及次数 | path table field |
| `database.range` | SQLite列最小最大值 | path table field |
| `database.numeric` | SQLite数值列统计 | path table field |
| `database.types` | SQLite实际存储类型分布 | path table field |
| `database.lengths` | SQLite文本长度统计 | path table field |
| `database.blank` | SQLite空白文本计数 | path table field |
| `database.top` | SQLite最大值排序样本 | path table field |
| `database.bottom` | SQLite最小值排序样本 | path table field |
| `database.histogram` | SQLite数值等宽直方图 | path table field |
| `database.group_sum` | SQLite分组求和 | path table field measure |
| `database.search` | SQLite按列字面子串查找 | path table field needle |

## api（20）

| 工具 | 说明 | 必填参数 |
|---|---|---|
| `api.summary` | OpenAPI版本与端点数 | path |
| `api.operations` | OpenAPI操作清单 | path |
| `api.tags` | OpenAPI标签分组 | path |
| `api.parameters` | OpenAPI参数位置与必填性 | path |
| `api.request_types` | OpenAPI请求内容类型 | path |
| `api.responses` | OpenAPI响应码清单 | path |
| `api.deprecated` | OpenAPI废弃接口 | path |
| `api.operation_ids` | OpenAPI缺失或重复操作ID | path |
| `api.path_params` | OpenAPI路径模板一致性 | path |
| `api.local_refs` | OpenAPI文档本地引用核对 | path |
| `api.models` | OpenAPI模型字段统计 | path |
| `api.required` | OpenAPI模型必填字段 | path |
| `api.enums` | OpenAPI枚举字段清单 | path |
| `api.examples` | OpenAPI显式响应示例 | path |
| `api.diff` | 两版OpenAPI路径与操作差异 | paths |
| `api.mock` | 从OpenAPI示例导出离线响应集 | path |
| `api.markdown` | 导出OpenAPI接口目录 | path |
| `api.validate` | 核对本地JSON样本与基础Schema | paths |
| `api.json_diff` | JSON样本变化路径 | paths |
| `api.infer` | 从JSON样本生成基础Schema | path |
