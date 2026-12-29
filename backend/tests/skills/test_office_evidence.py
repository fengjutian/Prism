"""证据表渲染器：规格校验、xlsx 结构与路径一致性。

证据表是调研报告唯一的事实来源，所以这里测的重点不是"能生成文件"，而是
**列名/状态/链接不会随模型漂移**：脚本拒绝缺来源的结论，产物带冻结表头、超链接与状态着色。
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from app.services.skills_catalog.skill_paths import render_skill_paths
from app.services.tooling.office.shared import evidence as office_evidence

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "docker" / "executor-office" / "evidence" / "render_evidence.py"
DOCKERFILE = REPO_ROOT / "docker" / "executor-office" / "Dockerfile"
SKILL = REPO_ROOT / "backend" / "app" / "builtin_skills" / "market-research" / "SKILL.md"


def _load_script():
    spec = importlib.util.spec_from_file_location("render_evidence_script", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _item(**overrides) -> dict:
    item = {
        "id": "e-001",
        "question_id": "q1",
        "claim": "2026 年市场规模约 120 亿元",
        "quote": "……原文摘录……",
        "source_url": "https://example.com/report",
        "source_title": "市场研究",
        "published_at": "2026-06-01",
        "fetched_at": "2026-12-06T15:42:11+08:00",
        "confidence": "medium",
        "status": "single_source",
        "corroborated_by": ["e-002"],
    }
    item.update(overrides)
    return item


def _payload(*items, **overrides) -> dict:
    payload = {"question": "AI Agent 市场", "as_of": "2026-12-06T16:00:00+08:00", "items": list(items)}
    payload.update(overrides)
    return payload


# ---------------------------------------------------------------------------
# 路径一致性
# ---------------------------------------------------------------------------


def test_render_script_path_is_consistent_across_skill_dockerfile_and_code():
    skill_text = render_skill_paths(SKILL.read_text(encoding="utf-8"))
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")

    assert SCRIPT.is_file()
    assert office_evidence.EVIDENCE_RENDER_SCRIPT in skill_text
    assert office_evidence.EVIDENCE_RENDER_SCRIPT in dockerfile
    assert "docker/executor-office/evidence/render_evidence.py" in dockerfile


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------


def test_valid_evidence_is_normalized():
    module = _load_script()
    data = module.validate_evidence(_payload(_item()))

    assert data["question"] == "AI Agent 市场"
    assert data["items"][0]["status"] == "single_source"
    assert data["items"][0]["corroborated_by"] == "e-002"


def test_missing_evidence_id_is_rejected():
    module = _load_script()
    with pytest.raises(module.EvidenceError) as exc:
        module.validate_evidence(_payload(_item(id="")))
    assert "id" in str(exc.value)


def test_duplicate_evidence_id_is_rejected():
    module = _load_script()
    with pytest.raises(module.EvidenceError) as exc:
        module.validate_evidence(_payload(_item(), _item(claim="另一条")))
    assert "重复" in str(exc.value)


def test_claim_without_source_url_is_rejected():
    """这是整份技能唯一的硬红线：没有来源的结论不许进表。"""
    module = _load_script()
    with pytest.raises(module.EvidenceError) as exc:
        module.validate_evidence(_payload(_item(source_url="")))
    assert "source_url" in str(exc.value)


def test_non_http_source_is_rejected():
    module = _load_script()
    with pytest.raises(module.EvidenceError):
        module.validate_evidence(_payload(_item(source_url="file:///etc/passwd")))


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"status": "maybe"}, "status"),
        ({"confidence": "sure"}, "confidence"),
        ({"corroborated_by": "e-002"}, "corroborated_by"),
        ({"claim": ""}, "claim"),
    ],
)
def test_invalid_fields_are_rejected(overrides, expected):
    module = _load_script()
    with pytest.raises(module.EvidenceError) as exc:
        module.validate_evidence(_payload(_item(**overrides)))
    assert expected in str(exc.value)


def test_empty_items_are_rejected():
    module = _load_script()
    with pytest.raises(module.EvidenceError):
        module.validate_evidence(_payload())


def test_too_many_items_are_rejected():
    module = _load_script()
    items = [_item(id=f"e-{index:04d}") for index in range(module.MAX_ITEMS + 1)]
    with pytest.raises(module.EvidenceError):
        module.validate_evidence(_payload(*items))


# ---------------------------------------------------------------------------
# 渲染
# ---------------------------------------------------------------------------


def test_render_writes_a_structured_workbook(tmp_path):
    openpyxl = pytest.importorskip("openpyxl", reason="openpyxl 是执行器镜像依赖")
    module = _load_script()
    output = tmp_path / "evidence.xlsx"

    module.render(_payload(_item(), _item(id="e-002", status="verified")), output)

    book = openpyxl.load_workbook(output)
    assert book.sheetnames == ["说明", "证据表"]

    sheet = book["证据表"]
    headers = [cell.value for cell in sheet[1]]
    assert headers[0] == "证据编号"
    assert "结论" in headers
    assert "来源链接" in headers
    assert "状态" in headers

    # 链接是真的超链接，不是一段文本
    url_cell = sheet.cell(row=2, column=headers.index("来源链接") + 1)
    assert url_cell.hyperlink is not None
    assert url_cell.hyperlink.target == "https://example.com/report"

    # 冻结表头 + 自动筛选：表一大就必须有
    assert sheet.freeze_panes == "A2"
    assert sheet.auto_filter.ref is not None

    # 状态着色：verified 与 single_source 不是同一个底色
    status_column = headers.index("状态") + 1
    verified = sheet.cell(row=3, column=status_column)
    assert verified.fill.fgColor.rgb.endswith("E7F6EC")

    meta = book["说明"]
    assert meta["B1"].value == "AI Agent 市场"


def test_render_rejects_before_writing_anything(tmp_path):
    module = _load_script()
    output = tmp_path / "evidence.xlsx"
    with pytest.raises(module.EvidenceError):
        module.render(_payload(_item(source_url="")), output)
    assert not output.exists()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_check_reports_openpyxl(tmp_path, capsys):
    module = _load_script()
    assert module.main(["--check"]) in (0, 1)
    assert "evidence" in capsys.readouterr().out


def test_cli_invalid_evidence_exits_with_code_2(tmp_path, capsys):
    module = _load_script()
    path = tmp_path / "evidence.json"
    path.write_text(json.dumps(_payload(_item(id=""))), encoding="utf-8")

    assert module.main([str(path), str(tmp_path / "out.xlsx")]) == 2
    assert "evidence invalid" in capsys.readouterr().out


def test_cli_accepts_bom_encoded_json(tmp_path, capsys):
    module = _load_script()
    path = tmp_path / "evidence.json"
    payload = json.dumps(_payload(_item()), ensure_ascii=False).encode("utf-8")
    path.write_bytes(b"\xef\xbb\xbf" + payload)

    assert module.read_evidence(path)["items"][0]["id"] == "e-001"


def test_cli_rejects_non_xlsx_output(tmp_path, capsys):
    module = _load_script()
    path = tmp_path / "evidence.json"
    path.write_text(json.dumps(_payload(_item())), encoding="utf-8")

    assert module.main([str(path), str(tmp_path / "out.csv")]) == 2
    assert "xlsx" in capsys.readouterr().out
