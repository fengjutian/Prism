"""`scripts/count_inventory.py` 的负例测试。

跟 test_docs_contract.py 同一个理由：只会通过的检查等于没有检查。这里造一份
最小的文档，确认三件事——

1. `--write` 后 `--strict` 通过；
2. 手改了指标块（模拟文档漂移）后 `--strict` 必须失败，而不是静默放过；
3. 标记被误删时要直接报错，不能悄悄什么都不做。

脚本在 `scripts/` 下（仓库级工具），不在 `backend/app` 里，所以按路径加载。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "count_inventory.py"

MARKERS = "<!-- inventory-metrics:start -->\n旧内容\n<!-- inventory-metrics:end -->\n"


def _load_module():
    spec = importlib.util.spec_from_file_location("count_inventory", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


counter = _load_module()

# 固定的实测值：不读真实仓库，测试才不会随代码增长而变红。
FAKE_METRICS = {
    "app_files": 3,
    "app_lines": 1234,
    "api_files": 2,
    "routers": 4,
    "endpoints": 5,
    "fe_files": 6,
    "fe_lines": 789,
    "views": 7,
    "tools": ["artifact.read", "echo", "git.status"],
    "test_files": 8,
    "test_funcs": 90,
    "rust_tests": 1,
}


@pytest.fixture
def fake_doc(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    doc = tmp_path / "inventory.md"
    doc.write_text("# 标题\n\n## 0. 规模对照\n\n" + MARKERS, encoding="utf-8")
    monkeypatch.setattr(counter, "DOC", doc)
    monkeypatch.setattr(counter, "measure", lambda: dict(FAKE_METRICS))
    return doc


def test_write_then_strict_passes(fake_doc: Path) -> None:
    assert counter.main(["--write"]) == 0
    text = fake_doc.read_text(encoding="utf-8")
    assert "1,234" in text  # 行数带千分位，且是实测值
    assert "7 个视图" in text
    assert counter.main(["--strict"]) == 0


def test_hand_edited_block_fails_strict(fake_doc: Path) -> None:
    assert counter.main(["--write"]) == 0
    stale = fake_doc.read_text(encoding="utf-8").replace("1,234", "10,400")
    fake_doc.write_text(stale, encoding="utf-8")
    assert counter.main(["--strict"]) == 1


def test_missing_markers_is_an_error(fake_doc: Path) -> None:
    fake_doc.write_text("# 标题\n\n没有标记\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        counter.main(["--write"])
