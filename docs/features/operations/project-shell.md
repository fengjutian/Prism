# 桌面项目 Shell 工具

在 Agent Studio 授权可信项目目录。只读检测使用目录权限，明确拒绝优先。安装、构建和启动还需选择本机受控执行、保存并测试、分别授权对应工具。无需放行 shell.exec。每次执行都需批准，切换目录、重新保存模式或改变项目清单会使原审批失效。项目脚本拥有本机账户权限，可读写目录外文件并联网。仅在可信项目中使用。

1. shell.capabilities 查看策略与可用条件。shell.environment 和 shell.which 只检查系统类型和常用工具是否存在，不输出环境变量值。
2. shell.project.detect 和 shell.scripts 检查授权根目录中的项目类型、包管理器和 package.json 脚本。
3. shell.install 和 shell.build 面向 Node 网站，按锁文件使用 npm、pnpm、yarn 或 bun。安装禁用生命周期脚本，部分原生依赖需要额外配置。构建使用 build 脚本。
4. shell.port.allocate 临时占用一个回环端口。将 port 传给 shell.dev.start。启动 dev 脚本并传入主机和端口参数，适合 Vite 等支持这些参数的项目。项目代码可以自行改变监听范围。
5. shell.dev.status 返回进程、端口和就绪状态。shell.dev.logs 读取最近输出。shell.dev.stop 使用 service_id 停止该服务。每个 Agent 同时管理一个服务，服务和端口保存在桌面后端单进程中。预览最长 10 分钟，后端退出时执行器结束进程树。切换项目或撤销权限前先停止服务。

安装、构建与启动服务需要从 Agent 对话发起。直接调用工具的调试接口没有可恢复的对话运行，无法完成这些审批。若 Agent 设置了工具绑定清单，还要将需要的工具加入清单。

不接受任意命令、目录、环境变量或 PID。团队托管工作区继续使用原有工具。

## 开发服务维护和后台任务

使用 shell.dev.status 获取 service_id。shell.dev.health 向当前服务的回环地址发送 GET /，仅报告状态码和耗时，不跟随跳转。shell.dev.diagnose 检查退出码、端口状态和常见日志特征，不返回日志原文。shell.dev.restart 接受 service_id，重新审批后在原端口运行当前项目的 dev 脚本，产生新的服务 ID。重启会先停止旧进程，启动失败时不会自动回滚。

shell.task.start 接受 task，可选 build、test、lint 或 typecheck。例如 `{"task":"build"}`。启动需同时具备后台启动和对应脚本的权限，配置了独立审批流的原脚本请直接使用前台工具。重启同样检查原启动和停止权限。执行脚本仍拥有本机账户权限。

shell.task.list 列出当前 Agent 当前授权目录的任务。用返回的 task_id 调用 shell.task.status、shell.task.output、shell.task.wait 或 shell.task.cancel。等待上限 5 秒，超时后可再次查询。每个 Agent 最多同时运行 2 个任务，保留最近 10 个任务及每项最后 32 KiB 合并输出，后端退出时清空。输出可能包含项目敏感信息。授权目录切换前请先停止运行中的服务和任务。

## 验证范围

Windows 上使用不含外部依赖的 npm 临时项目测试离线安装、跳过 postinstall、构建、服务启停和 HTTP 访问。其他包管理器按清单或锁文件生成命令，命令行选项取决于本机版本。端口就绪表示回环地址可建立 TCP 连接，网站内容仍需用浏览器验证。
