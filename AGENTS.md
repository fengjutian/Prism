<!-- gitnexus:start -->
# GitNexus — Code Intelligence

This project is indexed by GitNexus as **open-agent-os** (50983 symbols, 94630 relationships, 1393 execution flows).

> Index stale? Run `node .gitnexus/run.cjs analyze --index-only` from the project root — it auto-selects an available runner. No `.gitnexus/run.cjs` yet? Bootstrap with `npx`, `bunx`, or `pnpm dlx` — e.g. `bunx gitnexus@latest analyze` (npm 11 npx crash; #1939).

## Always Do

- **MUST run impact before editing.** Use `impact({target: "symbolName", direction: "upstream"})` or `node .gitnexus/run.cjs impact "symbolName" --direction upstream --repo .`; report callers, processes, and risk. Never substitute grep for graph analysis.
- **MUST analyze graph changes before committing.** Use `detect_changes({scope: "all"})` (MCP) or `node .gitnexus/run.cjs detect-changes --scope all --repo .` (CLI fallback). `partial: true` or `truncated: true` is not a clean check — a zero means unseen, not unaffected; re-run it. For regression review: `detect_changes({scope: "compare", base_ref: "main"})` or `node .gitnexus/run.cjs detect-changes --scope compare --base-ref "main" --repo .`.
- MUST warn on HIGH/CRITICAL `risk` pre-edit; never use `riskSharedAxes` to waive a HIGH/CRITICAL `risk` warning. Compare File/symbol: MCP File omits axes; Graph-RAG expands File.
- **MUST treat `risk: UNKNOWN` as unresolved, not as low.** An empty caller set is not evidence the symbol is unused — it can also mean the callers are not resolvable by the index (plain-object property access, dynamic dispatch, cross-language calls). `impact` pairs `UNKNOWN` with a `riskNote` saying so. Confirm with a text search before treating the symbol as safe to change or delete; do not proceed on the strength of a zero.
- **MUST use `query({search_query: "concept"})` for concepts/flows, `context({name: "symbolName"})` for a named symbol, or `impact` for blast radius, on read-only callers, dependencies, imports, or execution flow.** Graph first; text search only for empty/`UNKNOWN`/literals.
- For security review, `explain({target: "fileOrSymbol"})` lists taint findings (source→sink flows; needs `analyze --pdg`).

## Never Do

- NEVER edit a function, class, or method before MCP/CLI impact analysis.
- NEVER ignore HIGH or CRITICAL risk warnings from impact analysis, and never read `UNKNOWN` as an all-clear — it means the walk could not answer, which is the one verdict that requires confirming by other means.
- NEVER rename symbols with find-and-replace — use `rename` which understands the call graph.
- NEVER commit before MCP/CLI graph change analysis.

## Resources

| Resource | Use for |
| --- | --- |
| `gitnexus://repo/open-agent-os/context` | Codebase overview, check index freshness |
| `gitnexus://repo/open-agent-os/clusters` | All functional areas |
| `gitnexus://repo/open-agent-os/processes` | All execution flows |
| `gitnexus://repo/open-agent-os/process/{name}` | Step-by-step execution trace |

## CLI

| Task | Read this skill file |
| --- | --- |
| Understand architecture / "How does X work?" | `.claude/skills/gitnexus-exploring/SKILL.md` |
| Blast radius / "What breaks if I change X?" | `.claude/skills/gitnexus-impact-analysis/SKILL.md` |
| Trace bugs / "Why is X failing?" | `.claude/skills/gitnexus-debugging/SKILL.md` |
| Rename / extract / split / refactor | `.claude/skills/gitnexus-refactoring/SKILL.md` |
| Tools, resources, schema reference | `.claude/skills/gitnexus-guide/SKILL.md` |
| Index, status, clean, wiki CLI commands | `.claude/skills/gitnexus-cli/SKILL.md` |

<!-- gitnexus:end -->

## Internationalization

- In frontend/src use the preference translator t (tr outside React) for user-facing text, including accessibility labels, errors and empty states. Add matching English entries to frontend/src/preferences/english.ts in the same change. Avoid inline language branches and dynamic translation keys. Pass dynamic values as numbered placeholders.
- Keep server error messages and audit reasons translatable via backend/app/i18n/en.json. Preserve placeholders, error codes and the server feature flag. Never translate user content or protocol identifiers.
- Run the frontend and backend i18n checks described in docs/features/operations/server-i18n.md. Fix new findings without expanding the baseline.

## Python import policy

- Declare imports at module scope in the import section, including in tests, scripts, plugins and nested packages. Never put `import` or `from ... import ...` in a function, method or nested function.
- Use module-level `if TYPE_CHECKING:` for type-only dependencies. Resolve cycles by separating shared definitions or qualifying references through a module.
- Keep platform and optional dependencies optional. When a dependency genuinely requires delayed loading, declare the loader at module scope, preserve failure handling and test the unavailable path. Do not hide ordinary imports behind dynamic calls or suppress PLC0415.
- Run `ruff check --isolated --target-version py312 --select PLC0415 --ignore-noqa .` from the repository root.

## Frontend Component Policy

- **MUST use components exported by `@prism/ui` in application code under `frontend/src`.** This includes buttons, inputs, text areas, selects, checkboxes, radios, switches, file pickers/uploads, forms, dialogs, drawers, tabs, tables, pagination, tooltips, and other interactive controls.
- **NEVER add raw native interactive/form elements in `frontend/src`**, including `<button>`, `<input>`, `<textarea>`, `<select>`, `<option>`, `<dialog>`, or native checkbox/radio/file inputs. Hidden elements are not an exception.
- If `@prism/ui` does not support a required behavior or HTML attribute, extend or add the component in `frontend/packages/ui` first, add coverage there, export it through the package public API, and only then consume it from application code.
- Native elements may be used inside `frontend/packages/ui` to implement the design-system primitives. Semantic non-interactive layout/content elements such as `<main>`, `<section>`, `<div>`, `<span>`, headings, paragraphs, and lists remain allowed where appropriate.
- When modifying an existing application component, do not copy nearby raw controls. Replace any raw interactive control touched by the change with the corresponding `@prism/ui` component.

## TypeScript-only plugin UI

- Write all new or modified plugin UI source in strict TypeScript (`.ts` or `.tsx`), including bundled and marketplace plugins. Migrate legacy JavaScript sources when touching them. Do not author JavaScript files or use `@ts-nocheck` to bypass type checking.
- Keep browser-ready JavaScript exclusively as generated output under the plugin's `ui/dist/`. Never edit generated files by hand. Point the plugin descriptor at the compiled single-file ESM entry and include it in releases. The Prism blob loader cannot resolve runtime imports.
- After editing plugin UI source, run its TypeScript build and verify the plugin entry loads. For `performance_audit`, run `frontend/node_modules/.bin/tsc -p backend/plugins/performance_audit/ui/tsconfig.json` from the repository root (use `tsc.cmd` on Windows). Keep the generated entry synchronized with the source.

## Pre-commit gates

- **MUST run `python scripts/check_all.py --fast` from the repository root before every commit** and fix everything it reports. The gate is red or green locally; CI is not the place to find out.
- **The repository ships a git hook that enforces this.** Enable it once per clone with `git config core.hooksPath .githooks`; `.githooks/pre-commit` runs `scripts/check_all.py --fast` and blocks the commit when it fails. `SKIP_CHECK_ALL=1 git commit -m "..."` is the only escape hatch, and it must be used deliberately. A written rule nobody can trip over is not a gate — the `ci` workflow failed 400 times in a row while this rule was already in this file.
- Run the full `python scripts/check_all.py` when the change touches `backend/app`, the frontend API contract, or the documentation inventory.
- **Never let one failing gate hide the others.** From 2026-12-02 to 2026-12-30 the `ci` workflow failed 400 times in a row while its `Test` step never ran even once: the first failing gate short-circuited every later step, so the repository looked broken without a single failing test. Each gate must report its own verdict.
- The backend gate is `pytest --cov=app --cov-report=term-missing:skip-covered --cov-fail-under=85` from `backend/`. The coverage floor is 85 and it may only rise.
- mypy has a ratchet, not a budget: `python scripts/mypy_ratchet.py` (app) and `python scripts/mypy_ratchet.py --scope tests` (tests) must report no new errors against `scripts/mypy-ratchet-baseline.json` and `scripts/mypy-ratchet-baseline-tests.json`. Never make an error disappear by relaxing the baseline or adding an exclude.
- Ruff is pinned to `0.12.3` in CI because a newer default rule set turns the same code from green to red. The repository root carries `ruff.toml` so `scripts/` does not depend on the default rule set of whatever Ruff is installed; keep that pin when adding a job.
- The delivery gate is evidence-based: a file counts as delivered only when this run wrote it or produced a managed artifact for it. When adding a new write path, add the matching evidence channel in `app/services/agents/delivery/` or the run will loop until the turn budget is gone and end as `delivery_incomplete`.
