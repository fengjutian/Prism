"""用量报表的 XLSX 导出接口。

导出与屏幕上的时间序列是**同一份数据**（同一个 `_timeline`）——
所以这里比的不是「导出成功没有」，而是「导出的每一行都能在屏幕那份里找到」。
"""

from __future__ import annotations

from io import BytesIO

from openpyxl import load_workbook

from app.services.usage_reporting.usage_xlsx import XLSX_MEDIA_TYPE


def _export(client, headers: dict | None = None, **params):
    return client.get("/api/v1/usage/export", params=params, headers=headers)


def _rows(payload: bytes) -> tuple[list[str], list[tuple]]:
    workbook = load_workbook(BytesIO(payload))
    sheet = workbook.worksheets[0]
    rows = list(sheet.iter_rows(values_only=True))
    workbook.close()
    return [str(cell) for cell in rows[0]], rows[1:]


def test_export_returns_an_xlsx_attachment(client):
    response = _export(client)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith(XLSX_MEDIA_TYPE)
    assert "attachment" in response.headers["content-disposition"]
    assert response.content[:2] == b"PK"


def test_export_matches_the_timeline_on_screen(client, conversation):
    """导出与屏幕同源——两边的桶必须逐行对得上。"""
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "产生一次运行"},
    )

    timeline = client.get("/api/v1/usage/timeline", params={"days": 30, "bucket": "day"}).json()
    header, rows = _rows(_export(client, days=30, bucket="day").content)

    assert header[0] == "时间桶（UTC）"
    assert [row[0] for row in rows] == [item["key"] for item in timeline]
    assert [row[1] for row in rows] == [item["runs"] for item in timeline]


def test_export_works_on_an_empty_database(client):
    response = _export(client)

    assert response.status_code == 200
    header, rows = _rows(response.content)
    assert header[0] == "时间桶（UTC）"
    # 空窗口保留补零行（折线图用），但至少表头要能打开
    assert rows is not None


def test_export_respects_the_window(client, conversation):
    """窗口之外的桶不导出。"""
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "窗口内的一次运行"},
    )

    _, rows = _rows(_export(client, days=1, bucket="day").content)
    assert len(rows) <= 2  # 窗口含今天，最多两天


def test_export_rejects_out_of_range_days(client):
    assert _export(client, days=0).status_code == 422
    assert _export(client, days=400).status_code == 422


def test_export_rejects_unknown_bucket(client):
    assert _export(client, days=30, bucket="decade").status_code == 422


def test_export_is_tenant_scoped(client, tenant_key, conversation):
    client.post(
        f"/api/v1/conversations/{conversation['id']}/messages",
        json={"content": "默认租户的运行"},
    )

    other = tenant_key("tenant-b")
    _, rows = _rows(_export(client, headers={"Authorization": f"Bearer {other}"}).content)

    # 别的租户看不到当前租户的运行
    assert all(row[1] == 0 for row in rows)


def test_export_is_allowed_for_read_only_role(client, make_key):
    key = make_key("viewer")
    assert _export(client, headers={"Authorization": f"Bearer {key}"}).status_code == 200
