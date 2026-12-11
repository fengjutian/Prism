# 联网检索（web_search / web_fetch）

> 状态：**已实现**（`backend/app/services/tooling/builtin/web.py`；默认放行、只读；
> `web_search` 需配置搜索服务后才注册）
> 关联：[browser-automation.md](browser-automation.md)（要交互时用 `browser.*`）、
> [tool-catalog.md](tool-catalog.md)（出厂「联网」目录）

## 1. 问题

平台原有的取资料通道只有两条：知识库（`knowledge_search`）与长期记忆
（`memory_search`）。两者都只覆盖**已经进过平台**的内容。

复刻网站、调研技术选型、核实版本与价格这类任务，答案在公网上。于是实际跑起来
会出现两种坏结果：

1. 模型在同一个空结果上反复检索，把工具轮次烧光，最后只剩一句
   「已达轮次上限，请缩小任务范围」；
2. 换一个模型，它不再检索，直接用训练记忆编一个看起来合理的答案。

这两种都不是「模型不聪明」，是**能力缺口**：没有工具能出去看。

## 2. 方案

新增两个内置只读工具，职责故意拆开：

| 工具 | 做什么 | 不做什么 |
|---|---|---|
| `web_search` | 检索词 → 标题 / 链接 / 摘要 | 不抓正文，不翻页，不做多轮改写 |
| `web_fetch` | 一个 URL → 正文纯文本（有字符上限） | 不执行 JS、不带 Cookie、不跟随 302 |

要点击、填表、登录态、看渲染后的布局，仍然用 `browser.*`——那是执行能力，
默认关闭；这两个工具是**读公开网页**，成本低得多，也不会拉起 Chromium。

配套的两处行为修正：

- `memory_search` / `knowledge_search` 命中 0 条时，结果里带 `hint`：
  明确告诉模型「不要重复同一查询，换通道」。把这件事写进工具结果，比指望
  模型自己意识到可靠。
- `MAX_TOOL_ITERATIONS` 默认值从 4 提到 24：4 轮只够一次问答式检索，
  探索型任务会在「还在查资料」时就把额度烧完，连收尾回答的一轮都不剩。

## 3. 契约

```jsonc
// web_search
{"query": "next.js 16 app router", "limit": 5}
// →
{
  "count": 5,
  "results": [{"title": "...", "url": "https://...", "snippet": "..."}],
  "provider": "tavily",
  "hint": "引用时给出 url；摘要不够就 web_fetch 打开具体页面。"
}
```

```jsonc
// web_fetch
{"url": "https://nextjs.org/docs", "max_chars": 8000}
// →
{
  "requested_url": "https://nextjs.org/docs",
  "url": "https://nextjs.org/docs",
  "final_url": "https://nextjs.org/docs",
  "status": 200, "ok": true, "title": "Docs",
  "chars": 8000, "truncated": true,
  "fetched_at": "2026-12-06T08:42:11.123456+00:00",
  "content_sha256": "9f2c…",
  "text": "...",
  "hint": "这是页面正文。引用时给出 url 与 fetched_at；原文摘录必须能在 text 里搜到。"
}
```

`max_chars` 上限 50000；响应字节上限由 `WEB_FETCH_MAX_BYTES`
控制，超过即截断，不会把一页 2 MB 的 HTML 灌进上下文。

### 证据字段：`fetched_at` 与 `content_sha256`

这两个字段是给**调研证据表**用的，服务端生成，模型传不进来（schema 只有 `url` / `max_chars`）：

| 字段 | 含义 | 为什么不能由模型给 |
|---|---|---|
| `fetched_at` | 服务端抓取时刻（带时区 ISO 8601） | 模型能编日期，编不出平台抓取那一刻的时间 |
| `content_sha256` | **返回的正文**的 SHA-256 | 用于事后核对"当时看到的就是这段"，防止引用被改口 |
| `requested_url` / `final_url` | 想抓的地址 / 实际拿到的地址 | 现在不跟随跳转所以两者相同；保留字段，将来放开跳转时仍有据可查 |

指纹刻意对**抽取后的正文**取，不对原始 HTML：广告位、跟踪参数一变，原始 HTML 的哈希就变，
反而没法核对"这段文字当时在不在"。

## 4. 配置

| 变量 | 默认 | 说明 |
|---|---|---|
| `WEB_FETCH_ENABLED` | `true` | 关掉后 `web_fetch` 不注册 |
| `WEB_FETCH_MAX_BYTES` | `524288` | 单次响应字节上限 |
| `WEB_FETCH_MAX_CHARS` | `20000` | 回灌正文的默认字符上限 |
| `WEB_ALLOWED_HOSTS` | 空 | 逗号分隔的主机后缀白名单；空 = 只拦私网 |
| `WEB_SEARCH_PROVIDER` | 空 | `tavily` / `serper` / `bocha`；**空 = 不注册 `web_search`** |
| `WEB_SEARCH_ENDPOINT` | 空 | 覆盖 provider 的官方地址（自建代理时用） |
| `WEB_SEARCH_API_KEY` | 空 | 搜索服务密钥（环境变量；界面配置走 Secret，见下） |
| `WEB_SEARCH_TIMEOUT_SECONDS` | `15` | 单次搜索 / 抓取超时 |

**没配 provider 就不注册** `web_search`：让模型看见一个永远失败的工具，
只会把轮次浪费在重试上。降级看板（`/api/v1/operations/degradations`）里的
`tools.web` 会报出当前注册了哪几个。

### 4.1 不重启也能配：运行时设置 + Secret

`provider` / `endpoint` 也是**租户级运行时设置**（白名单键：`web_search_provider`、
`web_search_endpoint`），在「设置 → 运行时设置」里改完即刻生效——服务层写完会
重新扫一遍联网工具，`web_search` 当场出现在工具页，不需要改 `.env`、不需要重启。

搜索密钥**不进运行时设置**（凭据不接受那层明文语义）：去「密钥」页新建一条名为
`WEB_SEARCH_API_KEY` 的 Secret，服务端在调用时按名字取。解析顺序：

```text
本租户 Secret(WEB_SEARCH_API_KEY) → 环境变量 WEB_SEARCH_API_KEY
```

两边都没有就不注册工具（而不是注册一个必然 401 的）。运行时设置总开关
`RUNTIME_SETTINGS_ENABLED` 默认关，关着时这一层逐字节等价于读 `Settings`。

## 5. 安全边界

- 抓取复用 `workflows/http_node.fetch_http`：只允许 http/https、拒绝 URL 里的
  userinfo、默认拒绝环回 / 私网 / 链路本地 / 云元数据地址、**不跟随跳转**；
- 出网前过 `data_egress.check_destination("web", origin)`：`DATA_EGRESS_ENABLED`
  打开时，目的地未获授权即 403（与模型调用同一套租户白名单）；
- 密钥不进工具参数、不落库、不出现在错误信息里（上游失败只回状态码）；
- 两个工具都在 `DEFAULT_ALLOWED_TOOLS` 里：没有策略规则时默认放行。
  理由与 `memory_search` 相同——要求每个租户先手工加 allow 规则才能联网，
  实际效果就是「所有 Agent 都不会联网」。显式 deny 仍然生效。

## 6. 测试

`backend/tests/tooling/test_web_tools.py`：

- Tavily / Serper / Bocha 三种响应都能归一化，缺字段的结果被跳过；
- 非 2xx 与超时转成 `tool_execution_failed`，错误信息不含密钥；
- HTML → 正文：丢掉 `script` / `style`，块级标签换行，标题单独抽出；
- `max_chars` 生效且带 `truncated` 标记；
- 私网 / 环回 URL 被拒（`http_blocked`）；
- 未配置 provider 时 `web_search` 不注册、`web_fetch` 照常注册；
- 0 命中的 `memory_search` 结果带「换通道」hint。
