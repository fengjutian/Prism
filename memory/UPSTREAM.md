# Vendored upstream: octop-memory

This directory is a **vendored copy** of [octop-memory](https://github.com/TencentCloud/octop-memory),
ported rather than rewritten. Prism uses it as the memory engine behind
`backend/app/services/memory_store/`; the host wiring lives in the Prism repository,
not here.

| Field | Value |
|---|---|
| Upstream | https://github.com/TencentCloud/octop-memory |
| Tag | `v1.0.8` |
| Commit | `c073e2dd8aea7fcc812ed9841af1a7eeac1be5a2` |
| License | MIT (see `LICENSE` and `NOTICE`) |
| Import name | `prism_memory` (upstream: `octop_memory`) |
| Distribution | `prism-memory` (upstream: `octop-memory`) |

## Local diff policy

Allowed local changes are **mechanical renames only**. Behavior, algorithms, prompts,
schema, defaults, and tests stay identical to the tag above.

```text
octop_memory   -> prism_memory
octop-memory   -> prism-memory
octopmemory    -> prismmemory
Octop Memory   -> Prism Memory
```

Rewritten by `scripts/vendor_upstream.py`, which also copies the tree and renames the
`octopmemory` plugin directories. Nothing else is edited by hand.

Deliberately **not** renamed in this import:

| Surface | Why |
|---|---|
| `OCTOP_MEMORY_*` / `OCTOPMEMORY_*` environment variables | Hosts construct the runtime from explicit config; renaming the whole env surface is a separate, test-visible change. Tracked as a follow-up. |
| `~/.octop*/…` default paths (portable discovery, MCP config) | Only reached when the host omits explicit paths; Prism always passes explicit storage locations. |
| Prose that names Octop / octop-harness | It describes where the upstream library sits in the upstream stack; useful provenance, not a Prism claim. |

## Syncing a new upstream version

1. Download the new tag tarball:

   ```bash
   curl -L -o /tmp/octop-memory.tar.gz \
     https://github.com/TencentCloud/octop-memory/archive/refs/tags/<new-tag>.tar.gz
   tar -xzf /tmp/octop-memory.tar.gz -C /tmp
   ```

2. Re-vendor into a scratch directory and diff it against `memory/`:

   ```bash
   python scripts/vendor_upstream.py --source /tmp/octop-memory-<version> --target /tmp/memory-next
   diff -r /tmp/memory-next memory | grep -v '^Only in memory' || true
   ```

3. Expected diff = the upstream release changes only. Anything else is a local edit that
   must be justified here; prefer reverting it.

4. Update the tag/commit table above, then run the full gate (`make all` in this directory:
   ruff + strict mypy + pytest).

## Validation baseline

Upstream CI runs `ruff check src tests`, `ruff format --check src tests`,
`mypy --strict src/prism_memory`, and `pytest tests` on Python 3.12/3.13.
The vendored copy must reproduce the same pass/skip counts. PostgreSQL cases skip without
`TEST_POSTGRES_DSN`; that is expected, not a pass.
