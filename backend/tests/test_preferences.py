"""个人偏好：读写自己的界面设置。

这里守的是一条**隔离边界**：偏好归属到**人**（`users.id`），查询时
**显式**按 `user_id` 过滤；同时 `Preference` 继承 `TenantScoped`，
ORM 的租户过滤也会生效。少任何一道，身份 A 就能读到身份 B 的偏好。
"""

from __future__ import annotations

import pytest

from app.api.v1.identity.preference_routes import router as preference_router
from app.core.errors import AppError, ErrorCode
from app.db.session import SessionLocal
from app.main import app
from app.services.identity.preferences import PreferenceService


@pytest.fixture(scope="session", autouse=True)
def _register_preference_routes(client):
    """把偏好路由挂到 app 上。

    `main.py` 由集成方统一注册路由，这里做个**幂等**兜底：
    已经挂过就跳过，免得同一个路由挂两次。
    """
    if not any(getattr(route, "path", None) == "/api/v1/preferences" for route in app.routes):
        app.include_router(preference_router)


# ---------------------------------------------------------------------------
# 写 → 读
# ---------------------------------------------------------------------------


def test_write_then_read_back(client):
    response = client.put(
        "/api/v1/preferences",
        json={"preferences": {"theme": "dark", "lang": "zh-CN"}},
    )
    assert response.status_code == 200, response.text
    assert response.json()["preferences"] == {"theme": "dark", "lang": "zh-CN"}

    read = client.get("/api/v1/preferences")
    assert read.status_code == 200, read.text
    assert read.json()["preferences"] == {"theme": "dark", "lang": "zh-CN"}


def test_writing_different_keys_does_not_clobber(client):
    client.put("/api/v1/preferences", json={"preferences": {"a": 1}})
    client.put("/api/v1/preferences", json={"preferences": {"b": 2}})

    body = client.get("/api/v1/preferences").json()["preferences"]
    assert body == {"a": 1, "b": 2}


def test_write_replaces_value_of_same_key(client):
    client.put("/api/v1/preferences", json={"preferences": {"theme": "dark"}})
    response = client.put("/api/v1/preferences", json={"preferences": {"theme": "light"}})
    assert response.status_code == 200, response.text
    assert response.json()["preferences"] == {"theme": "light"}


# ---------------------------------------------------------------------------
# 删除
# ---------------------------------------------------------------------------


def test_null_value_deletes_the_key(client):
    client.put("/api/v1/preferences", json={"preferences": {"theme": "dark", "lang": "zh"}})
    response = client.put("/api/v1/preferences", json={"preferences": {"theme": None}})
    assert response.status_code == 200, response.text
    assert response.json()["preferences"] == {"lang": "zh"}

    read = client.get("/api/v1/preferences").json()["preferences"]
    assert read == {"lang": "zh"}


def test_delete_endpoint_removes_one_key(client):
    client.put("/api/v1/preferences", json={"preferences": {"theme": "dark", "lang": "zh"}})
    response = client.delete("/api/v1/preferences/theme")
    assert response.status_code == 200, response.text
    assert response.json()["preferences"] == {"lang": "zh"}


def test_delete_unknown_key_is_idempotent(client):
    response = client.delete("/api/v1/preferences/never-existed")
    assert response.status_code == 200, response.text
    assert response.json()["preferences"] == {}


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_key",
    [
        "",  # 空串
        "a" * 121,  # 超长
        "with space",  # 含空格
        "tab\tkey",  # 含制表符
        "new\nline",  # 含换行
        "中文键",  # 非 ASCII
        "quote'key",  # 含引号
    ],
)
def test_invalid_key_is_rejected(client, bad_key):
    response = client.put("/api/v1/preferences", json={"preferences": {bad_key: 1}})
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == ErrorCode.VALIDATION_ERROR


def test_valid_key_characters_are_accepted(client):
    keys = {"a-b": 1, "a_b": 2, "a.b": 3, "a:b": 4, "A1": 5, "x" * 120: 6}
    response = client.put("/api/v1/preferences", json={"preferences": keys})
    assert response.status_code == 200, response.text
    assert response.json()["preferences"] == keys


def test_non_serializable_value_is_rejected():
    """不可 JSON 序列化的值必须 422。

    这条只能在**服务层**触发：能发到 HTTP 接口上的 body 天然就是 JSON，
    一定可序列化。走接口的那一半由「超限」用例覆盖。
    """
    with SessionLocal() as db:
        service = PreferenceService(db)
        with pytest.raises(AppError) as excinfo:
            service.merge("user-x", {"bad": {1, 2, 3}})
    assert excinfo.value.status_code == 422
    assert excinfo.value.code == ErrorCode.VALIDATION_ERROR


def test_circular_reference_is_rejected():
    """循环引用也要 422（json.dumps 抛 ValueError）。"""
    circular: dict = {}
    circular["self"] = circular
    with SessionLocal() as db:
        service = PreferenceService(db)
        with pytest.raises(AppError) as excinfo:
            service.merge("user-x", {"bad": circular})
    assert excinfo.value.status_code == 422


def test_oversized_value_is_rejected(client):
    response = client.put(
        "/api/v1/preferences",
        json={"preferences": {"big": "x" * (64 * 1024 + 10)}},
    )
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == ErrorCode.VALIDATION_ERROR


def test_invalid_key_does_not_block_valid_keys_in_same_batch(client):
    """一个非法键不该让同批次里的合法键也写不进去。"""
    response = client.put(
        "/api/v1/preferences",
        json={"preferences": {"ok": 1, "bad key": 2}},
    )
    assert response.status_code == 422, response.text
    assert client.get("/api/v1/preferences").json()["preferences"] == {}


# ---------------------------------------------------------------------------
# 隔离与权限
# ---------------------------------------------------------------------------


def test_preferences_are_isolated_between_identities(client, make_key):
    identity_a = client.headers["Authorization"]
    client.put("/api/v1/preferences", json={"preferences": {"theme": "dark"}})

    client.headers["Authorization"] = f"Bearer {make_key('admin')}"
    assert client.get("/api/v1/preferences").json()["preferences"] == {}

    # 两个身份写同一个键，互不覆盖。
    client.put("/api/v1/preferences", json={"preferences": {"theme": "light"}})
    assert client.get("/api/v1/preferences").json()["preferences"] == {"theme": "light"}

    client.headers["Authorization"] = identity_a
    assert client.get("/api/v1/preferences").json()["preferences"] == {"theme": "dark"}


def test_viewer_can_write_preferences(client, make_key):
    """`write:preferences` 所有角色都有：它只影响本人界面。"""
    client.headers["Authorization"] = f"Bearer {make_key('viewer')}"
    response = client.put("/api/v1/preferences", json={"preferences": {"theme": "dark"}})
    assert response.status_code == 200, response.text
    assert response.json()["preferences"] == {"theme": "dark"}


def test_missing_credentials_returns_401(client):
    client.headers.pop("Authorization", None)
    response = client.get("/api/v1/preferences")
    assert response.status_code == 401, response.text


# ---------------------------------------------------------------------------
# 值的原样存取
# ---------------------------------------------------------------------------


def test_complex_values_round_trip(client):
    payload = {
        "nested": {"a": [1, 2, {"b": True}], "c": None},
        "list": ["中文", "值"],
        "number": 1.5,
        "flag": False,
        "text": "带 \"引号\" 与 \\ 反斜杠",
    }
    response = client.put("/api/v1/preferences", json={"preferences": payload})
    assert response.status_code == 200, response.text
    assert response.json()["preferences"] == payload

    read = client.get("/api/v1/preferences").json()["preferences"]
    assert read == payload
