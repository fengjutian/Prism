"""图表渲染：镜像里那个 `render_chart.py` 的路径契约。

和模板一样，图表渲染器**由镜像提供**，后端只记路径。为什么不是一条新工具
（`chart.render`）：

- 它不需要新的执行语义——`office.exec` 已经能跑容器里的 python，产物照样落
  `/workspace/output/` 被收集、照样受执行器安全模型约束；
- 新增一条工具就意味着新的一片策略、配额、审计面，而收益只是「参数更结构化」；
- 结构化并没有丢：输入仍然是一份 JSON 规格，由**我们的脚本**校验（列宽、数值、图型），
  模型不能借它执行任意代码。

技能正文（`backend/app/builtin_skills/chart-authoring/SKILL.md`）引用这个路径，
测试断言「本模块 / 技能正文 / Dockerfile」三处一致。
"""

from __future__ import annotations

CHART_RENDER_SCRIPT = "/opt/oaos/charts/render_chart.py"

# 规格文件在容器里的落点：office.exec 先把 spec 写进 /workspace，再调渲染脚本。
CHART_SPEC_PATH = "/workspace/chart-spec.json"

# 图表产物在容器里的默认落点（写进 output 才会被收集成产物）。
CHART_OUTPUT_PATH = "/workspace/output/chart.png"
