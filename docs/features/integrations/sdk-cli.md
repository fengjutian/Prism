# Python SDK 与 CLI

> 对标对象：Octop「SDK / CLI」（V1.0 Platform，提前到 V0.4 做）
> 状态：**已实现**（只依赖标准库；覆盖 Agent / 对话 / 运行 / 用量 / 凭据）
> 目标版本：V0.4

## 1. 问题

平台只有 REST + 前端。要让「脚本里跑一次 Agent」「CI 里查一次用量」「运维轮换凭据」
变成可编排的动作，只能手写 `curl`：

- 每个脚本重复拼 URL、Bearer 头、错误信封解析；
- 错误信封里的 `code` / `request_id` 没人处理，排查全靠打印整段 JSON；
- 凭据轮换这类动作要手工抄 id。

## 2. 方案

### 2.1 零依赖

只用标准库（`urllib` + `json` + `argparse`）。自托管场景里，
SDK 为了发几个请求拖进 httpx / requests 是不划算的——依赖越多，版本冲突越多。

### 2.2 传输层可注入

```python
from agent_platform import Client

client = Client("http://localhost:8000/api/v1", "oak_xxx")
client.list_agents()
```

`Client(..., transport=...)` 可以替换成任意 `(method, url, headers, body) -> (status, body)`，
所以测试不需要起服务、也不需要网络。CLI 的测试同理：注入假 client。

### 2.3 错误映射

服务端的统一错误信封被映射成 `ApiError`：

```python
ApiError(status=403, message="策略拒绝该工具调用", code="policy_denied",
         request_id="req_1", details={"reason": "no rule"})
```

`request_id` 直接进异常，排查时不用再从日志里翻。

### 2.4 CLI

```bash
export AGENT_PLATFORM_URL=http://localhost:8000/api/v1
export AGENT_PLATFORM_API_KEY=oak_xxx

agent-platform health
agent-platform agents list
agent-platform agents create --name demo --model gpt-4o-mini
agent-platform chat send --agent <id> --message "你好"
agent-platform runs list --agent <id>
agent-platform usage overview --days 7
agent-platform secrets list
agent-platform secrets put GITHUB_TOKEN        # 值从 stdin 读，避免进 shell 历史
agent-platform secrets rm <secret_id>

# 工作流（V1.0）：DSL 文本直接提交，JSON / YAML 都由服务端解析
agent-platform workflow list
agent-platform workflow validate --file weekly.yaml
agent-platform workflow create --name 周报生成 --file weekly.yaml
agent-platform workflow diagram <workflow_id>
agent-platform workflow run <workflow_id> --input '{"week":"W49"}' --wait
agent-platform workflow executions --status waiting_approval
agent-platform workflow approve <execution_id> --reason "可以发"
agent-platform workflow resume <execution_id>
```

- 默认输出 JSON（`jq` 友好）；`agents list` / `runs list` / `secrets list` /
  `workflow list` / `workflow executions` 输出表格；
- 退出码：`0` 成功、`1` 服务端错误、`2` 参数/输入错误——脚本里能直接分支；
  `workflow run --wait` 在执行为 `failed` 时也返回 `1`；
- 凭据只从环境变量或 `--api-key` 来，不读写任何配置文件；
- `--file -` 从 stdin 读，方便 `cat weekly.yaml | agent-platform workflow create ...`。

### 2.5 安装

```bash
pip install -e sdk/python
```

## 3. 边界（不做什么）

- **不做异步客户端**。同步够用；异步等真有高并发批处理需求再加。
- **不做自动重试**。写操作（发消息、轮换凭据）重试会产生真实副作用，
  重试策略应该由调用方按幂等性自己决定。
- **不做本地状态**。没有缓存、没有会话文件：每条命令一次请求。
- **不做流式**。`chat send` 走非流式端点；流式需要处理 SSE 与断线续传，
  属于下一层能力。
- **不覆盖全部端点**。只封装 Agent / 对话 / 运行 / 用量 / 凭据这些高频动作；
  冷门端点继续用 REST。

## 4. 验证

`backend/tests/platform/test_sdk_cli.py`（11 条）：

- 请求带 Bearer 头、URL 拼接正确、JSON 解析；
- 错误信封映射成 `ApiError`（code / request_id / details）；
- 204 返回 `None`；`create_agent` 只发传了的字段；
- CLI：`agents list` 输出表格；`chat send` 缺会话时先建会话、给了就复用；
  `secrets put` 从参数取值；`secrets list` 不含值；`ApiError` 退出码 1。
