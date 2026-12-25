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

2. Re-vendor into a scratch directory and diff it against `packages/memory/`:

   ```bash
   python scripts/vendor_upstream.py --source /tmp/octop-memory-<version> --target /tmp/memory-next
   diff -r /tmp/memory-next packages/memory | grep -v '^Only in packages/memory' || true
   ```

3. Expected diff = the upstream release changes only. Anything else is a local edit that
   must be justified here; prefer reverting it.

4. Update the tag/commit table above, then run the full gate (`make all` in this directory:
   ruff + strict mypy + pytest).

## Validation baseline

Upstream CI runs `ruff check src tests`, `ruff format --check src tests`,
`mypy --strict src/prism_memory`, and `pytest tests` on Python 3.12/3.13.
The vendored copy must reproduce the same pass/skip counts.

Measured on the vendored copy (Python 3.12.13, Windows, no PostgreSQL):

```text
ruff check src tests ......... pass (225 files)
ruff format --check .......... pass (225 files)
mypy (strict) ................ pass (131 source files)
pytest ....................... 1512 passed, 289 skipped, 4 failed
```

The 289 skips are PostgreSQL cases without `TEST_POSTGRES_DSN` — expected, not a pass.

**Prerequisite: `%TEMP%` must be writable.** SQLite needs a scratch file in the OS temp
directory (dropping an FTS5 virtual table, spilling a large transaction); if that directory
is read-only, six *extra* failures appear with `sqlite3.OperationalError: unable to open
database file` — in `test_migration_rename_preview.py`, `test_cli_migration_gc.py`,
`test_backend_parity.py` and `test_server.py`. They are an environment defect, not a port
defect, and they vanish once `TEMP`/`TMP` point at a writable directory. Python 3.12's
`tempfile.gettempdir()` falls back to the current directory in that situation, which also
plants pytest's `tmp_path` tree inside the checkout (`packages/memory/pytest-of-*/`); the repository
`.gitignore` excludes that pattern.

The 4 failures are platform assumptions in the upstream tests, not porting defects:

| Test | Cause |
|---|---|
| `test_dashboard_api.py::TestConnect::test_connect_db_not_found` | asserts a POSIX path (`/nonexistent/path/...`) appears in the message; Windows renders `D:\nonexistent\...` |
| `test_server.py::test_sqlite_default_and_private_databases` | sets `HOME` and expects `Path.home()` to follow it; Windows uses `USERPROFILE` |
| `test_server.py::test_space_config_picks_sqlite_or_postgres` | `endswith("spaces/alpha.db")`, fails against `spaces\alpha.db` |
| `test_server.py::test_sqlite_conflict_compares_actual_file[symlink]` | `os.symlink` needs `SeCreateSymbolicLinkPrivilege`; the sandboxed process does not hold it |

The first three fail identically on an untouched upstream checkout on this machine, which is
the evidence that the port did not change behavior. They pass on the Linux CI runner.
Do not "fix" them here — patches to upstream tests break the zero-diff rule. If a future
Windows CI leg is added, skip them there and record it in this table instead.

### Load-sensitive flake: `test_hermes_adapter.py::test_memory_get_returns_json_string`

The recall pipeline runs under a hard wall-clock budget
(`pipeline/recall/__init__.py`: `total_budget_ms=200`, enforced by `Stopwatch` /
`with_deadline`). When the machine is loaded — two full pytest suites at once took the
local run from 138 s to 545 s — the search stage can expire and return zero hits, so the
test's `search["hits"][0]` raises `IndexError: list index out of range`.

Observed once, under concurrent load; the same file passes 3/3 when run alone. It is an
inherent property of the upstream time budget, not a port defect, and it was left
unpatched for the same zero-diff reason. Treat a lone occurrence of this failure as load,
not as a regression; re-run the file alone before investigating.

