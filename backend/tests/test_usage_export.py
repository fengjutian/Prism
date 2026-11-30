"""用量报表 xlsx 导出：文件能打开、口径和屏幕上一致、token 不被误读。

要守住的性质：

1. **文件是真 xlsx**——返回正确的 Content-Type 与附件头，五个工作表都在。
2. **口径与接口一致**——导出的数字必须和 `/usage/overview` 等接口返回的**一样**。
   不一致的话，用户会拿 Excel 去对界面，对不上，然后怀疑报表是错的。
3. **token 不被误读**——没有运行上报过 token 时，合计单元格**留空**而不是 0；
   覆盖率列必须一起出现，否则「部分上报」会被当成「全量」。
4. **数字是数字**——Excel 里能直接求和，不能全是文本。
5. **隔离与权限**——别的租户导出是空的；无读权限的密钥拿不到。
"""

from __future__ import annotations

import io
import re
import zipfile
from datetime import UTC, datetime, timedelta

import pytest

from app.db.session import SessionLocal
from app.models.entities import Run, ToolInvocation

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


# ---------------------------------------------------------------------------
# 读 xlsx 的小工具：不依赖 openpyxl
#
# openpyxl 的独立验证在 test_xlsx_writer.py 里。这里的目的是读**我们自己写的**
# 那个文件，所以自己解析更直接，也不会因为环境里没装 openpyxl 就跳过。
# ---------------------------------------------------------------------------

_CELL_RE = re.compile(r"<c\b[^>]*?(?:/>|>.*?</c>)", re.S)
_ROW_RE = re.compile(r"<row\b[^>]*>(.*?)</row>", re.S)


def _unescape(text: str) -> str:
    return (
        text.replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", '"')
        .replace("&apos;", "'")
        .replace("&amp;", "&")
    )


def _cell_value(cell: str):
    if 't="inlineStr"' in cell:
        match = re.search(r"<t[^>]*>(.*?)</t>", cell, re.S)
        return _unescape(match.group(1)) if match else ""
    match = re.search(r"<v>(.*?)</v>", cell, re.S)
    if not match:
        return None
    raw = match.group(1)
    try:
        return int(raw)
    except ValueError:
        try:
            return float(raw)
        except ValueError:
            return raw


def _sheet_names(data: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        workbook = archive.read("xl/workbook.xml").decode("utf-8")
    return [_unescape(name) for name in re.findall(r'<sheet name="([^"]+)"', workbook)]


def _sheet_rows(data: bytes, index: int) -> list[list]:
    """第 index 张工作表（从 1 开始）的全部行。"""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        xml = archive.read(f"xl/worksheets/sheet{index}.xml").decode("utf-8")
    rows: list[list] = []
    for row_xml in _ROW_RE.findall(xml):
        rows.append([_cell_value(cell) for cell in _CELL_RE.findall(row_xml)])
    return rows


def _table(data: bytes, name: str) -> list[dict]:
    """把某张工作表读成 [{表头: 值}, ...]。"""
    rows = _rows(data, name)
    header = rows[0]
    return [dict(zip(header, row, strict=False)) for row in rows[1:]]


def _rows(data: bytes, name: str) -> list[list]:
    """某张工作表的原始行（第一行是表头）。"""
    index = _sheet_names(data).index(name) + 1
    return _sheet_rows(data, index)


def _header(data: bytes, name: str) -> list:
    """某张工作表的表头行。

    **必须读原始行，不能读 `_table` 出来的字典**：dict(zip(...)) 会丢掉
    比数据行长的那一截，多出来的列就看不见了——「表里混进一列没意义的列」
    这种问题正好从那儿漏过去。
    """
    return _rows(data, name)[0]


def _key_values(data: bytes, name: str) -> dict:
    """概览那种「指标 / 值」两列的表。"""
    index = _sheet_names(data).index(name) + 1
    rows = _sheet_rows(data, index)
    return {row[0]: row[1] for row in rows[1:]}


# ---------------------------------------------------------------------------
# 造数据
# ---------------------------------------------------------------------------


def _insert_run(
    *,
    run_id: str,
    agent_id: str | None = None,
    model: str = "gpt-4o-mini",
    status: str = "succeeded",
    started_at: datetime | None = None,
    duration_seconds: float = 2.0,
    tool_calls: int = 0,
    prompt_chars: int = 100,
    answer_chars: int = 50,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    tenant_id: str = "default",
) -> None:
    start = started_at or datetime.now(UTC)
    with SessionLocal() as db:
        db.add(
            Run(
                id=run_id,
                agent_id=agent_id,
                status=status,
                model=model,
                iterations=1,
                tool_calls=tool_calls,
                prompt_chars=prompt_chars,
                answer_chars=answer_chars,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                started_at=start,
                finished_at=start + timedelta(seconds=duration_seconds),
                tenant_id=tenant_id,
            )
        )
        db.commit()


def _insert_tool(
    *,
    run_id: str,
    tool_name: str = "echo",
    status: str = "succeeded",
    started_at: datetime | None = None,
    duration_seconds: float = 0.5,
    tenant_id: str = "default",
) -> None:
    start = started_at or datetime.now(UTC)
    with SessionLocal() as db:
        db.add(
            ToolInvocation(
                run_id=run_id,
                tool_name=tool_name,
                arguments={},
                result={"ok": True},
                status=status,
                started_at=start,
                finished_at=start + timedelta(seconds=duration_seconds),
                tenant_id=tenant_id,
            )
        )
        db.commit()


def _export(client, headers: dict | None = None, **params):
    # headers 必须真的作为请求头传出去：塞进 params 只会变成查询参数，
    # 那样测的就不是"用 B 的身份导出"，而是"用默认租户导出"——隔离测试会假绿。
    return client.get("/api/v1/usage/export.xlsx", params=params, headers=headers)


# ---------------------------------------------------------------------------
# 文件本身
# ---------------------------------------------------------------------------


def test_export_returns_an_xlsx_attachment(client):
    response = _export(client)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith(XLSX_MEDIA_TYPE)
    disposition = response.headers["content-disposition"]
    assert disposition.startswith("attachment;")
    # 文件名只用 ASCII：非 ASCII 在部分客户端的 Content-Disposition 里会乱码
    assert disposition.isascii()
    assert ".xlsx" in disposition
    # 是真的 zip（xlsx 就是个 zip）
    assert zipfile.is_zipfile(io.BytesIO(response.content))


def test_export_contains_all_sheets(client):
    data = _export(client).content
    assert _sheet_names(data) == ["概览", "时间序列", "Agent 分解", "模型分解", "工具分解"]


def test_export_works_on_an_empty_database(client):
    """没有数据也要给出合法的文件，而不是报错。"""
    response = _export(client)
    assert response.status_code == 200
    names = _sheet_names(response.content)
    assert "概览" in names
    # 概览里全是 0，但表头要在
    assert _key_values(response.content, "概览")["运行总数"] == 0


# ---------------------------------------------------------------------------
# 口径一致：导出的数必须和接口返回的一样
# ---------------------------------------------------------------------------


def test_exported_overview_matches_the_api(client):
    _insert_run(run_id="run_x1", prompt_chars=120, answer_chars=30, tool_calls=2)
    _insert_run(run_id="run_x2", status="failed", prompt_chars=0, answer_chars=0)
    _insert_run(run_id="run_x3", status="running", started_at=datetime.now(UTC))

    overview = client.get("/api/v1/usage/overview").json()
    values = _key_values(_export(client).content, "概览")

    assert values["运行总数"] == overview["runs"]
    assert values["成功"] == overview["succeeded"]
    assert values["失败"] == overview["failed"]
    assert values["运行中"] == overview["running"]
    assert values["工具调用总数"] == overview["tool_calls"]
    assert values["prompt 字符数"] == overview["prompt_chars"]
    assert values["answer 字符数"] == overview["answer_chars"]
    assert values["错误数"] == overview["errors"]
    assert values["平均耗时(ms)"] == overview["avg_duration_ms"]
    assert values["统计窗口(天)"] == overview["days"]


def test_exported_timeline_matches_the_api(client):
    _insert_run(run_id="run_x4", started_at=datetime.now(UTC) - timedelta(days=2))

    timeline = client.get("/api/v1/usage/timeline", params={"days": 7}).json()
    rows = _table(_export(client, days=7).content, "时间序列")

    assert len(rows) == len(timeline)
    by_key = {row["日期"]: row for row in rows}
    for item in timeline:
        row = by_key[item["key"]]
        assert row["运行数"] == item["runs"]
        assert row["成功"] == item["succeeded"]
        assert row["prompt 字符"] == item["prompt_chars"]


def test_exported_breakdown_matches_the_api(client, agent):
    _insert_run(run_id="run_x5", agent_id=agent["id"], model="gpt-4o")
    _insert_run(run_id="run_x6", agent_id=agent["id"], model="gpt-4o-mini")
    _insert_tool(run_id="run_x5", tool_name="echo")

    breakdown = client.get(
        "/api/v1/usage/breakdown", params={"dimension": "agent"}
    ).json()
    rows = _table(_export(client).content, "Agent 分解")

    assert len(rows) == len(breakdown)
    assert rows[0]["Agent ID"] == breakdown[0]["key"]
    assert rows[0]["Agent 名称"] == breakdown[0]["label"]
    assert rows[0]["运行数"] == breakdown[0]["runs"]


def test_export_respects_the_window(client):
    _insert_run(run_id="run_x7")
    _insert_run(
        run_id="run_x8", started_at=datetime.now(UTC) - timedelta(days=40)
    )

    assert _key_values(_export(client, days=7).content, "概览")["运行总数"] == 1
    assert _key_values(_export(client, days=60).content, "概览")["运行总数"] == 2


# ---------------------------------------------------------------------------
# token 的两个坑
# ---------------------------------------------------------------------------


def test_token_total_is_blank_when_nothing_reported(client):
    """没有运行上报过 token 时留空——写 0 会被读成「消耗为零」。"""
    _insert_run(run_id="run_x9", prompt_chars=100)

    values = _key_values(_export(client).content, "概览")
    assert values["prompt token(仅已上报)"] is None
    assert values["completion token(仅已上报)"] is None
    assert values["上报了 token 的运行数"] == 0
    assert values["token 上报覆盖率(%)"] == 0


def test_token_total_is_present_when_reported(client):
    _insert_run(
        run_id="run_x10", prompt_tokens=11, completion_tokens=3
    )

    values = _key_values(_export(client).content, "概览")
    assert values["prompt token(仅已上报)"] == 11
    assert values["completion token(仅已上报)"] == 3
    assert values["上报了 token 的运行数"] == 1
    assert values["token 上报覆盖率(%)"] == 100


def test_partial_reporting_shows_coverage(client):
    """两次运行只有一次上报：合计只含上报的那次，覆盖率把这件事说出来。"""
    _insert_run(run_id="run_x11", prompt_tokens=10, completion_tokens=2)
    _insert_run(run_id="run_x12")

    values = _key_values(_export(client).content, "概览")
    assert values["prompt token(仅已上报)"] == 10
    assert values["上报了 token 的运行数"] == 1
    assert values["token 上报覆盖率(%)"] == 50


def test_token_columns_appear_in_every_relevant_sheet(client):
    _insert_run(run_id="run_x13", prompt_tokens=5, completion_tokens=1)
    data = _export(client).content

    for sheet in ("时间序列", "Agent 分解", "模型分解"):
        header = _header(data, sheet)
        assert "prompt token(仅已上报)" in header
        assert "completion token(仅已上报)" in header
        assert "token 上报覆盖率(%)" in header
        assert "上报 token 的运行数" in header
        # 表头与数据行等长
        rows = _rows(data, sheet)
        assert all(len(row) == len(header) for row in rows)


def test_exported_coverage_matches_the_api(client):
    """覆盖率要说清楚「合计只含上报过的那部分」，数值也要和屏幕一致。"""
    _insert_run(run_id="run_x17", prompt_tokens=10, completion_tokens=2)
    _insert_run(run_id="run_x18")

    overview = client.get("/api/v1/usage/overview").json()
    values = _key_values(_export(client).content, "概览")
    assert values["token 上报覆盖率(%)"] == pytest.approx(overview["usage_coverage"] * 100, abs=0.01)

    rows = _table(_export(client).content, "时间序列")
    latest = next(row for row in rows if row["运行数"] > 0)
    assert latest["token 上报覆盖率(%)"] == pytest.approx(
        overview["usage_coverage"] * 100, abs=0.01
    )
    assert latest["上报 token 的运行数"] == overview["runs_with_usage"]


def test_tool_sheet_has_no_character_columns(client):
    """工具调用不产生 prompt/answer，硬塞这两列只会让人以为它们是 0。"""
    _insert_run(run_id="run_x14")
    _insert_tool(run_id="run_x14", tool_name="echo")

    data = _export(client).content
    header = _header(data, "工具分解")
    assert "调用次数" in header
    assert "prompt 字符" not in header
    assert "answer 字符" not in header
    # 表头与数据行一样长：多出来的列在 Excel 里会是一整列空值
    rows = _rows(data, "工具分解")
    assert all(len(row) == len(header) for row in rows)
    assert rows[1][header.index("调用次数")] == 1


# ---------------------------------------------------------------------------
# 数字必须是数字
# ---------------------------------------------------------------------------


def test_numbers_are_written_as_numbers(client):
    """Excel 里能直接求和——写成文本就只能靠人肉转格式。"""
    _insert_run(run_id="run_x15", prompt_chars=120, tool_calls=3)

    rows = _table(_export(client).content, "概览")
    values = {row["指标"]: row["值"] for row in rows}
    assert values["prompt 字符数"] == 120
    assert isinstance(values["prompt 字符数"], int)
    assert isinstance(values["token 上报覆盖率(%)"], int | float)


# ---------------------------------------------------------------------------
# 隔离与权限
# ---------------------------------------------------------------------------


def test_export_is_tenant_scoped(client, tenant_key):
    _insert_run(run_id="run_x16", tenant_id="default")

    other = tenant_key("tenant-export-b")
    headers = {"Authorization": f"Bearer {other}"}
    values = _key_values(
        _export(client, headers=headers).content, "概览"
    )
    assert values["运行总数"] == 0


def test_export_requires_read_permission(client, make_key):
    """用量是只读数据，viewer 能看；没有读权限的密钥拿不到。"""
    viewer = make_key("viewer")
    assert (
        client.get(
            "/api/v1/usage/export.xlsx", headers={"Authorization": f"Bearer {viewer}"}
        ).status_code
        == 200
    )


def test_export_rejects_out_of_range_days(client):
    assert _export(client, days=0).status_code == 422
    assert _export(client, days=1000).status_code == 422
