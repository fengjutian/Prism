# Prism 本地性能基线 · 2026-12-31

仓库 HEAD 为 0d15a363，工作区另有 WordEditor 及其测试改动。API 自报 2026.12.30.1。前端使用 12 月 30 日 21:32 的现有 dist，入口 index-DfP20FyL.js，未核实与 HEAD 同源。三组测量独立，不拼接为端到端时延。时间单位为 ms，大小为字节。

## 机器与服务

Windows 11 专业版，总可见内存 32,985,808 KiB，可用 2,053,716 KiB。CIM 单点采样 CPU 31%，物理盘总吞吐 15,200,457 B/s，当前队列 0，三个网卡合计 34,767 B/s。主机有其他负载，不能归因给 Prism。127.0.0.1:8011 一个 Python 监听 PID 53272，5173 有 Node 等监听进程，5432 有 PostgreSQL，未据此认定应用使用 PostgreSQL。Docker Desktop 引擎管道不可达。容器配额、重启次数、线上副本和负载均衡待测。

## Chrome 未登录页

Playwright 驱动本机 Chrome 159.0.8154.113，无头、默认视口，同一浏览器连续三个新上下文。拦截 http://audit.test/ 并从 frontend/dist 按路径返回文件，根路径映射 index.html，其余不存在的资源及 API 返回 401 和空对象。未启用网络或 CPU 节流。load 后再等 2.5 s。PerformanceObserver 采集 LCP、无近期输入的布局偏移总和与长任务，Navigation/Paint Timing 和 CDP Performance.getMetrics 采集其余值。

|轮次|文档 TTFB|load 结束|FCP|LCP|CLS|ScriptDuration|长任务时长|
|---|---:|---:|---:|---:|---:|---:|---|
|1|97.1|570.7|692|1076|0|184.3|69、59、54|
|2|5.5|194.3|256|356|0|98.2|59|
|3|3.8|231.7|304|404|0|122.7|无|

每轮 195 个元素。TTFB 含拦截开销，load 不代表可交互。首次浏览器启动与后两轮分看。另起浏览器核对资源时 LCP 720，不并入前三轮。INP、真实网络下载、登录后交互和 React 提交耗时待测。

|范围|JS 文件数 / 原始大小|CSS 文件数 / 原始大小|
|---|---:|---:|
|dist 全部|243 / 9,734,656|33 / 597,511|
|页面实际请求去重|50 / 1,380,442|3 / 196,950|
|逐文件 gzip level 6 合计|485,470 字节|62,114 字节|

gzip 为离线模拟，未验证线上压缩。无 .map 文件。页面加载 api 448,772、diagram-flow 258,772、react 207,348、index 201,506 字节 JS，另有 diagram-flow CSS 15,990 字节。全包最大的 Monaco 2,646,100 和 diagram-elk 1,429,124 字节未出现在该页请求中。

## 只读 HTTP

本机直连 HTTP，Python httpx.Client 复用连接、trust_env=False、超时 3 秒，按表顺序执行。每个路径先预热一次，再用 ThreadPoolExecutor 闭环发 100 次 GET / 档。perf_counter 在工作线程内计时含读取响应，排序取第 50、95、99 项。RPS 按整档墙钟算。psutil 取监听进程用户态与内核态 CPU 秒增量除以墙钟，100% 为一个逻辑核，RSS 和线程为档末值。

|路径|并发|P50|P95|P99|RPS|CPU|RSS 字节|线程|
|---|---:|---:|---:|---:|---:|---:|---:|---:|
|/health|1|3.07|3.79|4.46|314.4|68.8%|173158400|69|
|/health|4|8.22|11.74|35.79|429.6|87.3%|173236224|72|
|/api/v1/auth/methods|1|2.27|3.04|3.30|424.7|73.0%|173445120|72|
|/api/v1/auth/methods|4|6.38|13.37|20.05|542.8|110.2%|173445120|72|

400 次均为 200，错误和超时均为 0%。GET 正文 0，响应正文分别 40 和 57 字节，预热响应未见 Content-Encoding 或 Cache-Control。短样本 P99 易波动，不能作为容量上限。匿名 GET /api/v1/agents 返回 401、180 字节，排除在统计外。真实业务 P95/P99、请求头大小、解析耗时和外部模型首字延迟待测。

## SQLite 只读回放

Python sqlite3 用 URI mode=ro 打开 backend/.runtime/database/agent_platform.db，WAL，74 个智能体、142 个会话、270 条消息、0 条 ABAC 规则。未核实在线服务实际连接串。取智能体最多的租户及消息最多的租户会话组合，绑定参数，不导出内容。以下为等价 SQL，非 ORM 在线追踪。每条预热一次，30 次 fetchall 均值含 Python 行转换。

~~~sql
EXPLAIN QUERY PLAN SELECT * FROM agents WHERE tenant_id=? AND source!='eval'
ORDER BY created_at DESC,id LIMIT 20 OFFSET 0;
EXPLAIN QUERY PLAN SELECT * FROM messages WHERE tenant_id=? AND conversation_id=?
ORDER BY created_at,id LIMIT 20;
~~~

|查询|返回行|计划|均值|
|---|---:|---|---:|
|智能体|20|ix_agents_tenant_id + USE TEMP B-TREE FOR ORDER BY|1.125|
|消息|7|ix_messages_conversation_created + USE TEMP B-TREE FOR RIGHT PART OF ORDER BY|0.096|

SQLite 计划未给实际扫描行数。慢 SQL 数、锁等待、连接池占用、线上 SQL 次数和 MySQL EXPLAIN ANALYZE 待测。

**规则分支模拟**。同一过滤条件按 COUNT、排序分页、排序全量顺序执行，对照仅执行排序全量。各预热一次后连续 100 次。不含权限判定、ORM、网络或响应序列化。当地规则为空，不能把差值计为线上收益。

|LIMIT|三条返回行数|三条 P50 / P95|一条返回行数|一条 P50 / P95|
|---|---|---|---:|---|
|20|1 + 20 + 32|2.021 / 3.603|32|0.626 / 1.035|
|200|1 + 32 + 32|1.886 / 3.194|32|0.958 / 1.407|

**规模实验**。仅在 :memory: 复制 agents 建表定义并去掉 NOT NULL，保留 tenant_id、owner_id 单列索引。插入 20,000 行，id 为 0 至 19999 的字符串，单租户、source 为 manual、created_at 为递增整数，其余为空。上述智能体查询每次取 20 行，每档预热一次测 30 次均值。候选索引只存在于内存实验库。

|OFFSET|原计划，租户索引加临时排序|实验索引 (tenant_id, created_at DESC, id)，无临时排序|
|---:|---:|---:|
|0|14.866|0.122|
|19000|28.534|4.648|

模拟行宽、时间分布和权限条件与真实大租户存在差异。未测写放大、磁盘和迁移锁。后续复测固定构建、机器、数据分布、缓存状态和并发，交替运行对照与候选版本，保留原始分位数。不可用这些模拟值替代优化后数据。

## 第一批独立对照基线

在 frontend 下分别用修改前和修改后的配置运行 vite build --outDir <独立临时目录> --manifest --sourcemap hidden。仅临时构建生成映射，不发布。两版由独立的本机 HTTP/1.1 服务提供，/assets/ 设置一年 immutable，未压缩，/api/ 模拟 401。Chrome 无头模式，同一浏览器内按轮交换两版顺序，各 10 个新上下文，每个上下文导航两次，分别统计首次与复访，load 后等待 1.1 秒。复访资源 transferSize 合计均为 0。冷启动静态资源 transferSize 合计从 1,604,989 降至 1,341,919 字节。JS/CSS 文件数从 50/3 变为 49/2。复访 load 中位数从 104.9 降至 85.4 ms，FCP 从 162 降至 140 ms。完整比较见 [第一批实施结果](PERFORMANCE_AUDIT.md#第一批实施结果)。原始初审的拦截采样不与本节互比。
