# 为 Agent 配置额外工具

后端启动时向默认租户注册七个内置工具。初始状态下没有可执行的操作。原来的 `shell.exec` 模式、其他工具的网络策略以及团队托管工作区的边界保持独立。

## 启用与撤销

1. 在运行 Prism 后端的主机上，把下面的 JSON 作为环境变量 `PRISM_TOOL_SCOPES` 的值。将 `AGENT_ID` 换成目标 Agent 的 ID，只保留需要的操作。路径以运行后端的计算机为准。不要把配置放在 Agent 能编辑的目录中。
2. 重新启动使用此配置的后端进程。多进程部署需要让所有实例加载相同的值。
3. 到 Agent Studio 的「工具与策略」中，搜索工具全名，检查允许的操作名和版本，再单独授权。全局允许和通配允许都不能用于这七个工具。没有配置时，工具处显示拦截原因。
4. 在普通 Agent 对话里发起操作。审批时核对工具名、操作名和参数。每次调用都必须审批。团队托管工作区不下发这些工具。
5. 撤销时可在 Studio 拒绝该工具，或移除预设并重启所有后端实例。审批重放时会重新检查授权和操作版本。撤销不回滚已完成的写入，也不会终止已经运行的进程。

## Windows 示例

示例中的程序和目录必须存在。只授予经审查的目标。服务示例查询名为 PrismDemo 的服务，系统配置示例仅查询时区。安装示例会实际修改项目依赖，仅用于可信项目。

```json
{
  "AGENT_ID": {
    "filesystem.external": {
      "design-docs": {"root": "D:/Shared/Design", "access": "read"}
    },
    "filesystem.private": {
      "writing-guide": {"file": "D:/Personal/writing-guide.txt"}
    },
    "host.exec": {
      "node-version": {"cwd": "D:/Trusted", "argv": ["C:/Program Files/nodejs/node.exe", "--version"]}
    },
    "system.config": {
      "timezone": {"cwd": "D:/Trusted", "argv": ["C:/Windows/System32/tzutil.exe", "/g"]}
    },
    "package.install": {
      "demo-ci": {
        "cwd": "D:/Trusted/Demo",
        "argv": ["C:/Program Files/nodejs/node.exe", "C:/Program Files/nodejs/node_modules/npm/bin/npm-cli.js", "ci", "--ignore-scripts", "--no-audit", "--no-fund"]
      }
    },
    "service.manage": {
      "demo-status": {"cwd": "D:/Trusted", "argv": ["C:/Windows/System32/sc.exe", "query", "PrismDemo"]}
    },
    "network.access": {
      "docs": {"url": "https://example.com/"}
    }
  }
}
```

## 范围和限制

- 每个预设名由 1 至 60 个字母、数字、下划线、点或连字符组成。模型从工具参数的 `operation` 枚举中选取带版本后缀的名称。修改目标、参数或权限后，旧版本失效。单个工具的预设格式错误时，该工具的预设整体停用。
- `filesystem.external` 只访问已有 UTF-8 文本文件。传入相对路径 `path`，用斜杠分隔。仅 `access` 为 `edit` 时可传入 `text` 覆盖全文，空字符串会清空文件。文件上限为 128 KiB。请对重要文件保留备份。
- `filesystem.private` 只能读取逐个指定的 UTF-8 文件，大小上限相同。读取内容可能进入对话、模型上下文及工具记录。不要授权密钥、凭据或无关个人信息。
- `network.access` 仅接受预设的 HTTPS 资源，复用平台抓取开关、出口检查和响应大小限制。该工具不能为 Shell 开启网络，也不限制已有的浏览器或其他联网工具。
- `host.exec`、`system.config`、`package.install` 和 `service.manage` 分别授权，底层均按管理员固定的可执行文件、参数数组和工作目录启动进程。工具名称不限制程序本身的能力。服务启动和停止、系统配置修改等需分别配置对应的管理程序及固定参数。
- 这些进程使用后端服务账户权限，**不受工作目录沙箱约束**。请用最小权限账户，只配置受信任的程序、工作目录和依赖。禁止将可被 Agent 替换的脚本、插件、项目配置或安装钩子作为可信输入。不要把敏感数据写入参数或程序输出。程序和工作目录使用真实绝对路径，禁止批处理文件。命令不经过 shell 插值，模型不能追加参数。
- 进程执行时限 110 秒，合并输出上限 64 KiB。超限时终止直接启动的进程，不保证结束其所有子进程。常驻服务应使用可迅速返回的服务管理命令。
