"""调研证据表：镜像里那个 `render_evidence.py` 的路径契约。

证据表是调研报告唯一的事实来源，所以它的**结构不能由模型即兴决定**：
列名、状态枚举、超链接、着色都由固定脚本生成。模型只负责产出 `evidence.json`。

和图表一样，这里不新增工具面：脚本由 `office.exec` 在容器里跑，
产物落 `/workspace/output/`，沿用既有的产物收集与交付链路。
"""

from __future__ import annotations

EVIDENCE_RENDER_SCRIPT = "/opt/oaos/evidence/render_evidence.py"

# 证据 JSON 在容器里的落点（office.exec 先把 JSON 写进 /workspace 再调脚本）。
EVIDENCE_SPEC_PATH = "/workspace/evidence.json"

# 交付的 xlsx 落点（写进 output 才会被收集成产物）。
EVIDENCE_OUTPUT_PATH = "/workspace/output/evidence.xlsx"
