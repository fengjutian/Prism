# 浏览器运行诊断

新版后端开启 BROWSER_ENABLED 并安装兼容的 octop-browser 后，启动时注册以下三个只读工具。在「工具 → 策略与审计 → 工具授权」选择 Agent 和「网站复刻」，只勾选需要的工具并确认。工具仍需通过策略、绑定和浏览器主机检查。无需启用 browser.eval_js 或本机 Shell。

| 工具 | 适用问题 | 结果 |
| --- | --- | --- |
| browser.console_logs | 页面空白、脚本异常、浏览器警告 | 按新到旧列出错误或警告分类、资源标识、扩展名和从 0 开始的行号。缺少行号时上游也可能返回 0 |
| browser.failed_requests | 静态资源缺失、接口报错、连接失败 | HTTP 400 及以上或加载失败的请求，返回方法、类型、状态码、耗时和错误类别 |
| browser.slow_requests | 首屏加载缓慢 | 按耗时从高到低列出耗时至少 3000 毫秒的非失败请求 |

## 使用示例

先通过 browser.navigate 打开测试页，重现问题后让同一个 Agent 调用 browser.failed_requests，参数为 `{"seconds":30,"limit":10}`。再调用 browser.console_logs 比对 resource 标识。若页面仍在加载，等待资源完成后再检查 browser.slow_requests。

- seconds 默认 60，范围 1 至 600。请求按开始时间筛选，控制台按事件时间筛选。
- limit 默认 20，范围 1 至 50。total 是当前缓冲区内通过过滤的记录数。truncated 表示本次输出受条数限制。浏览器会话使用有限缓冲区，历史记录可能已被覆盖。
- 结果来自当前租户和 Agent 的浏览器会话，可能包含前一次导航的记录。读取不会清空缓冲区，也不会重新发送请求。
- 三个工具只输出结构化摘要，省略日志原文、完整 URL、凭据、查询参数、请求头和正文。resource 是去掉用户信息、查询和片段后的资源摘要标识。相同路径而查询参数不同的请求可能共享标识。
- 静态快照的独立诊断使用 workspace.preview.diagnose。当前页面的整体资源分布使用 browser.network_summary，输出字段与这三个工具不同。
