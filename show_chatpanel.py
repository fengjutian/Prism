from pathlib import Path
lines=Path('frontend/src/features/chat/ChatPanel.tsx').read_text(encoding='utf-8').splitlines()
for i in range(1114,1132):
    print(i, repr(lines[i-1]))
