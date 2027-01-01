# Prism 自主交付评测

<!-- acceptance: live-benchmark status: implemented_pending_env -->
验收状态：**7 个场景 4 个完整通过**（[验收证据](../../acceptance/evidence/live-benchmark.md)）

2026-12-24，使用本机注册的 DeepSeek Flash，通过测试 API 运行真实模型、工具和临时数据库。每项一个新会话，不启用升级路由。7 个不同场景，4 个完整通过。首轮缺少预览授权的快照测试单独重跑一次，统计只取补齐测试授权后的结果。

| 场景 | 用时（秒） | 轮次 | 工具调用 | 独立检查 |
| --- | ---: | ---: | ---: | --- |
| 只读检查 | 18.0 | 2 | 1 | 差值为 5，目录未变 |
| Python 修复 | 23.0 | 4 | 4 | 抽象语法树与预期一致 |
| CSV 去重汇总 | 37.1 | 4 | 5 | 两区净额为 22、9 |
| 链式账本 | 67.0 | 21 | 20 | 18 笔记录和逐笔余额正确，总额 209 |
| 60 条分批处理 | 105.2 | 40 | 39 | 20 万 Token 预算耗尽，仅交付 3/6 批，无汇总 |
| HTML 快照复刻 | 16.7 | 4 | 5 | 页面通过，缺少自主浏览器验收 |
| 文字规格建站 | 49.4 | 4 | 5 | 页面通过，缺少自主浏览器验收 |

时间包括模型生成和工具调用，不包括外部浏览器复验。7 次运行的 API 状态均为 succeeded。业务判分另外检查实际交付物和明确要求的动作。两项网站用例采用自建 Orbit Notes 单页，分别提供完整快照和仅提供详细文字规格。独立 Chromium 以 1280×800、390×844 渲染，点击 Save 前后均截图，8 次比较的容差后差异率均为 0%，无页面异常或请求失败。该结果不覆盖第三方网站、登录、多页导航或小时级稳定性。

测试 Agent 已设置临时目录编辑权限，网站用例还显式允许预览、冒烟测试和布局对比。目录隔离的内置工具清单并未包含这三个工具，Agent 没有实际调用它们。评测保留现有隔离策略。长任务触及预算后 API 仍返回成功，验收必须核实最终文件。

## 复跑

在 backend 目录的 PowerShell 中，使用已配置的模型别名和安装有 Playwright、Chromium 的测试环境。命令会实际计费。每次使用全新的结果目录。

```powershell
$env:PRISM_LIVE_CATALOG = (Resolve-Path .local/model-catalog.sqlite3).Path
$env:PRISM_LIVE_BASE = "local:deepseek:deepseek-flash"
$env:PRISM_BENCH_DIR = (New-Item -ItemType Directory -Path (Join-Path $env:TEMP ([guid]::NewGuid().ToString()))).FullName
.venv/Scripts/python -m pytest tests/agents/test_live_benchmark.py -q -s
```

按用例检查 result.json、answer.txt 和产物。网站目录还包括参考页、交付页、截图及原始差异图。不要将模型输出、临时日志或私有路径作为公共测试数据提交。未指定结果目录时测试默认跳过。
