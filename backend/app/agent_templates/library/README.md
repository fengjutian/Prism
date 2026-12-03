# Bundled subagent library

Agent definition markdown files sourced from [agency-agents](https://github.com/agency-agents/agency-agents).

Two slugs are **not** upstream content: `specialized/general-expert` and `engineering/ops-engineer`
are ported from Octop's bundled expert library (MIT) and adapted for this platform — see
`OCTOP-EXPERTS-NOTICE.md`. A directory-level refresh from agency-agents must not delete them.

To refresh from a local checkout:

```bash
AGENCY_AGENTS_ROOT=/path/to/agency-agents ./scripts/sync-subagent-library.sh
```
