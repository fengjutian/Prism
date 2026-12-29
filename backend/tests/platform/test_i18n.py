"""服务端 i18n 的测试。

守三件事：

1. **默认行为不变**：开关 `server_i18n_enabled` 默认关，关着时错误响应体**逐字节**不变；
2. **翻译正确**：开关开着时按 `Accept-Language` 翻译，`code` 不随语言变，
   查不到 key 就原样返回中文；
3. **词表不漂移**：`app/i18n/en.json` 的每个 key 都得在后端源码里真的存在
   （AST 扫 AppError 的 message、审计 reason 与兜底文案），防止词表和代码各走各的。
"""

from __future__ import annotations

import ast
import inspect
import json
import os
import re
from pathlib import Path

import pytest

import app.api.deps as deps
from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.i18n import (
    DEFAULT_LOCALE,
    SUPPORTED_LOCALES,
    apply_preference_locale,
    current_locale,
    load_table,
    normalize_locale,
    parse_accept_language,
    translate,
)
from app.core.request_context import locale_var, preference_locale_var
from app.db.session import SessionLocal
from app.models.entities import AuditLog, now_utc
from app.services.audit.chain import compute_entry_hash
from app.services.audit.service import AuditService
from app.services.identity.api_keys import ApiKeyService
from app.services.identity.preferences import PreferenceService

BACKEND_DIR = Path(__file__).resolve().parents[2]
APP_DIR = BACKEND_DIR / "app"
TABLE_PATH = APP_DIR / "i18n" / "en.json"

HAS_CJK = re.compile(r"[\u4e00-\u9fff]")
PLACEHOLDER = re.compile(r"\{([^{}]*)\}")

# 一条会走到鉴权失败分支的文案：静态字面量，前后端都会看到。
AUTH_FAILED_MESSAGE = "API Key 无效或已停用"


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------


@pytest.fixture
def i18n_enabled():
    """打开服务端 i18n 开关（默认是关的）。"""
    original = settings.server_i18n_enabled
    settings.server_i18n_enabled = True
    yield
    settings.server_i18n_enabled = original


@pytest.fixture(autouse=True)
def clean_locale_context():
    """语言 contextvar 会跨用例残留：每个用例前后清干净。"""
    locale_var.set(None)
    preference_locale_var.set(None)
    yield
    locale_var.set(None)
    preference_locale_var.set(None)


# ---------------------------------------------------------------------------
# 语言归一
# ---------------------------------------------------------------------------


def test_normalize_locale_accepts_both_naming_schemes():
    """两套命名并存：前端存 "zh-CN"，后端模板目录用 "zh"，都要认。"""
    assert normalize_locale("zh-CN") == "zh"
    assert normalize_locale("zh_CN") == "zh"
    assert normalize_locale("zh") == "zh"
    assert normalize_locale("en") == "en"
    assert normalize_locale("en-US") == "en"
    assert normalize_locale("EN") == "en"


def test_normalize_locale_rejects_unknown_values():
    assert normalize_locale("fr-FR") is None
    assert normalize_locale("") is None
    assert normalize_locale(None) is None
    assert normalize_locale(123) is None  # type: ignore[arg-type]


def test_parse_accept_language_picks_the_best_supported_tag():
    assert parse_accept_language("en") == "en"
    assert parse_accept_language("zh-CN") == "zh"
    assert parse_accept_language("zh-CN,zh;q=0.9,en;q=0.8") == "zh"
    assert parse_accept_language("en-US,en;q=0.9") == "en"
    # q 值高的优先
    assert parse_accept_language("zh-CN;q=0.2,en;q=0.9") == "en"
    # 全是不支持的语言 → 交给上层回落到默认中文
    assert parse_accept_language("fr-FR,fr;q=0.9") is None
    # q=0 表示「不接受」
    assert parse_accept_language("en;q=0") is None
    assert parse_accept_language(None) is None
    assert parse_accept_language("") is None


def test_supported_locales_and_default():
    assert SUPPORTED_LOCALES == ("zh", "en")
    assert DEFAULT_LOCALE == "zh"


# ---------------------------------------------------------------------------
# 翻译
# ---------------------------------------------------------------------------


def test_translate_returns_the_original_when_the_key_is_missing(i18n_enabled):
    """查不到就原样返回中文——不能抛错、不能返回空串。"""
    unknown = "这是一条词表里没有的文案"
    assert translate(unknown, "en") == unknown
    assert translate(unknown, "en") != ""


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("OAuth state 已过期，请重新登录", "OAuth state expired. Sign in again."),
        ("模型服务返回错误状态 503", "Model service returned error status 503"),
        ("report.pdf 大小不符（期望 120，实际 30）", "Size mismatch for report.pdf (expected 120, got 30)"),
    ],
)
def test_english_service_messages(i18n_enabled, message: str, expected: str):
    assert translate(message, "en") == expected
    assert translate(message, "zh") == message


def test_translate_never_raises_on_junk_input(i18n_enabled):
    for value in (None, "", 0, [], {}):
        assert translate(value, "en") == value  # type: ignore[arg-type]


def test_translate_keeps_chinese_for_the_default_locale(i18n_enabled):
    text = load_table("en").get(AUTH_FAILED_MESSAGE)
    if text is None:
        pytest.skip("词表里没有这条文案")
    assert translate(AUTH_FAILED_MESSAGE, "zh") == AUTH_FAILED_MESSAGE
    assert translate(AUTH_FAILED_MESSAGE, DEFAULT_LOCALE) == AUTH_FAILED_MESSAGE


def test_switch_off_returns_the_original_text():
    """开关关着时翻译是恒等映射。"""
    assert settings.server_i18n_enabled is False
    assert translate(AUTH_FAILED_MESSAGE, "en") == AUTH_FAILED_MESSAGE


def test_translate_uses_the_context_locale_when_none_is_given(i18n_enabled):
    locale_var.set("en")
    if AUTH_FAILED_MESSAGE not in load_table("en"):
        pytest.skip("词表里没有这条文案")
    translated = translate(AUTH_FAILED_MESSAGE)
    assert translated != AUTH_FAILED_MESSAGE
    assert translated == load_table("en")[AUTH_FAILED_MESSAGE]


def test_template_message_is_translated_with_the_values_filled_back(i18n_enabled):
    """f-string 文案：模板匹配 + 占位符回填。"""
    locale_var.set("en")
    template = "API Key 名称 {name} 已存在"
    table = load_table("en")
    if template not in table:
        pytest.skip("词表里没有这条模板")
    runtime = "API Key 名称 my-key 已存在"
    translated = translate(runtime)
    assert translated != runtime
    assert "my-key" in translated  # 占位符的值被填回去了
    assert "已存在" not in translated  # 文案本身换成了英文


def test_unknown_language_falls_back_to_the_original_text(i18n_enabled):
    assert translate(AUTH_FAILED_MESSAGE, "fr") == AUTH_FAILED_MESSAGE


# ---------------------------------------------------------------------------
# 语言优先级：服务端偏好 > Accept-Language > 默认中文
# ---------------------------------------------------------------------------


def test_locale_precedence_preference_beats_header():
    """服务端偏好里的语言优先于 Accept-Language 头。"""
    locale_var.set("zh")
    preference_locale_var.set("en")
    assert current_locale() == "en"


def test_locale_precedence_header_beats_default():
    locale_var.set("en")
    assert current_locale() == "en"


def test_locale_precedence_default_is_chinese():
    assert current_locale() == "zh"


def test_preference_locale_is_read_from_the_server_side_preference():
    """偏好按「人」存：读的是 Preference["language"]。"""
    with SessionLocal() as db:
        record, _raw = ApiKeyService(db).create(name="i18n-pref", role="viewer")
        user_id = record.user_id
        PreferenceService(db).merge(user_id, {"language": "en"})
        db.commit()

        assert apply_preference_locale(db, user_id) == "en"
        assert current_locale() == "en"


# ---------------------------------------------------------------------------
# AppError
# ---------------------------------------------------------------------------


def test_app_error_message_is_translated_but_code_is_untouched(i18n_enabled):
    locale_var.set("en")
    error = AppError(ErrorCode.UNAUTHORIZED, AUTH_FAILED_MESSAGE, status_code=401)
    assert error.code == ErrorCode.UNAUTHORIZED
    assert error.message != AUTH_FAILED_MESSAGE
    assert error.message == load_table("en").get(AUTH_FAILED_MESSAGE, error.message)
    assert error.status_code == 401


def test_app_error_message_stays_chinese_when_the_switch_is_off():
    error = AppError(ErrorCode.UNAUTHORIZED, AUTH_FAILED_MESSAGE, status_code=401)
    assert error.message == AUTH_FAILED_MESSAGE
    assert error.code == ErrorCode.UNAUTHORIZED


def test_app_error_keeps_the_code_across_locales(i18n_enabled):
    """code 是对外契约，不许随语言变。"""
    codes = []
    for locale in ("zh", "en"):
        locale_var.set(locale)
        error = AppError(ErrorCode.NOT_FOUND, AUTH_FAILED_MESSAGE, status_code=404)
        codes.append((error.code, error.status_code))
    assert codes[0] == codes[1] == (ErrorCode.NOT_FOUND, 404)


# ---------------------------------------------------------------------------
# HTTP 层
# ---------------------------------------------------------------------------


def _call_with_bad_key(client, headers=None):
    """用一把不存在的密钥打请求，走到鉴权失败分支（文案是静态中文）。"""
    merged = {"Authorization": "Bearer oak_not_a_real_key"}
    if headers:
        merged.update(headers)
    return client.get("/api/v1/agents", headers=merged)


def test_accept_language_en_returns_an_english_message(client, i18n_enabled):
    if AUTH_FAILED_MESSAGE not in load_table("en"):
        pytest.skip("词表里没有这条文案")
    response = _call_with_bad_key(client, headers={"Accept-Language": "en"})
    assert response.status_code == 401, response.text
    body = response.json()["error"]
    assert body["code"] == "unauthorized"
    assert body["message"] != AUTH_FAILED_MESSAGE
    assert body["message"] == load_table("en")[AUTH_FAILED_MESSAGE]


def test_accept_language_zh_cn_returns_a_chinese_message(client, i18n_enabled):
    response = _call_with_bad_key(client, headers={"Accept-Language": "zh-CN"})
    assert response.status_code == 401, response.text
    assert response.json()["error"]["message"] == AUTH_FAILED_MESSAGE


def test_without_accept_language_the_message_stays_chinese(client, i18n_enabled):
    response = _call_with_bad_key(client)
    assert response.status_code == 401, response.text
    assert response.json()["error"]["message"] == AUTH_FAILED_MESSAGE


def test_template_message_is_translated_over_http(client, i18n_enabled):
    """带变量的文案在 HTTP 层也要翻译（模板匹配 + 占位符回填）。

    故意用一个非法的偏好键名，触发「偏好键名非法：…（只允许…）」这条模板文案。
    """
    response = client.put(
        "/api/v1/preferences",
        json={"preferences": {"非法 键名!": "x"}},
        headers={"Accept-Language": "en"},
    )
    assert response.status_code == 422, response.text
    message = response.json()["error"]["message"]
    assert "偏好键名非法" not in message, message
    assert "非法 键名!" in message  # 用户自己填的值原样保留（那是数据，不是文案）


def test_error_code_is_the_same_for_every_locale(client, i18n_enabled):
    codes = set()
    for accept_language in ("en", "zh-CN", "de"):
        response = _call_with_bad_key(client, headers={"Accept-Language": accept_language})
        codes.add(response.json()["error"]["code"])
    assert codes == {"unauthorized"}


def test_switch_off_keeps_the_response_body_byte_identical(client):
    """开关关着时，错误响应体与从前**逐字节**一致。"""
    response = _call_with_bad_key(client)
    assert response.status_code == 401, response.text
    request_id = response.headers["X-Request-ID"]
    expected = {
        "error": {
            "code": "unauthorized",
            "message": AUTH_FAILED_MESSAGE,
            "request_id": request_id,
        }
    }
    expected_bytes = json.dumps(
        expected, ensure_ascii=False, allow_nan=False, indent=None, separators=(",", ":")
    ).encode("utf-8")
    assert response.content == expected_bytes


def test_locale_does_not_leak_into_the_next_request(client, i18n_enabled):
    """语言 contextvar 必须成对 reset：英文请求不能把下一个请求带成英文。"""
    english = _call_with_bad_key(client, headers={"Accept-Language": "en"})
    chinese = _call_with_bad_key(client)
    assert english.json()["error"]["message"] != AUTH_FAILED_MESSAGE
    assert chinese.json()["error"]["message"] == AUTH_FAILED_MESSAGE


# ---------------------------------------------------------------------------
# 审计 reason
# ---------------------------------------------------------------------------


def test_audit_reason_is_translated(i18n_enabled):
    reason = "密码登录"
    table = load_table("en")
    if reason not in table:
        pytest.skip("词表里没有这条审计文案")
    locale_var.set("en")
    with SessionLocal() as db:
        entry = AuditService(db).record(action="test", actor="tester", resource="test:1", reason=reason)
        db.commit()
        assert entry.reason == table[reason]


def test_audit_reason_stays_chinese_when_the_switch_is_off():
    with SessionLocal() as db:
        entry = AuditService(db).record(action="test", actor="tester", resource="test:2", reason="密码登录")
        db.commit()
        assert entry.reason == "密码登录"


def test_audit_hash_depends_on_the_reason_language(i18n_enabled):
    """reason 进了哈希链 → 同一条记录、不同语言的 reason，哈希不同（预期行为）。

    这里固定 id / seq / 时间戳，只让 reason 不同，才能说明差异**确实**来自文案。
    """
    reason = "密码登录"
    table = load_table("en")
    if reason not in table:
        pytest.skip("词表里没有这条审计文案")

    # 时间戳**必须固定**：created_at 也参与哈希，而 `now_utc()` 在 Windows 上
    # 只有 ~15.6ms 的刻度——两次调用一旦跨过刻度线，「同内容哈希相等」这条
    # 断言就会假失败（机器一忙就必现）。这里取一次就固定住。
    fixed_at = now_utc()

    def _hash(value: str) -> str:
        entry = AuditLog(
            id="fixed-id",
            tenant_id="default",
            seq=1,
            prev_hash=None,
            actor="tester",
            action="test",
            resource="test:3",
            decision="allow",
            reason=value,
            detail=None,
            created_at=fixed_at,
        )
        return compute_entry_hash(None, entry)

    assert _hash(reason) != _hash(table[reason])
    assert _hash(reason) == _hash(reason)


# ---------------------------------------------------------------------------
# 词表完整性（防词表漂移）
# ---------------------------------------------------------------------------


def _docstring_nodes(tree: ast.AST) -> set[int]:
    """所有 docstring 所在的节点 id——文档不是文案，不该进词表。"""
    out: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            body = getattr(node, "body", None)
            if (
                body
                and isinstance(body[0], ast.Expr)
                and isinstance(body[0].value, ast.Constant)
                and isinstance(body[0].value.value, str)
            ):
                out.add(id(body[0].value))
    return out


def _template_of(node: ast.JoinedStr) -> str:
    """把 f-string 节点还原成模板文本（常量原样，表达式写成 {expr!r} / {expr:spec}）。"""
    parts: list[str] = []
    for value in node.values:
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            parts.append(value.value)
        elif isinstance(value, ast.FormattedValue):
            expr = ast.unparse(value.value)
            if value.conversion and value.conversion != -1:
                expr += "!" + chr(value.conversion)
            if value.format_spec is not None:
                expr += ":" + ast.unparse(value.format_spec)
            parts.append("{" + expr + "}")
    return "".join(parts)


def _literal(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _scan_backend_copy(root: Path = BACKEND_DIR.parent) -> set[str]:
    """扫出后端（与本仓独立包）里所有「面向用户的文案」：AppError message、兜底文案、审计 reason。"""
    found: set[str] = set()
    # 渠道网关已迁到 packages/gateway/src；比较历史基线时兼容迁移前的位置。
    gateway_roots = tuple(
        candidate
        for candidate in (root / "gateway" / "src", root / "packages" / "gateway" / "src")
        if candidate.is_dir()
    )
    gateway_files = [path for gateway_root in gateway_roots for path in gateway_root.rglob("*.py")]
    # prism-tools 是引擎包：它的报错文案会经宿主透传给前端，所以同样要扫，
    # 否则「实现搬进 prism、词表还在后端」会让词表出现孤儿 key。
    # 但不像 gateway 那样把「所有中文常量」都算进来——prism 里绝大多数中文是
    # 工具描述（给模型看的），不属于文案表要管的面向用户文案。
    prism_roots = tuple(
        candidate for candidate in (root / "packages" / "prism-tools" / "src",) if candidate.is_dir()
    )
    prism_files = [path for prism_root in prism_roots for path in prism_root.rglob("*.py")]
    for path in [*(root / "backend" / "app").rglob("*.py"), *gateway_files, *prism_files]:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        docs = _docstring_nodes(tree)
        in_gateway = any(gateway_root in path.parents for gateway_root in gateway_roots)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                if isinstance(func, ast.Name):
                    name = func.id
                elif isinstance(func, ast.Attribute):
                    name = func.attr
                else:
                    name = ""
                if name in {"AppError", "provider_error"}:
                    message = None
                    for keyword in node.keywords:
                        if keyword.arg == ("message" if name == "AppError" else "fallback"):
                            message = keyword.value
                    if message is None and len(node.args) >= 2:
                        message = node.args[1]
                    if isinstance(message, ast.JoinedStr):
                        found.add(_template_of(message))
                    else:
                        value = _literal(message)
                        if value and HAS_CJK.search(value):
                            found.add(value)
                elif name == "error_response":
                    if len(node.args) >= 3:
                        value = _literal(node.args[2])
                        if value and HAS_CJK.search(value):
                            found.add(value)
                elif name == "record":
                    for keyword in node.keywords:
                        if keyword.arg == "reason":
                            if isinstance(keyword.value, ast.JoinedStr):
                                found.add(_template_of(keyword.value))
                            else:
                                value = _literal(keyword.value)
                                if value and HAS_CJK.search(value):
                                    found.add(value)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                if id(node) in docs:
                    continue
                if path.name in {"error_handlers.py", "middleware.py"} and HAS_CJK.search(node.value):
                    found.add(node.value)
                # 独立包里的中文常量基本都是抛给宿主的文案（验签失败、解密失败…）。
                if in_gateway and HAS_CJK.search(node.value):
                    found.add(node.value)
            elif isinstance(node, ast.JoinedStr) and in_gateway:
                template = _template_of(node)
                if HAS_CJK.search(template):
                    found.add(template)
    return found


def test_table_keys_all_exist_in_the_backend_source():
    """词表里的每个 key 都得在后端源码里真的存在——防词表漂移。"""
    table = json.loads(TABLE_PATH.read_text(encoding="utf-8"))
    assert table, "词表是空的"
    source_copy = _scan_backend_copy()
    missing = sorted(key for key in table if key not in source_copy)
    assert missing == [], f"词表里有后端已经不存在的文案：{missing[:5]}"


def test_table_covers_the_majority_of_the_backend_copy():
    """An unrelated translation fix must not mask a new missing key."""
    table = json.loads(TABLE_PATH.read_text(encoding="utf-8"))
    missing = _scan_backend_copy() - table.keys()
    if base := os.environ.get("I18N_BASE_DIR"):
        root = Path(base)
        previous = json.loads((root / "backend/app/i18n/en.json").read_text(encoding="utf-8"))
        added = missing - (_scan_backend_copy(root) - previous.keys())
        assert not added, f"Missing English translations: {sorted(added)}"
    else:
        assert len(missing) <= 685, f"Missing English translations: {len(missing)}"


def test_table_values_are_english_and_not_empty():
    table = json.loads(TABLE_PATH.read_text(encoding="utf-8"))
    for key, value in table.items():
        assert isinstance(key, str) and key
        assert isinstance(value, str) and value.strip()
        assert not HAS_CJK.search(value), f"译文里还有中文：{key!r} → {value!r}"


def test_table_keeps_placeholders():
    """模板的占位符必须原样保留，否则回填会出错。"""
    table = json.loads(TABLE_PATH.read_text(encoding="utf-8"))
    for key, value in table.items():
        if "{" not in key:
            continue
        names = {body.split("!", 1)[0].split(":", 1)[0].strip() for body in PLACEHOLDER.findall(key)}
        translated = {body.split("!", 1)[0].split(":", 1)[0].strip() for body in PLACEHOLDER.findall(value)}
        assert names == translated, f"占位符对不上：{key!r} → {value!r}"


# ---------------------------------------------------------------------------
# 服务端偏好的端到端优先级（需要鉴权依赖接线）
# ---------------------------------------------------------------------------


def _preference_wiring_present() -> bool:
    """服务端偏好接线是否已落到鉴权依赖里。

    接线要在解析出「人」之后调 `apply_preference_locale(db, principal.user_id)`
    （见 docs/features/operations/server-i18n.md 的「接线说明」）。没接之前，端到端的
    「偏好 > 头」优先级还建立不起来，用例先跳过并说明。
    """
    return "apply_preference_locale" in inspect.getsource(deps)


@pytest.mark.skipif(
    not _preference_wiring_present(),
    reason="服务端偏好还没接到 api/deps.py（见 docs/features/operations/server-i18n.md 的接线说明）",
)
def test_server_preference_wins_over_accept_language(client, i18n_enabled):
    """服务端偏好里的语言优先于 Accept-Language 头。

    故意用一个非法的偏好键名，触发一条**模板**中文文案（偏好键名非法：…）。
    """
    with SessionLocal() as db:
        record, raw = ApiKeyService(db).create(name="i18n-e2e", role="viewer")
        user_id = record.user_id
        PreferenceService(db).merge(user_id, {"language": "en"})
        db.commit()

    client.headers["Authorization"] = f"Bearer {raw}"
    payload = {"preferences": {"非法 键名!": "x"}}

    # 偏好是英文、头是中文 → 偏好赢
    response = client.put("/api/v1/preferences", json=payload, headers={"Accept-Language": "zh-CN"})
    assert response.status_code == 422, response.text
    message = response.json()["error"]["message"]
    assert "偏好键名非法" not in message, "服务端偏好没能盖过 Accept-Language"
    assert "非法 键名!" in message  # 用户自己填的值原样保留（那是数据，不是文案）

    # 同一个请求，把偏好换成中文 → 回到中文
    with SessionLocal() as db:
        PreferenceService(db).merge(user_id, {"language": "zh"})
        db.commit()
    response = client.put("/api/v1/preferences", json=payload, headers={"Accept-Language": "en"})
    assert response.status_code == 422, response.text
    assert "偏好键名非法" in response.json()["error"]["message"]
