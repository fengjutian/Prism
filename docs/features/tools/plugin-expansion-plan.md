# 插件扩充第二批：接系统、守合规、会画图

> 状态：**已实施**（第一批：`http_request` / `pii_redact` / `chart_card` +
> 宿主渲染兜底修复；第二批：`csv_sql` / `text_diff` / `cron_describe` / `webhook_send`；
> 第三批：`ip_calc` / `url_toolkit` / `path_guard` / 三个技能插件）
> 关联：[plugin-protocol.md](plugin-protocol.md)（协议全文）、
> [plugin-hooks.md](plugin-hooks.md)（钩子协议）、
> [tool-expansion-plan.md](tool-expansion-plan.md)（内建工具补齐）

## 1. 为什么是这三个

第一批 10 个内置插件是**协议示例**：CSV、正则、Base64、哈希、UUID、时间戳。
它们证明「清单能发现、子进程能跑、结果能画」，但都停在「文本进、文本出」。
真正卡住插件生态的是三个洞：

| 洞 | 现状 | 这一批怎么补 |
|---|---|---|
| **只能读，不能写** | `web_fetch` 只有 GET、只抽正文（`web_tools.py:472`），平台没有通用的带 body 的请求 | `http_request`：REST 调用，白名单 + 显式开关 |
| **合规没有抓手** | 工具参数与结果原样进上下文、审计、模型，手机号/身份证就这么流出去了 | `pii_redact`：钩子改写参数与结果 |
| **界面只有一张天气卡** | 唯一自带前端的 `weather_card` 实际上**画不出来**（见 §4.3） | `chart_card` + 宿主兜底修复 |

三者分别代表插件系统的三种能力：**进程内的外部调用、治理链上的改写点、展示层的自定义渲染**。
补齐之后，「还能做什么插件」才有参照物——不是再写十个格式化函数。

## 2. `http_request`

### 2.1 契约

```jsonc
// 入参
{
  "method": "POST",                       // GET/HEAD/POST/PUT/PATCH/DELETE
  "url": "https://api.example.com/items", // 只接受 http/https
  "query": {"page": "1"},                 // 可选，拼到 query string
  "headers": {"X-Trace": "abc"},          // 可选，字符串键值
  "json_body": {"name": "张三"},          // 与 body 二选一
  "body": "raw text",                     // 可选，≤ 32 KB
  "dry_run": false                        // 只回显请求，不发网络
}

// 正常返回
{
  "status": 200, "url": "https://api.example.com/items?page=1",
  "content_type": "application/json", "size": 123,
  "json": {"items": []},                  // 能解析成 JSON 时给 json，否则给 text
  "truncated": false
}
```

### 2.2 安全边界（这一节是这个插件的全部价值）

一条 `http_request` 调用 = 以宿主身份发起一次出站请求。放开了就是 SSRF 跳板，
所以默认是**关死**的：

| 约束 | 规则 | 为什么 |
|---|---|---|
| 主机白名单 | 配置项 `allowed_hosts`（换行/逗号分隔），**默认空 = 一个都不许发** | 不配就不能用，比「默认放开再让人收紧」安全一个数量级 |
| 通配 | `*.example.com` 只匹配子域，`example.com` 要单独写 | 避免 `*.example.com` 误伤裸域，也避免写成 `*` |
| 端口 | 条目可带 `:8080`；不带端口表示任意端口 | 只按 host 匹配会让「同机不同端口」的内网服务被顺带打通 |
| 私网 | 解析出的**任一** IP 落在 loopback/私网/链路本地/保留段就拒绝；`allow_private_networks=true` 才放行 | 挡住 `169.254.169.254` 这类元数据端点与内网扫描 |
| scheme | 只接受 `http` / `https`；拒绝 `file:`、`gopher:`、带 userinfo 的 URL | `urllib` 支持不少奇怪 scheme，这里只放行两种 |
| 重定向 | **不跟随** 3xx，原样返回 status + `Location` | 跟随重定向等于绕过白名单：允许的域可以 302 到任意地方 |
| 写方法 | POST/PUT/PATCH/DELETE 需要 `allow_write_methods=true` | 读接口和写接口的风险不是一回事，同意一次不等于同意全部 |
| 请求头 | 丢弃 `Host`/`Content-Length`/`Transfer-Encoding`/`Connection`；键值里有 CR/LF 直接拒绝 | 头注入会把一次请求变成两次 |
| 大小 | 请求体 ≤ 32 KB；响应最多读 `max_response_bytes`（默认 32 KB），超出置 `truncated` | 插件结果另有 64 KB 上限（`PLUGIN_MAX_OUTPUT_BYTES`），先在这里截一刀 |
| 超时 | socket 超时 20s，插件 `timeout_seconds=30` | 比默认 10s 宽一点，但不能把一个 Agent 轮次拖死 |

**已知限制（写清楚，不假装没有）**：域名预检用 `socket.getaddrinfo` 解析一次、
`urllib` 真正连接时再解析一次，两者之间存在 DNS rebinding 窗口。要彻底堵住得
固定 IP 再发请求（改 Host 头与 TLS SNI），本轮不做——白名单 + 私网拒绝已经把
「模型随手打内网」挡在门外，剩下的风险需要攻击者控制 DNS，属于另一个量级。

### 2.3 配置项

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `allowed_hosts` | text | 空 | 换行或逗号分隔；空表示禁止一切请求 |
| `allow_write_methods` | boolean | `false` | 是否允许 POST/PUT/PATCH/DELETE |
| `allow_private_networks` | boolean | `false` | 是否允许私网/回环地址（对接内网系统时才开） |
| `max_response_bytes` | number | 32768 | 响应最多读多少字节 |

### 2.4 `dry_run` 不是玩具

`dry_run=true` 只做校验与回显（method、最终 URL、头名、body 字节数），不发网络。
两个用途：

1. 模型可以先确认 URL 拼对了再真发；
2. 内置供给的冒烟测试必须是**离线、确定性**的——测试机不一定有外网，
   拿 `example.com` 真发一次会让 CI 变成看天吃饭。

### 2.5 失败语义

- 白名单没配 / host 不匹配 / 私网 / 非法 URL / 写方法未开 → `{"ok": false, "error": "..."}`
  （平台转成 `tool_execution_failed`，不抛栈）；
- HTTP 4xx/5xx **不是插件失败**：照常返回 `status` 与响应体，让模型自己判断；
- 超时、DNS 失败、TLS 失败 → `ok:false`，带可读原因。

### 2.6 不做的

- **不做通用代理**：不转发任意头、不跟随重定向、不缓存；要更强隔离用 `executor`；
- **不存凭据**：插件配置里没有 `secret` 类型（见 §6），所以不能放 API Key；
  需要鉴权的系统，要么走 MCP，要么等 secret 引用落地；
- **不做重试**：重试是调用方（模型或工作流）的决定，插件里藏重试会让一次调用变成 N 次。

## 3. `pii_redact`（hook）

### 3.1 为什么用钩子而不是工具

脱敏的价值在于**默认每一条都过**，而不是「模型记得调用一次」。钩子挂在
`before_tool` / `after_tool` 上，租户启用一次就覆盖所有工具调用；工具做不到这一点。

### 3.2 规则

| 类型 | 正则（近似） | 打码方式 |
|---|---|---|
| 邮箱 | `user@host.tld` | 首字符 + `***@host.tld` |
| 手机号 | 中国大陆 11 位，可带 `+86` | `138****5678` |
| 身份证 | 18 位，末位可为 X | 前 3 + 11 个 `*` + 后 4 |
| 银行卡 | 16–19 位连续数字（在身份证之后匹配） | 前 4 + `*` + 后 4 |
| 敏感键名 | `password` / `secret` / `token` / `api_key` / `authorization` / `cookie` / `credential` | 整个值替换为 `***` |

递归遍历 dict/list/str，深度上限 12；只改字符串值，不改键名、不改数字/布尔。

### 3.3 改写语义

- `before_tool`：返回 `{"ok": true, "arguments": {...}}`，平台用改写后的参数执行；
- `after_tool`：返回 `{"ok": true, "result": {...}}`，脱敏后的结果才进上下文与审计；
- 钩子失败/超时 → **放行**（`plugin_hooks.py` 的既有约定），不会把工具调用打瘫；
- 默认停用：`kind=hook` 的插件装上后还要在本租户 `PUT /tools/plugins/{name}/hook` 启用。

### 3.4 局限

- 钩子**拿不到 `config_fields`**（`plugin_hooks._invoke` 只发 event/plugin/agent/tool/参数），
  所以规则是固定的，不能按 Agent 配「保留后几位」。要可配置得先给钩子补配置信封，
  属于协议变更，本轮不做；
- 只覆盖**工具参数与工具结果**，不碰用户消息正文、模型输出、系统提示词；
- 正则是启发式：会误伤「恰好 18 位」的订单号，也会漏掉带空格的卡号。
  它是**降低泄露面**的附加检查，不是合规认证。

## 4. `chart_card`

### 4.1 数据契约

```jsonc
// 入参
{
  "kind": "bar",                                  // bar / line / pie
  "title": "各渠道转化率",
  "labels": ["自然搜索", "投放", "私域"],
  "series": [{"name": "转化率", "values": [12.3, 8.8, 15.1]}],
  "show_values": true
}

// 结果（工具只做校验与归一化，不做绘制）
{
  "data": {"kind": "bar", "title": "...", "labels": [...], "series": [...], "show_values": true},
  "points": 3
}
```

限制：`labels` 1–50 个；`series` 1–6 条；每条 `values` 长度必须等于 `labels`；
数值必须是有限数；`title` ≤ 200 字。超限直接 `ok:false`——画不下的图不如早报错。

### 4.2 渲染

`ui/dist/index.js` 单文件 ESM，`setup(host)` 里注册渲染器 `chart_card`，
用宿主提供的 `React.createElement` 画 SVG（柱/折线/饼图 + 图例 + 数值），
不依赖任何图表库，也不需要构建。样式全部内联。

**渲染器名必须等于插件名**——这是宿主的约定：工具结果里的 `renderer` 对自带前端的
插件是空串，前端按工具名兜底（§4.3）。

### 4.3 顺带修掉的宿主 bug

`weather_card` 装上后**从来没画出过卡片**，两个原因叠在一起：

1. **结果里没有 renderer 名**：`plugins.py:457-459` 对 `ui.entry` 插件把
   `renderer` 置空，注册时 `config` 里也就没有 `renderer`；`tool_gateway._renderer_of`
   返回空串，前端 `usePluginRenderer(tool, meta, "")` 直接返回 `undefined`，
   永远走内置 JSON 渲染。**修法**：`ToolResultView` 用 `renderer || tool` 去查插件渲染器
   （`toolRenderers.tsx`），让「renderer 名 = 插件名」成为显式约定，也顺带救回
   已经注册过、config 里没有 renderer 的老工具行。
2. **`jsx` 的 children 用错位置**：`jsx(type, props, key)` 的第三个参数是 `key`，
   不是 children。`weather_card` 写的是 `jsx("div", {style}, "🌤️")`，
   结果 key 变成了 `"🌤️"`，文字一个都没渲染。**修法**：children 放进 `props.children`。

`chart_card` 直接用 `React.createElement`，从根上绕开这个坑。

## 5. 统一约束（沿用协议，不新增）

- **只用标准库**：插件由 `python main.py` 启动，PATH 上的解释器不保证装了后端依赖；
  引第三方库会让「装上就能跑」变成「先配环境」；
- stdout **只允许一行 JSON**，日志走 stderr；
- 结果 ≤ `PLUGIN_MAX_OUTPUT_BYTES`（64 KB）；
- 拿不到主进程环境变量，所以不能读数据库、不能读模型 Key；
- 冒烟测试必须离线：`http_request` / `webhook_send` 用 `dry_run`，其余用纯函数输入。

## 6. 结构性问题（这批不解决，但要说清楚）

1. **`config_fields` 没有 `secret` 类型**。要鉴权的插件（HTTP Bearer、数据库、邮件）
   只能把密码明文写进 `agent_tool_configs`。这是插件生态最大的天花板：先有
   `secret` 引用，才有「接内部系统」的插件。
2. **插件没有平台身份**。信封里只有 `agent_id`，没有 token，所以读不了知识库、
   记忆、产物。插件只能对外，不能对内。
3. **一次调用一个进程**。有状态、长连接、重依赖的场景（浏览器会话、连接池）
   应该走 MCP，不是插件。

## 7. 验收

| 层级 | 断言 |
|---|---|
| 清单 | 目录名 = 清单名；版本 `X.Y.Z`；`chart_card` 的 `ui.entry` 在 `ui/` 下 |
| 供给 | 市场条目 ≥ 22；三种 kind 仍齐全；每个工具插件有冒烟参数 |
| `http_request` | `dry_run` 不触网且回显 method/URL；非 http(s) scheme → `ok:false`；白名单为空 → 拒绝；`127.0.0.1` 未开私网 → 拒绝 |
| `pii_redact` | 邮箱/手机/身份证/银行卡被打码；`password` 等键的值变 `***`；嵌套结构中的字符串同样处理；原值不出现在输出里 |
| `chart_card` | 正常数据回 `data`；`values` 长度与 `labels` 不符 → `ok:false`；点数超限 → `ok:false` |
| `csv_sql` | 只读 SELECT 能跑；写语句被 `query_only` 拒绝；`max_rows` 生效 |
| `text_diff` | 相同输入 `identical=true`；增删计数正确；超长输出置 `truncated` |
| `cron_describe` | `0 9 * * 1-5` 的下次运行落在工作日 09:00；非法表达式 `ok:false` |
| `webhook_send` | `dry_run` 按 format 生成载荷且不触网；非 http(s) → `ok:false`；私网默认拒绝 |
| 宿主 | `ToolResultView` 在 `renderer` 为空、插件目录里有 `ui.entry` 时按工具名找渲染器；找不到仍退回 JSON |

测试落在 `backend/tests/integrations/test_builtin_plugins.py`（供给 + 行为）
与 `frontend/src/features/chat/messages/toolRenderers.test.ts`（兜底）。

## 8. 第二批补充：数据、对比、定时、通知

这一批只做**不依赖 secret** 的四个：能马上用、能离线测、失败面小。

### 8.1 `csv_sql`

CSV 灌进内存 SQLite，跑一条只读 SELECT——比 `csv_to_json` 高一个量级，
也是「没有 pandas 也要做分析」的最小路径。

```jsonc
{"csv": "city,sales\n北京,12\n上海,30\n", "query": "SELECT city, sales FROM data ORDER BY sales DESC"}
// →
{"columns": ["city", "sales"], "rows": [["上海", 30], ["北京", 12]], "row_count": 2, "truncated": false}
```

- 列名取首行（`has_header=true`），做去重与引号转义；重名加 `_2` 后缀；
- **类型推断**：整列都能解析成整数 → `INTEGER`，都能解析成浮点 → `REAL`，
  否则 `TEXT`；空串写 `NULL`。不推断会让 `WHERE sales > 20` 按字符串比较；
- **强制只读**：`PRAGMA query_only=ON`，`INSERT/UPDATE/DELETE/DDL` 直接报错，
  不靠「关键字黑名单」；
- 单条语句（SQLite 的 `execute` 本来就不接受多条）；`max_rows` 控制返回行数
  （配置项，默认 200），多取一行判断 `truncated`；
- 输入 ≤ 1 MB，超了直接失败——插件结果本来就只有 64 KB。

### 8.2 `text_diff`

```jsonc
{"before": "a\nb\n", "after": "a\nc\n", "context": 3}
// →
{"diff": "--- before\n+++ after\n@@ -1,2 +1,2 @@\n a\n-b\n+c\n",
 "added": 1, "removed": 1, "identical": false, "truncated": false}
```

`difflib.unified_diff`，输出上限 20000 字符（超出置 `truncated`）。
渲染器用 `text`，前端的 text 视图已经做转义——不把 diff 当 HTML 画。

### 8.3 `cron_describe`

解释 5 段 cron、给出接下来几次运行时间，配合内建的 `cronjob.*` 用：

```jsonc
{"expression": "0 9 * * 1-5", "count": 3}
// →
{"expression": "0 9 * * 1-5", "description": "每周一至周五 09:00",
 "next_runs": ["2026-12-08T09:00:00", "..."], "valid": true}
```

- 支持 `*`、`*/n`、`a-b`、`a-b/n`、逗号列表、月份/星期英文缩写；
- 星期 0/7 都表示周日；**日与星期同时受限时按 cron 的 OR 语义**；
- 时区就是**服务端本地时区**（插件拿不到租户时区，也不该假装拿得到）；
- 向前扫描上限 3 年，找不到就报「该表达式在未来 3 年内没有运行时间」，
  避免一个 `0 0 31 2 *` 把插件拖到超时；
- 描述是**有限模板**：命中常见形状就说人话，不命中就说「自定义计划」，
  不硬编一个半吊子的自然语言生成器。

### 8.4 `webhook_send`

把一条消息推到群机器人，省掉「为了发通知去写一个 MCP」。

```jsonc
{"text": "夜间巡检完成：3 个任务通过", "dry_run": false}
// →
{"status": 200, "format": "dingtalk", "delivered": true, "response": "{\"errcode\":0}"}
```

| 配置 | 说明 |
|---|---|
| `webhook_url` | 必填；URL 由**人**填，模型看不到也改不了 |
| `format` | `raw` / `dingtalk` / `feishu` / `slack` / `wecom`，按各家机器人载荷包装 |
| `allow_private_networks` | 默认 `false`；内网机器人要显式开 |

**为什么不做主机白名单**：`http_request` 的 URL 是模型给的，所以要白名单；
这里 URL 是运维在 Agent 工具配置里填的，模型只能提供正文。SSRF 的入口从
「模型输入」挪回了「运维配置」，和 MCP 服务器地址同一信任级别。私网仍然默认
拒绝——「能配」不等于「默认允许打内网」。

**已知代价**：钉钉/飞书的 webhook URL 自带 token，当前只能明文存进
`agent_tool_configs`（`config_fields` 没有 `secret` 类型，见 §10）。这个插件
是 secret 缺口最直接的受害者，等 secret 引用落地后应改成引用而不是直填。

## 9. 第三批补充：网络计算、URL 与内容型技能

第三批刻意做「小」：两个纯函数工具、一个守门钩子、三个技能包。
它们的共同点是**没有外部依赖、没有凭据**，装上去就能用，失败也只是返回错误。

- **`ip_calc`**：CIDR 的网络/掩码/广播/可用主机范围与归属判断。
  `/31` 按 RFC 3021 当作两个可用地址，`/32` 只有一个；IPv6 没有广播地址。
- **`url_toolkit`**：拆 URL、把 query 展开成对象、合并参数、按需去掉
  `utm_*` / `fbclid` 等跟踪参数，并给出规范化地址。只认 http/https——
  `javascript:`、`data:` 没有共同的规范化语义。
- **`path_guard`**（hook）：在 `local_directory.*` 调用前拦下 `.env`、`.git`、
  `.ssh`、私钥/证书后缀与 `..`。**它是附加检查，不是强制边界**：
  钩子失败会放行，真正的强制约束仍在策略引擎。
- **`code_review` / `sql_review` / `incident_postmortem`**（skill）：只有
  `SKILL.md`，导入后默认停用，租户自己决定要不要启用。它们补的是
  「市场里只有一条技能」的空白，也验证了技能插件的完整链路。

## 10. 后续与已知缺口

| 候选 | 卡在哪 |
|---|---|
| `sql_query` / `smtp_mail` / 带 Key 的 SaaS 插件 | **卡在 secret 类型**——凭据没有安全落点之前不做 |
| `json_to_types` / 图片处理 / PDF 表格抽取 | 长尾，等这一批的真实使用情况再决定 |
| 技能/专家市场打包 | 属于 skill-packages 的范畴，不混进插件目录 |
