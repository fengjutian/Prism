# 网页爬虫（crawl_site.py + Prism 页面）

> 状态：**已实现**（`scripts/crawl_site.py`，只依赖 Python 标准库；Prism 侧栏
> `/crawler` 页面复用同一脚本）。
> 关联：[web-search.md](web-search.md)（平台内的 `web_search` / `web_fetch`）、
> [knowledge-base.md](../knowledge/knowledge-base.md)（抓取结果后续可导入知识库）。
> 测试：`backend/tests/platform/test_standalone_crawler.py`、
> `backend/tests/crawler/test_crawler_api.py`、`backend/tests/crawler/test_crawler_runner.py`。

## 1. 定位

把「抓一个站点」做成**独立脚本 + 一个轻页面**：脚本只依赖标准库，一条命令把
公开网页抓成**本地目录里的 HTML / 文本 / JSONL 清单**；Prism 的「爬虫」页面
只是这个脚本的壳，负责表单、任务状态和文件下载。

它解决的是临时性、批量的资料收集：

- 调研某个站点，想留一份可离线查看的正文；
- 把文档站抓下来，之后再决定要不要导入知识库；
- 在 CI 或运维脚本里定期拉几个公开页面，产物直接进对象存储或备份目录；
- 在 Prism 里点几下就发起抓取，不用记命令行参数。

它**不是**平台知识库的抓取组件。平台内的 `web_fetch` 仍然只负责「给模型看一页」；
抓取结果要进知识库，后续用现有的上传 / 文件夹同步导入，不在这份脚本里做。

## 2. 用法

最简：

```bash
python scripts/crawl_site.py https://example.com/docs --out crawl-data
```

常用：

```bash
# 抓两层、最多 100 页，每页间隔 2 秒
python scripts/crawl_site.py https://example.com/docs \
  --out crawl-data --max-depth 2 --max-pages 100 --delay 2

# 只抓文档路径，跳过登录和打印页
python scripts/crawl_site.py https://example.com \
  --include '/docs/' --exclude '/login|/print/'

# 本地调试（显式允许 127.0.0.1）
python scripts/crawl_site.py http://127.0.0.1:8000 \
  --out ./local-crawl --allow-private --no-robots --delay 0

# 重抓全部；只重试上次失败页
python scripts/crawl_site.py https://example.com --refresh
python scripts/crawl_site.py https://example.com --retry-failed

# 只保存正文，不保存原始 HTML
python scripts/crawl_site.py https://example.com --format text
```

退出码：正常完成 `0`；`--fail-on-error` 且存在失败页时 `1`；Ctrl+C 中断 `130`。
中断不会丢已写入的页面，重跑即可续。

### 2.1 Prism 页面（侧栏「工作区 → 爬虫」）

登录 Prism 后打开 `/crawler`，填：

- 种子 URL（一行一个，最多 10 个）；
- 深度、最多页数、每页间隔；
- 是否只抓同站、是否遵守 robots.txt。

点「开始抓取」后，后端把参数交给同一份 `scripts/crawl_site.py` 子进程执行，
任务记录在 `crawl_jobs` 表；页面每 2 秒刷新一次状态、日志尾部和文件清单。
运行中的任务可以取消（terminate 子进程，已写出的文件保留）。

任务产物固定写在服务端受控目录，**不接受前端传路径**：

```text
CRAWLER_DATA_DIR/
  <tenant_id>/<job_id>/
    manifest.jsonl
    run.log
    pages/<host>/<slug>-<hash8>.html
    pages/<host>/<slug>-<hash8>.txt
```

页面只提供只读文件下载（`manifest.jsonl`、HTML、文本、日志），并以
`application/octet-stream` + `nosniff` 返回；不会把抓到的 HTML 内联渲染成页面。

接口（全部在 `/api/v1` 下）：

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/crawler/jobs` | 创建任务，`202` |
| GET | `/crawler/jobs` | 任务列表 |
| GET | `/crawler/jobs/{job_id}` | 任务详情（状态、计数、日志尾部、文件清单） |
| POST | `/crawler/jobs/{job_id}/cancel` | 取消任务 |
| GET | `/crawler/jobs/{job_id}/files` | 文件清单 |
| GET | `/crawler/jobs/{job_id}/files/{path}` | 下载单个文件 |

权限与知识库一致：创建/取消需要 `write:agents`，查看/下载需要 `read`。
创建时只接受 http/https、拒绝 URL 里的 userinfo；非 `CRAWLER_ALLOW_PRIVATE`
时还拒绝字面量环回/私网地址（DNS 解析后的私网由脚本再拦一次）。

配置：

| 变量 | 默认 | 说明 |
|---|---|---|
| `CRAWLER_ENABLED` | `true` | 关闭后端点 404、页面显示未启用 |
| `CRAWLER_DATA_DIR` | `<backend>/data/crawls` | 任务产物根目录 |
| `CRAWLER_SCRIPT_PATH` | 仓库根 `scripts/crawl_site.py` | 源码部署默认位置 |
| `CRAWLER_MAX_DEPTH` | `3` | 页面可提交的最大深度 |
| `CRAWLER_MAX_PAGES` | `200` | 页面可提交的最大页数 |
| `CRAWLER_MAX_ACTIVE_JOBS` | `2` | 每租户同时运行的任务数 |
| `CRAWLER_JOB_TIMEOUT_SECONDS` | `1800` | 单任务最长运行时间，超时 terminate |
| `CRAWLER_ALLOW_PRIVATE` | `false` | 仅本机调试允许私网 |
| `CRAWLER_LOG_TAIL_LINES` | `200` | 详情返回的日志尾部行数 |

服务重启时，上次遗留的 `queued/running` 任务会被标成失败（子进程已不存在），
不会永远显示「抓取中」。

## 3. 输出结构

```text
crawl-data/
  manifest.jsonl
  pages/
    example.com/
      index-0fedab52.html
      index-0fedab52.txt
      docs_intro-8c31a2f0.html
      docs_intro-8c31a2f0.txt
```

文件名规则：

- `pages/<host>/<path-slug>-<url-hash8>.<ext>`；
- `path-slug` 保留可读路径，非法字符替换为 `_`，去掉 `.html` 后缀；
- `url-hash8` 是规范化 URL 的 SHA-256 前 8 位，防止同名路径互相覆盖；
- 路径只落在 `pages/` 下，不跟随 URL 里的 `..` 或绝对路径。

`manifest.jsonl` 每行一页，便于 `jq` / 脚本消费：

```json
{
  "canonical_url": "https://example.com/docs/intro",
  "url": "https://example.com/docs/intro",
  "final_url": "https://example.com/docs/intro",
  "depth": 1,
  "status": "saved",
  "http_status": 200,
  "content_type": "text/html; charset=utf-8",
  "title": "快速开始",
  "content_sha256": "8c31a2f0...",
  "html_path": "pages/example.com/docs_intro-8c31a2f0.html",
  "text_path": "pages/example.com/docs_intro-8c31a2f0.txt",
  "fetched_at": "2026-12-07T00:58:22+00:00",
  "error": "",
  "links": ["https://example.com/docs/next"]
}
```

| 字段 | 说明 |
|---|---|
| `canonical_url` | 去重键，规范化后的请求 URL |
| `url` / `final_url` | 请求 URL / 跟随跳转后的最终 URL |
| `depth` | 距种子的跳数 |
| `status` | `saved` / `failed` / `skipped` |
| `http_status` | 最后一跳状态码；0 表示没拿到响应 |
| `content_sha256` | 抽取后正文的 SHA-256 |
| `html_path` / `text_path` | 相对输出目录的路径；未保存时为空 |
| `links` | 该页抽取到的 http(s) 链接（规范化、去重），续跑时用来继续 BFS |

`error` 为 `robots_disallowed` / `unsupported_content_type` / `HTTP 404` 等可读原因。
失败页不会让其他页面停下。

## 4. 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `urls` | 必填 | 一个或多个种子 URL |
| `-o, --out` | `crawl-data` | 输出目录 |
| `--max-depth` | `2` | 跟链接深度；`0` 只抓种子 |
| `--max-pages` | `50` | 最多**尝试抓取**多少页，含失败页 |
| `--same-origin` / `--no-same-origin` | 开启 | 只跟同 host+端口（允许 http/https）；关闭后允许跨站 |
| `--delay` | `1.0` | 每页最小间隔秒数；与 robots 的 `Crawl-delay` 取较大值，封顶 5 秒 |
| `--timeout` | `20` | 单页超时秒数 |
| `--max-bytes` | `2097152` | 单页响应上限（2 MB） |
| `--max-redirects` | `5` | 跳转上限；每跳重新做 URL 与私网校验 |
| `--include REGEX` | 空 | 只跟匹配的链接，可重复 |
| `--exclude REGEX` | 空 | 跳过匹配的链接，可重复；优先级高于 include |
| `--respect-robots` / `--no-robots` | 开启 | 是否读取并遵守 robots.txt |
| `--user-agent` | `PrismStandaloneCrawler/1.0` | 请求 UA |
| `--format both\|html\|text` | `both` | 保存 raw HTML、正文，或两者 |
| `--refresh` | 关 | 重抓 manifest 里已保存的页面 |
| `--retry-failed` | 关 | 只重试 manifest 里失败的页面 |
| `--allow-private` | 关 | 允许环回/私网地址；仅本机调试 |
| `--fail-on-error` | 关 | 有失败页时退出码 1 |
| `--quiet` | 关 | 只输出最终汇总 |

种子 URL **不受** `--include` / `--exclude` 过滤；正则只作用于从页面发现的链接。
`--max-pages` 在请求前扣减，因此失败页也占预算，避免一个坏站点无限重试。

## 5. 行为

### 5.1 抓取

- 只抓 `http/https`；默认拒绝环回、私网、链路本地、保留地址；
- DNS 解析结果与跳转目标都检查；跳转由 urllib 的 `SafeRedirectHandler` 逐跳校验，
  不允许跳到私网；
- 不执行 JS、不带 Cookie、不带 Authorization、不模拟浏览器；
- 只处理 `text/html`、`application/xhtml+xml`、`text/plain`；PDF、图片、
  压缩包等记录为 `unsupported_content_type`，不保存、不解析；
- 响应体超过 `--max-bytes` 时截断后继续保存；需要完整原文时调大上限。

### 5.2 正文与编码

正文抽取用标准库 `HTMLParser`：

- 丢 `script` / `style` / `noscript` / `template` / `svg`；
- 块级标签换行，`<title>` 单独抽出，`<img alt>` 作为文本补充；
- 只收 `<a href>`，用 `urljoin` 处理相对路径和 `<base href>`，丢弃 `#anchor`、
  `mailto:`、`javascript:`。

编码按「响应头 charset → `<meta charset>` → 严格 UTF-8 → GB18030 → UTF-8 替换」
依次尝试，覆盖常见的 GBK/GB2312 中文站点。

### 5.3 去重与续跑

- 同一任务内按 `canonical_url` 去重：去 fragment、去 `utm_*` / `gclid` / `ref`
  等跟踪参数、默认端口归一、query 排序；
- 重跑时读 `manifest.jsonl`：已保存页跳过，并利用它记录的 `links` 继续走下一层，
  不需要重新抓已保存页面；
- `--refresh` 强制重抓；`--retry-failed` 只重试失败页；
- 同一 URL 的 manifest 记录后写覆盖先读（JSONL 末尾为准）。

### 5.4 robots.txt

- 每个 origin 一次任务内只取一次 `robots.txt`；
- `404` / `410` 视为放行；`401` / `403` 视为全站禁止；`5xx` / 网络失败放行并打印警告；
- `Crawl-delay` 生效，和 `--delay` 取较大值，封顶 5 秒；
- `--no-robots` 是显式关闭，默认不关。

## 6. 安全边界

| 风险 | 处理 |
|---|---|
| SSRF / 内网探测 | 默认拒绝私网、环回、链路本地、保留地址；跳转逐跳检查 |
| 恶意 HTML / XSS | 只抽文本，不渲染、不执行；raw HTML 只作为本地文件保存 |
| 大文件 / 无限抓取 | 单页字节、页数、深度、超时、跳转数、每页间隔都有上限 |
| 误抓登录态 | 不读 Cookie、不带 Authorization；登录页只会抓到登录表单文本 |
| 本机调试误放行 | `--allow-private` 必须显式传，并打印警告 |
| 内容合规 | 默认遵守 robots.txt；抓取内容的版权与使用范围由使用者负责 |

脚本不做反爬对抗：不伪造浏览器指纹、不绕验证码、不轮换代理池。
抓不到就记录失败原因，不用假数据凑数。

## 7. 测试

```bash
cd backend
.venv/Scripts/python -m pytest tests/platform/test_standalone_crawler.py \
  tests/crawler/test_crawler_api.py tests/crawler/test_crawler_runner.py -q
```

覆盖：

- 脚本：URL 规范化、正文/链接抽取、GBK / meta charset、私网拒绝、
  BFS 深度/页数、manifest 落盘与续跑、robots 跳过；
- 页面 API：创建/列表/详情/取消、URL 校验、功能开关、文件下载与目录穿越拒绝；
- 页面 runner：起一个本地静态站，真的跑一次子进程，验证 manifest 计数和任务终态。

脚本单测全部用内存 `FakeFetcher`；runner 用例只连 127.0.0.1 的临时服务，不打外网。

本地联调可以起一个临时静态站：

```bash
cd /tmp/site && python -m http.server 8000
python scripts/crawl_site.py http://127.0.0.1:8000 \
  --out /tmp/crawl --allow-private --no-robots --delay 0
```

## 8. 已知限制

- **不执行 JS**：SPA、懒加载、需要滚动才出现的链接抓不到；
- **不做正文可读性**：导航、页脚、推荐位可能进入 `.txt`，需要干净正文时
  用 `--include` 缩小范围或后续接 readability；
- **不抓媒体**：图片、视频、附件只记录为不支持类型；
- **不保证完整镜像**：页数、深度、字节上限是硬限制；
- **同站判断只看 host+端口**：`www` 与裸域、不同子域会被当作不同站；
- **DNS 重绑定**只做请求前解析检查，不防运行中 DNS 变化（本机工具不追求这个）；
- **不自动导入知识库**：输出是普通目录，导入走现有上传 / 文件夹同步。

## 9. 实现位置

| 关注点 | 位置 |
|---|---|
| 命令行与抓取循环 | `scripts/crawl_site.py` |
| URL 规范化 / 同站判断 | `scripts/crawl_site.py` 的 `canonicalize_url` / `site_key` |
| 正文与链接抽取 | `scripts/crawl_site.py` 的 `_PageParser` / `extract_page` |
| robots / 跳转 / 私网检查 | `RobotsCache` / `SafeRedirectHandler` / `validate_public_url` |
| 本地落盘与清单 | `save_page` / `Manifest` |
| 任务模型 | `backend/app/models/entities.py` 的 `CrawlJob` |
| 迁移 | `backend/alembic/versions/c9e4b2a7d610_add_crawl_jobs.py` |
| 子进程 / 受控目录 / 状态 | `backend/app/services/crawler/runner.py` |
| 页面 API | `backend/app/api/v1/crawler.py`、`backend/app/schemas/crawler_dto.py` |
| 前端页面 | `frontend/src/features/crawler/CrawlerPanel.tsx`、`frontend/src/pages/workspace/CrawlerPage.tsx` |
| 测试 | `backend/tests/platform/test_standalone_crawler.py`、`backend/tests/crawler/` |
