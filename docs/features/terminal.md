# 受控命令控制台（终端）

> 对标：Octop `api/routers/terminal` + `infra/agents/workspace`。
> 状态：**已实现受控版**（白名单命令 + 每次独立容器 + 审计；**不是**任意 shell，
> 也**不是**跨命令保留状态的 REPL）。
> 设计稿：[gap-closing-plan.md](gap-closing-plan.md) §6.4（高风险项）。

## 1. 为什么不是完整 REPL

完整交互式终端要把执行器从「一次调用一个容器」改成「长驻会话 + 双向 stdin +
可写工作区」。其中「宿主可写挂载」会新增一条容器逃逸之外的持久化篡改面。
本轮按确认只做**受控命令控制台**：

- 命令之间**不保留工作区状态**（每次都是干净的容器）；
- 工作区仍只读，不提供宿主机可写挂载；
- 没有 stdin 通道、没有任意 shell。

## 2. 白名单

`pwd ls cat head tail wc grep find du df file stat sort uniq cut tr echo env uname whoami id date`

校验流程：

1. 命令长度 ≤ 500；
2. 出现 `; & | ` $ > <` 或换行 → 422（**不做**「引号里算安全」的猜测）；
3. `shlex.split` 解析，取 `argv[0]` 的 basename 查白名单；
4. 每个 token 用 `shlex.quote` 拼回去，再交给执行器（`sh -lc`）——
   用户原文永远不会直接进 shell；
5. 超时 0.5–10 秒（默认 5），镜像固定为 `EXECUTOR_IMAGE`。

## 3. 接口

| 端点 | 权限 | 说明 |
|---|---|---|
| `GET /api/v1/terminal/commands` | `read` | 白名单与上限 |
| `POST /api/v1/terminal/exec` | `write:agents` | `{command, timeout_seconds?}` → stdout/stderr/exit_code/duration |

审计：`terminal.exec`（allow / deny 都记），只记命令前 200 字符，不记输出。
隔离执行器未启用时返回 501，不降级到宿主 `subprocess`。

## 4. 前端

工作区侧栏「终端」页（`frontend/src/pages/TerminalPage.tsx`）：

- 输入命令、Enter 执行；输出按命令分组显示 stdout/stderr/exit code/耗时；
- 顶部说明「不是任意 shell、状态不保留、每次独立容器」；
- 白名单做成可点的 chip，避免用户猜。

## 5. 边界

- **不做任意 shell / 不挂可写工作区**：这是本功能的核心安全边界。
- **不做跨命令状态**：`cd` 不会生效（每次新容器）；需要状态请用产物或 Agent。
- **不做 stdin / 交互式程序**：`vim`、`top`、`python` 这类不在白名单。
- **不读宿主文件**：容器内路径；`/workspace` 只读挂载。
- **不做会话持久化**：刷新页面只清空本地输出，服务端不存终端历史。

## 6. 测试

`backend/tests/test_terminal.py`（16 条）：

- 目录列出白名单；白名单命令成功执行（假执行器捕获实际命令串）；
- 参数逐 token 引用（`cat "a b.txt"` → `cat 'a b.txt'`）；
- 8 种危险/未知命令（`rm`、解释器、`;`、管道、`$()`、重定向、反引号、换行）全部 422；
- 超时夹取；viewer 403；执行与拒绝都写审计；执行器未启用 501。
