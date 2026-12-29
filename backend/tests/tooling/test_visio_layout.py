from types import SimpleNamespace

from app.services.tooling.office.pro import native_visio


def test_approval_return_has_its_own_row_below_the_merge():
    flow = {
        "nodes": [
            {"id": "start", "lane": 1, "kind": "start"},
            {"id": "submit", "lane": 1},
            {"id": "approve", "lane": 2},
            {"id": "correct", "lane": 1},
            {"id": "duration", "lane": 2},
            {"id": "manager", "lane": 3},
            {"id": "record", "lane": 4},
        ],
        "edges": [
            {"from": "start", "to": "submit"},
            {"from": "submit", "to": "approve"},
            {"from": "approve", "to": "correct"},
            {"from": "correct", "to": "approve"},
            {"from": "approve", "to": "duration"},
            {"from": "duration", "to": "manager"},
            {"from": "duration", "to": "record"},
            {"from": "manager", "to": "correct"},
            {"from": "manager", "to": "record"},
        ],
    }
    rows = native_visio._flow_rows(flow)
    assert rows["start"] < rows["submit"] == rows["approve"]
    assert rows["approve"] < rows["duration"] == rows["manager"]
    assert rows["manager"] < rows["record"] < rows["correct"]


def test_positions_measure_header_and_preserve_manual_coordinates():
    cells = {"PinX": 2, "PinY": 5, "Height": 8, "LocPinY": 4}
    lane = SimpleNamespace(
        CellsU=lambda name: SimpleNamespace(ResultIU=cells[name]),
        Shapes=[
            SimpleNamespace(CellsU=lambda _: SimpleNamespace(ResultIU=8)),
            SimpleNamespace(CellsU=lambda _: SimpleNamespace(ResultIU=0.8)),
        ],
    )
    nodes = [{"id": "auto", "lane": 1}, {"id": "manual", "lane": 1, "x": 4, "y": 1}]
    positions = native_visio._node_positions({"nodes": nodes}, [lane])
    assert positions["auto"][0] == 2
    assert positions["auto"][1] + 0.3 < 9 - 0.8
    assert positions["manual"] == (4, 1)
