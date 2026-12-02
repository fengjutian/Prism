"""更新功能索引里的专家相关状态标记。"""
from pathlib import Path

TARGET = Path("docs/features/README.md")

with TARGET.open("r", encoding="utf-8", newline="") as handle:
    text = handle.read()

replacements = [
    (
        "| Agent 模板目录（内置角色库） | ✅ 已实现（271 个角色，中英双份） "
        "| [agent-templates.md](agent-templates.md) | 本次改动 |",
        "| Agent 模板目录（内置角色库） | ✅ 已实现（271 个角色，中英双份） "
        "| [agent-templates.md](agent-templates.md) | 本次改动 |",
    ),
    (
        "| 技能管理工具（对话里装/删技能） | ✅ 已实现（默认停用，需显式启用并放行） "
        "| [skill-manager.md](skill-manager.md) | 本次改动 |",
        "| 技能管理工具（对话里装/删技能） | ✅ 已实现（默认停用，需显式启用并放行） "
        "| [skill-manager.md](skill-manager.md) | 本次改动 |\n"
        "| 专家包机制（欢迎语 / 快捷提示 / 捆绑技能与子代理 / 默认 Agent） "
        "| ✅ 已实现 | [agent-templates.md](agent-templates.md) | 本次改动 |",
    ),
]

for old, new in replacements:
    if old in text:
        text = text.replace(old, new, 1)
    else:
        print("MISS:", old.splitlines()[0][:70])

with TARGET.open("w", encoding="utf-8", newline="") as handle:
    handle.write(text)
print("done")
