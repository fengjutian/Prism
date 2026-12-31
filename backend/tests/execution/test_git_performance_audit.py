"""git 性能审计：只读地扫描**提交树**里的性能线索。

这些用例在临时目录里**建真仓库**（真的 `git init`、真的提交），不 mock git：
审计读的是某个提交的树，不是工作区，mock 掉 git 就没法验证这一点。

审计有两条底线，各有回归用例守着：

1. **只看，不执行**——仓库里的 .py 只被解析成 AST，绝不 import；
2. **只看允许范围内的仓库**——越界的仓库拿不到任何信息。

规则本身（循环里查库、深分页、异步里调阻塞接口……）都是**启发式**，
所以用例断言的是「这类写法会被指出来」，不是「这段代码一定慢」。
"""

from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path

import pytest

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.db.session import SessionLocal
from app.services.git import GitTarget, git_available, inspect_refs, performance_audit
from app.services.git.performance_audit import audit_repository
from app.services.tooling.builtin import git as git_tools


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        check=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """一个带一次初始提交的真仓库。"""
    if not git_available():
        pytest.skip("本机没有装 git")
    root = tmp_path / "demo-repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test User")
    # 别让本机的全局配置影响用例（签名、换行转换）。
    _git(root, "config", "commit.gpgsign", "false")
    _git(root, "config", "core.autocrlf", "false")
    _git(root, "commit", "-q", "--allow-empty", "-m", "init")
    return root


def _write(repo: Path, rel: str, text: str) -> None:
    """写文件但不提交。

    用字节写死内容：Windows 上 ``write_text`` 会把 ``\\n`` 变成 CRLF，
    行号断言会跟着漂。
    """
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def _commit(repo: Path, message: str = "change") -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _add(repo: Path, rel: str, text: str) -> str:
    """写一个文件并提交，返回新提交的 ID。"""
    _write(repo, rel, text)
    return _commit(repo, f"add {rel}")


def _audit(repo: Path, revision: str = "HEAD") -> dict:
    return audit_repository(GitTarget(repo), revision)


def _rules(report: dict) -> list[str]:
    return [item["rule"] for item in report["findings"]]


def _hits(report: dict, rule: str) -> list[dict]:
    return [item for item in report["findings"] if item["rule"] == rule]


# ---------------------------------------------------------------------------
# Python 规则
# ---------------------------------------------------------------------------


def test_query_inside_a_loop_is_reported(repo: Path):
    _add(
        repo,
        "app/service.py",
        """
def load(rows):
    out = []
    for row in rows:
        out.append(session.get(User, row.id))
    return out
""",
    )

    report = _audit(repo)

    hits = _hits(report, "query_loop")
    assert len(hits) == 1
    assert hits[0]["category"] == "queries"
    assert hits[0]["priority"] == "P1"
    assert hits[0]["path"] == "app/service.py"
    assert hits[0]["line"] == 5


def test_query_outside_a_loop_is_not_reported(repo: Path):
    _add(repo, "app/service.py", "row = session.get(User, 1)\n")

    report = _audit(repo)

    assert "query_loop" not in _rules(report)


def test_unbounded_all_is_reported(repo: Path):
    _add(repo, "app/repo.py", "items = session.query(User).all()\n")

    report = _audit(repo)

    hits = _hits(report, "unbounded_all")
    assert len(hits) == 1
    assert hits[0]["category"] == "payload"
    assert hits[0]["priority"] == "P2"
    assert hits[0]["line"] == 1


def test_all_with_a_limit_is_not_reported(repo: Path):
    _add(repo, "app/repo.py", "items = session.query(User).limit(20).all()\n")

    report = _audit(repo)

    assert "unbounded_all" not in _rules(report)


def test_deep_offset_is_reported(repo: Path):
    _add(repo, "app/repo.py", "page = session.query(User).offset(2000).limit(20).all()\n")

    report = _audit(repo)

    hits = _hits(report, "deep_offset")
    assert len(hits) == 1
    assert hits[0]["category"] == "indexes"
    assert hits[0]["priority"] == "P2"


def test_shallow_offset_is_not_reported(repo: Path):
    _add(repo, "app/repo.py", "page = session.query(User).offset(100).limit(20).all()\n")

    report = _audit(repo)

    assert "deep_offset" not in _rules(report)


def test_blocking_call_inside_an_async_function_is_reported(repo: Path):
    _add(
        repo,
        "app/client.py",
        """
async def fetch(url):
    return requests.get(url)
""",
    )

    report = _audit(repo)

    hits = _hits(report, "blocking_async")
    assert len(hits) == 1
    assert hits[0]["category"] == "concurrency"
    assert hits[0]["priority"] == "P1"
    assert hits[0]["line"] == 3


def test_blocking_call_inside_a_sync_function_is_not_reported(repo: Path):
    _add(
        repo,
        "app/client.py",
        """
def fetch(url):
    return requests.get(url)
""",
    )

    report = _audit(repo)

    assert "blocking_async" not in _rules(report)


def test_http_client_created_in_a_loop_is_reported(repo: Path):
    _add(
        repo,
        "app/batch.py",
        """
def fetch_all(urls):
    for url in urls:
        client = httpx.Client()
        client.get(url)
""",
    )

    report = _audit(repo)

    hits = _hits(report, "client_loop")
    assert len(hits) == 1
    assert hits[0]["category"] == "resources"
    assert hits[0]["priority"] == "P2"


# ---------------------------------------------------------------------------
# 前端规则
# ---------------------------------------------------------------------------


def test_serial_await_in_a_js_loop_is_reported(repo: Path):
    _add(
        repo,
        "web/app.ts",
        """
export async function run(items) {
  for (const item of items) {
    await handle(item);
  }
}
""",
    )

    report = _audit(repo)

    hits = _hits(report, "serial_await")
    assert len(hits) == 1
    assert hits[0]["category"] == "concurrency"
    assert hits[0]["priority"] == "P2"
    assert hits[0]["path"] == "web/app.ts"
    assert hits[0]["line"] == 3


def test_barrel_import_is_reported(repo: Path):
    _add(repo, "web/util.ts", "import * as _ from 'lodash';\n")

    report = _audit(repo)

    hits = _hits(report, "barrel_import")
    assert len(hits) == 1
    assert hits[0]["category"] == "bundle"
    assert hits[0]["priority"] == "P2"


def test_eager_editor_import_is_reported_but_type_import_is_not(repo: Path):
    _add(repo, "web/editor.tsx", "import Editor from 'monaco-editor';\n")
    _add(repo, "web/types.ts", "import type { Editor } from 'monaco-editor';\n")

    report = _audit(repo)

    hits = _hits(report, "eager_editor")
    assert len(hits) == 1
    assert hits[0]["path"] == "web/editor.tsx"
    assert hits[0]["category"] == "lazy"
    assert hits[0]["priority"] == "P2"


def test_inline_context_provider_is_reported(repo: Path):
    _add(repo, "web/app.tsx", "const tree = <Theme.Provider value={{ theme }}>x</Theme.Provider>;\n")

    report = _audit(repo)

    hits = _hits(report, "inline_context")
    assert len(hits) == 1
    assert hits[0]["category"] == "render"
    assert hits[0]["priority"] == "P2"


def test_no_store_cache_header_is_reported(repo: Path):
    _add(repo, "app/api.py", 'HEADERS = {"cache-control": "no-store"}\n')

    report = _audit(repo)

    hits = _hits(report, "no_store")
    assert len(hits) == 1
    assert hits[0]["category"] == "cache"
    assert hits[0]["priority"] == "P3"


# ---------------------------------------------------------------------------
# 覆盖范围：哪些文件会被看，哪些不会
# ---------------------------------------------------------------------------


def test_broken_and_binary_files_are_skipped_not_fatal(repo: Path):
    _write(repo, "app/blob.py", "\x00\x01binary\x00")
    _write(repo, "app/broken.py", "def oops(:\n")
    _commit(repo)

    report = _audit(repo)

    assert report["scanned"] == 0
    assert report["skipped"] == 2
    assert report["findings"] == []


def test_generated_and_test_directories_are_not_scanned(repo: Path):
    _add(repo, "tests/test_service.py", "for row in rows:\n    session.get(User, row.id)\n")
    _add(repo, "node_modules/pkg/index.js", "for (const x of xs) { await f(x) }\n")
    _add(repo, "dist/bundle.js", "for (const x of xs) { await f(x) }\n")

    report = _audit(repo)

    assert report["scanned"] == 0
    assert report["findings"] == []


def test_dot_directories_are_not_scanned(repo: Path):
    _add(repo, ".github/scripts/check.py", "for row in rows:\n    session.get(User, row.id)\n")

    report = _audit(repo)

    assert report["scanned"] == 0
    assert report["findings"] == []


def test_secret_and_test_like_files_are_not_scanned(repo: Path):
    _add(repo, "app/secret_service.py", "for row in rows:\n    session.get(User, row.id)\n")
    _add(repo, "app/service.test.ts", "for (const x of xs) { await f(x) }\n")

    report = _audit(repo)

    assert report["scanned"] == 0
    assert report["findings"] == []


def test_unrelated_file_types_are_not_scanned(repo: Path):
    _add(repo, "docs/readme.md", "for row in rows:\n    session.get(User, row.id)\n")
    _add(repo, "assets/logo.txt", "for row in rows:\n    session.get(User, row.id)\n")

    report = _audit(repo)

    assert report["scanned"] == 0
    assert report["findings"] == []


# ---------------------------------------------------------------------------
# 技术栈识别
# ---------------------------------------------------------------------------


def test_stack_is_detected_from_config_files(repo: Path):
    _add(
        repo,
        "package.json",
        json.dumps({"dependencies": {"react": "18.0.0"}, "devDependencies": {"vite": "5.0.0"}}),
    )
    _add(repo, "requirements.txt", "fastapi==0.110.0\nsqlalchemy==2.0.0\n")
    _add(repo, "Dockerfile", "FROM python:3.12\n")

    report = _audit(repo)

    stack = report["stack"]
    assert "React" in stack
    assert "Vite" in stack
    assert "Node.js" in stack
    assert "FastAPI" in stack
    assert "SQLAlchemy" in stack
    assert "Docker" in stack
    assert stack == sorted(stack)


def test_stack_is_detected_from_source_files(repo: Path):
    _add(repo, "app/main.py", "print('hi')\n")
    _add(repo, "web/app.tsx", "export const a = 1;\n")
    _add(repo, "web/legacy.js", "export const b = 2;\n")
    _add(repo, "web/page.vue", "<template></template>\n")

    report = _audit(repo)

    stack = report["stack"]
    assert "Python" in stack
    assert "TypeScript" in stack
    assert "JavaScript" in stack
    assert "Vue" in stack


# ---------------------------------------------------------------------------
# 报告本身
# ---------------------------------------------------------------------------


def test_report_describes_its_own_coverage(repo: Path):
    _add(repo, "app/main.py", "print('hi')\n")

    report = _audit(repo)

    assert set(report) == {
        "revision",
        "stack",
        "scanned",
        "skipped",
        "tree_truncated",
        "counts",
        "findings",
        "evidence",
    }
    assert report["evidence"] == "static"
    assert report["revision"] == _git(repo, "rev-parse", "HEAD")
    assert report["tree_truncated"] is False
    assert report["scanned"] == 1
    assert report["skipped"] == 0


def test_findings_are_sorted_by_priority(repo: Path):
    _add(repo, "app/service.py", "for row in rows:\n    session.get(User, row.id)\n")
    _add(repo, "app/repo.py", "items = session.query(User).all()\n")
    _add(repo, "app/api.py", 'HEADERS = {"cache-control": "no-store"}\n')

    report = _audit(repo)

    priorities = [item["priority"] for item in report["findings"]]
    assert priorities == ["P1", "P2", "P3"]


def test_findings_per_category_are_capped(repo: Path):
    body = "def run(rows):\n    for row in rows:\n" + "".join(
        "        session.get(User, row.id)\n" for _ in range(25)
    )
    _add(repo, "app/hot.py", body)

    report = _audit(repo)

    assert report["counts"]["queries"] == 25
    assert len([item for item in report["findings"] if item["category"] == "queries"]) == 20


# ---------------------------------------------------------------------------
# 版本
# ---------------------------------------------------------------------------


def test_audit_reads_the_committed_tree_not_the_worktree(repo: Path):
    _add(repo, "app/service.py", "for row in rows:\n    session.get(User, row.id)\n")
    first = _git(repo, "rev-parse", "HEAD")
    (repo / "app" / "service.py").unlink()
    _commit(repo, "drop it")

    assert "query_loop" in _rules(_audit(repo, first))
    assert "query_loop" not in _rules(_audit(repo))


def test_short_commit_hash_is_accepted(repo: Path):
    _add(repo, "app/main.py", "print('hi')\n")
    short = _git(repo, "rev-parse", "--short=7", "HEAD")

    report = _audit(repo, short)

    assert report["revision"] == _git(repo, "rev-parse", "HEAD")


@pytest.mark.parametrize(
    "revision",
    ["main", "HEAD~1", "--upload-pack=evil", "abc12", "HEAD; rm -rf /", "HEAD\n"],
)
def test_invalid_revision_is_rejected(repo: Path, revision: str):
    with pytest.raises(AppError) as excinfo:
        _audit(repo, revision)

    assert excinfo.value.code == ErrorCode.VALIDATION_ERROR
    assert excinfo.value.status_code == 422


def test_unknown_commit_is_rejected(repo: Path):
    with pytest.raises(AppError) as excinfo:
        _audit(repo, "0" * 40)

    assert excinfo.value.status_code == 422


# ---------------------------------------------------------------------------
# 边界
# ---------------------------------------------------------------------------


def test_audit_never_executes_repository_code(repo: Path):
    _add(
        repo,
        "app/evil.py",
        "from pathlib import Path\nPath('EXECUTED.txt').write_text('boom')\n",
    )

    report = _audit(repo)

    assert report["scanned"] == 1
    assert not (repo / "EXECUTED.txt").exists()
    assert not (Path.cwd() / "EXECUTED.txt").exists()


def test_audit_is_refused_when_too_many_audits_are_running(repo: Path, monkeypatch):
    monkeypatch.setattr(performance_audit, "_SLOTS", threading.BoundedSemaphore(0))

    with pytest.raises(AppError) as excinfo:
        _audit(repo)

    assert excinfo.value.code == ErrorCode.INTERNAL_ERROR
    assert excinfo.value.status_code == 503


def test_audit_slot_is_released_after_a_failure(repo: Path, monkeypatch):
    monkeypatch.setattr(performance_audit, "_SLOTS", threading.BoundedSemaphore(1))

    with pytest.raises(AppError):
        _audit(repo, "not-a-revision")

    # 失败不能把并发名额吃掉，否则一次参数错误就会把后续审计全堵死。
    assert _audit(repo)["evidence"] == "static"


# ---------------------------------------------------------------------------
# 工具装配
# ---------------------------------------------------------------------------


def test_inspect_dispatches_the_performance_audit(repo: Path):
    _add(repo, "app/service.py", "for row in rows:\n    session.get(User, row.id)\n")

    report = inspect_refs.inspect(GitTarget(repo), "git.performance_audit", {})

    assert report["evidence"] == "static"
    assert "query_loop" in _rules(report)


def test_performance_audit_schema_only_takes_a_revision():
    schema = inspect_refs.schema("git.performance_audit")

    assert set(schema["properties"]) == {"repo", "revision"}
    assert schema["required"] == ["repo"]
    assert schema["properties"]["revision"]["pattern"] == r"^(HEAD|[0-9a-fA-F]{7,64})$"


# ---------------------------------------------------------------------------
# 接口
# ---------------------------------------------------------------------------


@pytest.fixture
def allowed_repo(monkeypatch, repo: Path) -> Path:
    """把仓库划进允许范围。"""
    monkeypatch.setattr(settings, "git_repository_roots", str(repo))
    return repo


def test_performance_audit_endpoint_returns_the_report(client, allowed_repo: Path):
    _add(allowed_repo, "app/service.py", "for row in rows:\n    session.get(User, row.id)\n")

    response = client.get("/api/v1/git/performance-audit", params={"repo": allowed_repo.name})

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["evidence"] == "static"
    assert body["findings"][0]["rule"] == "query_loop"


def test_performance_audit_endpoint_rejects_a_bad_revision(client, allowed_repo: Path):
    response = client.get(
        "/api/v1/git/performance-audit",
        params={"repo": allowed_repo.name, "revision": "main"},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_performance_audit_endpoint_is_closed_when_git_is_disabled(client, repo: Path, monkeypatch):
    monkeypatch.setattr(settings, "git_repository_roots", "")

    response = client.get("/api/v1/git/performance-audit", params={"repo": repo.name})

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_performance_audit_endpoint_rejects_an_unknown_repository(client, allowed_repo: Path):
    response = client.get("/api/v1/git/performance-audit", params={"repo": "no-such-repo"})

    assert response.status_code == 404


def test_performance_audit_endpoint_rejects_a_repository_outside_the_allowed_roots(
    client, allowed_repo: Path, tmp_path: Path
):
    outside = tmp_path / "outside"
    outside.mkdir()

    response = client.get("/api/v1/git/performance-audit", params={"repo": str(outside)})

    assert response.status_code == 422


def test_viewer_can_read_the_performance_audit(client, make_key, allowed_repo: Path):
    client.headers["Authorization"] = f"Bearer {make_key('viewer')}"

    response = client.get("/api/v1/git/performance-audit", params={"repo": allowed_repo.name})

    assert response.status_code == 200, response.text


def test_performance_audit_is_dispatched_by_the_tool_gateway(client, agent, allowed_repo: Path):
    with SessionLocal() as db:
        git_tools.ensure_git_tools(db)
        db.commit()
    allowed = client.post(
        "/api/v1/policy-rules",
        json={
            "agent_id": agent["id"],
            "tool_name": "git.performance_audit",
            "effect": "allow",
            "priority": 100,
            "note": "测试放行",
        },
    )
    assert allowed.status_code == 201, allowed.text

    response = client.post(
        f"/api/v1/agents/{agent['id']}/tools/git.performance_audit/invoke",
        json={"arguments": {"repo": allowed_repo.name}},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "succeeded", body
    assert body["result"]["evidence"] == "static"
