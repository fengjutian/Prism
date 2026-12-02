"""更新 octop-feature-inventory.md 里专家相关的状态：内容库 + 机制都已落地。"""
from pathlib import Path

TARGET = Path("docs/features/octop-feature-inventory.md")

with TARGET.open("r", encoding="utf-8", newline="") as handle:
    lines = handle.read().split("\n")

out = []
changed = 0
for line in lines:
    new = line
    if "| 专家（experts）目录、市场发布、默认 Agent |" in line:
        new = (
            "| 专家（experts）目录、市场发布、默认 Agent | `infra/agents/experts`"
            "（11 文件：catalog / publish / market_creation / avatar…） | ✅ 角色**内容库**"
            "（271 个内置角色 + 一键创建）与**专家包机制**（manifest 元数据：欢迎语 / "
            "快捷提示 / 任务范例；捆绑 skills/ 与 agents/；默认 Agent）都已落地，"
            "见 [agent-templates.md](agent-templates.md)；**市场发布**不做"
            "（依赖它的 workspace 抽象），**头像**不做（emoji 够用） |"
        )
    elif "**专家目录（角色内容库已搬，缺专家包机制" in line:
        new = (
            "**专家目录（内容库与专家包机制均已落地：欢迎语 / 快捷提示 / 捆绑技能与子代理 / "
            "默认 Agent；仅市场发布与头像不做）** 等 |"
        )
    elif line.strip().startswith("- 专家目录：角色**内容库已做**"):
        new = (
            "- 专家目录：**已完成**——角色内容库（271 个角色 + 一键创建）"
            "与专家包机制（manifest 元数据：欢迎语 / 快捷提示 / 任务范例；捆绑 skills/ 与 "
            "agents/ 落库成普通 Agent 行；默认 Agent 按需创建）都已落地，"
            "见 [agent-templates.md](agent-templates.md)；\n"
            "  **市场发布仍不做**（依赖 Octop 的 workspace 抽象，见 §16 第四层），"
            "**头像也不做**（emoji 已够用）"
        )
    elif line.strip().startswith("**市场发布与默认 Agent 仍不做**"):
        new = ""
    elif line.strip().startswith("但逐文件核对后（2026-12-02）确认我们只搬了内容、没搬"):
        new = ""
    elif line.strip().startswith("的**专家包机制**——Octop 的 Expert 是带 manifest"):
        new = ""
    elif line.strip().startswith("其中 quick_prompts + 捆绑技能**不需要引入 workspace 抽象就能做**，值得补；"):
        new = ""
    if new != line:
        changed += 1
    if new != "":
        out.append(new)

with TARGET.open("w", encoding="utf-8", newline="") as handle:
    handle.write("\n".join(out))
print("改动行数:", changed)
