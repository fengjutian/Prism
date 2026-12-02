"""文档契约校验器的负例测试。

一个只会通过的检查等于没有检查。所以这里每一项都先造一个**具体坏掉**的
文档树，确认校验器**能报出来**；再确认真实的仓库是干净的。

脚本在 `scripts/` 下（仓库级工具），不在 `backend/app` 里，
所以这里按路径加载它。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "check_docs_contract.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("check_docs_contract", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


checker = _load_module()


@pytest.fixture
def fake_docs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """造一个最小的 docs 树，并把校验器的根指向它。"""
    docs = tmp_path / "docs"
    (docs / "features").mkdir(parents=True)
    (docs / "api-contract.md").write_text("", encoding="utf-8")
    (docs / "features" / "README.md").write_text("", encoding="utf-8")
    monkeypatch.setattr(checker, "ROOT", tmp_path)
    monkeypatch.setattr(checker, "DOCS", docs)
    monkeypatch.setattr(checker, "CONTRACT", docs / "api-contract.md")
    monkeypatch.setattr(checker, "FEATURES_INDEX", docs / "features" / "README.md")
    monkeypatch.setattr(
        checker,
        "CODE_BASES",
        (
            tmp_path,
            tmp_path / "backend",
            tmp_path / "backend" / "app",
            tmp_path / "rust-executor",
            tmp_path / "frontend",
        ),
    )
    return docs


# ---------------------------------------------------------------------------
# 真实仓库必须是干净的
# ---------------------------------------------------------------------------


def test_real_repository_is_consistent():
    """真实仓库跑一遍：5 项检查都该通过。"""
    results = checker.run()
    problems = {name: items for name, items in results if items}
    assert not problems, f"真实仓库不该有问题：{problems}"


# ---------------------------------------------------------------------------
# 1. 坏链接
# ---------------------------------------------------------------------------


def test_broken_link_is_reported(fake_docs: Path):
    (fake_docs / "a.md").write_text("见 [不存在的](./missing.md)\n", encoding="utf-8")

    problems = checker.check_links()
    assert problems, "指向不存在文件的链接必须报出来"
    assert "missing.md" in problems[0]


def test_valid_link_is_not_reported(fake_docs: Path):
    (fake_docs / "b.md").write_text("真实内容", encoding="utf-8")
    (fake_docs / "a.md").write_text("见 [存在的](./b.md)\n", encoding="utf-8")

    assert checker.check_links() == []


def test_external_link_is_ignored(fake_docs: Path):
    (fake_docs / "a.md").write_text("见 [外部](https://example.com/x.md)\n", encoding="utf-8")

    assert checker.check_links() == []


# ---------------------------------------------------------------------------
# 2. 契约端点
# ---------------------------------------------------------------------------


def test_documented_but_unimplemented_endpoint_is_reported(fake_docs: Path, monkeypatch):
    monkeypatch.setattr(
        checker,
        "actual_endpoints",
        lambda: {("GET", "/runs")},
    )
    (fake_docs / "api-contract.md").write_text(
        "- `GET /runs`：运行列表\n- `GET /nowhere`：不存在的端点\n", encoding="utf-8"
    )

    problems = checker.check_endpoints()
    assert problems, "契约里写了但没实现的端点必须报出来"
    assert "/nowhere" in problems[0]


def test_implemented_endpoint_is_not_reported(fake_docs: Path, monkeypatch):
    monkeypatch.setattr(checker, "actual_endpoints", lambda: {("GET", "/runs")})
    (fake_docs / "api-contract.md").write_text("- `GET /runs`：运行列表\n", encoding="utf-8")

    assert checker.check_endpoints() == []


# ---------------------------------------------------------------------------
# 3. 事件类型
# ---------------------------------------------------------------------------


def test_documented_but_unemitted_event_is_reported(fake_docs: Path, monkeypatch):
    monkeypatch.setattr(checker, "actual_events", lambda: {"run.started"})
    (fake_docs / "api-contract.md").write_text(
        "事件类型：`run.started`、`run.exploded`。\n", encoding="utf-8"
    )

    problems = checker.check_events()
    assert problems, "契约里写了但没人发的事件必须报出来"
    assert "run.exploded" in problems[0]


def test_emitted_event_is_not_reported(fake_docs: Path, monkeypatch):
    monkeypatch.setattr(checker, "actual_events", lambda: {"run.started"})
    (fake_docs / "api-contract.md").write_text("事件类型：`run.started`。\n", encoding="utf-8")

    assert checker.check_events() == []


# ---------------------------------------------------------------------------
# 4. 功能文档索引
# ---------------------------------------------------------------------------


def test_document_missing_from_index_is_reported(fake_docs: Path):
    (fake_docs / "features" / "orphan.md").write_text("# 孤儿文档\n", encoding="utf-8")

    problems = checker.check_index()
    assert problems, "没进索引的文档必须报出来"
    assert "orphan.md" in problems[0]


def test_index_pointing_to_missing_document_is_reported(fake_docs: Path):
    (fake_docs / "features" / "README.md").write_text(
        "| 功能 | 文档 |\n|---|---|\n| x | [missing.md](missing.md) |\n", encoding="utf-8"
    )

    problems = checker.check_index()
    assert problems, "索引指向不存在的文档必须报出来"
    assert "missing.md" in problems[0]


def test_consistent_index_passes(fake_docs: Path):
    (fake_docs / "features" / "known.md").write_text("# 已知文档\n", encoding="utf-8")
    (fake_docs / "features" / "README.md").write_text(
        "| 功能 | 文档 |\n|---|---|\n| x | [known.md](known.md) |\n", encoding="utf-8"
    )

    assert checker.check_index() == []


# ---------------------------------------------------------------------------
# 5. 代码引用
# ---------------------------------------------------------------------------


def test_missing_code_reference_is_reported(fake_docs: Path):
    (fake_docs / "a.md").write_text("见 `backend/app/does_not_exist.py`。\n", encoding="utf-8")

    problems = checker.check_code_refs()
    assert problems, "引用了不存在的代码位置必须报出来"
    assert "does_not_exist.py" in problems[0]


def test_existing_code_reference_is_not_reported(fake_docs: Path, tmp_path: Path):
    (tmp_path / "backend" / "app").mkdir(parents=True)
    (tmp_path / "backend" / "app" / "real.py").write_text("", encoding="utf-8")
    (fake_docs / "a.md").write_text("见 `backend/app/real.py`。\n", encoding="utf-8")

    assert checker.check_code_refs() == []


def test_reference_to_another_repository_is_ignored(fake_docs: Path):
    """对标对象（Octop）的路径不在本仓——报出来就是噪音。"""
    (fake_docs / "a.md").write_text(
        "对标 Octop 的 `infra/agents/manager.py` 与 `api/routers/agents`。\n",
        encoding="utf-8",
    )

    assert checker.check_code_refs() == []
