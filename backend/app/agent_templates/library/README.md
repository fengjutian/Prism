# Bundled subagent library

Agent definition markdown files sourced from [agency-agents](https://github.com/agency-agents/agency-agents).

22 slugs are **not** upstream content: `general-expert` and `ops-engineer` (zh + en), plus 20 Chinese
templates under `zh/engineering/`, `zh/specialized/`, `zh/academic/`, and `zh/design/` ported from
Octop's bundled expert library (MIT). See `OCTOP-EXPERTS-NOTICE.md`. A directory-level refresh from
agency-agents must not delete them.

To refresh from a local checkout:

```bash
AGENCY_AGENTS_ROOT=/path/to/agency-agents ./scripts/sync-subagent-library.sh
```
