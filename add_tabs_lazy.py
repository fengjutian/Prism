import re
from pathlib import Path

files = [
    "frontend/src/features/admin/AdminPanel.tsx",
    "frontend/src/features/bridge/BridgePanel.tsx",
    "frontend/src/features/chat/composer/ChatArtifacts.tsx",
    "frontend/src/features/confidentiality/ConfidentialityPanel.tsx",
    "frontend/src/features/git/GitRootsPanel.tsx",
    "frontend/src/features/guardrails/GuardrailsPanel.tsx",
    "frontend/src/features/organization/OrganizationPanel.tsx",
    "frontend/src/features/runs/RunsPanel.tsx",
    "frontend/src/features/usage/UsagePanel.tsx",
    "frontend/src/features/workflows/WorkflowDiagram.tsx",
    "frontend/src/preferences/AppearancePreferences.tsx",
    "frontend/src/features/crawler/CrawlerPanel.tsx",
    "frontend/src/features/workflows/WorkflowsPanel.tsx",
]
for name in files:
    path = Path(name)
    text = path.read_text(encoding="utf-8")
    updated, count = re.subn(
        r'(<Tabs\s*\n(\s*)className="[^"]*"\n)',
        r'\1\2lazy\n',
        text,
        count=1,
    )
    if count != 1:
        raise SystemExit(f"failed: {name} count={count}")
    path.write_text(updated, encoding="utf-8")
print("done")
