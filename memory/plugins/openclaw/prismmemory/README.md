# OctopMemory for OpenClaw

OpenClaw memory plugin backed by the Python `prism-memory` runtime.

```bash
uv tool install 'prism-memory[cli]'
openclaw plugins install @prism-memory/openclaw
prism-memory openclaw setup
openclaw gateway restart
prism-memory openclaw doctor
```

Requires Python 3.12+ with SQLite FTS5 and a host version compatible with `package.json`.
Installation, configuration, profiles, troubleshooting and adapter development share one
[OpenClaw / Hermes guide](https://github.com/TencentCloud/prism-memory/blob/main/docs/integrations.md#openclaw).
