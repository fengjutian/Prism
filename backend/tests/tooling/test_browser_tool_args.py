"""browser 工具的参数校验与参数翻译。

`_action_kwargs` 是模型给的参数与上游 Session 方法之间的唯一闸门：模型给的
参数先在这里校验、翻译，再交给浏览器会话。这层是**纯函数**——不连 CDP 也能
测到，所以这里逐个工具把分支走一遍。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core.errors import AppError
from app.services.browser import diagnostics, page_audit
from app.services.browser import tools as browser_tools


def _kwargs(tool_name: str, **arguments) -> dict:
    return browser_tools._action_kwargs(tool_name, arguments)


# ---------------------------------------------------------------------------
# 按工具分派
# ---------------------------------------------------------------------------


def test_page_audit_tools_take_no_arguments():
    name = next(iter(page_audit.BROWSER))
    assert _kwargs(name) == {}


def test_diagnostics_tools_use_diagnostics_options():
    assert _kwargs(diagnostics.CONSOLE, limit=10, seconds=30) == {"limit": 10, "seconds": 30}
    with pytest.raises(AppError):
        _kwargs(diagnostics.CONSOLE, limit=0)


def test_wait_for_stable_checks_timeout_range():
    assert _kwargs("browser.wait_for_stable", selector="#a", timeout_ms=1000) == {
        "selector": "#a",
        "timeout_ms": 1000,
    }
    with pytest.raises(AppError):
        _kwargs("browser.wait_for_stable", selector="#a", timeout_ms=10)
    with pytest.raises(AppError):
        _kwargs("browser.wait_for_stable", selector="#a", timeout_ms="1000")


@pytest.mark.parametrize(
    "name",
    ["browser.capture_state", "browser.network_summary", "browser.screenshot", "browser.go_back"],
)
def test_tools_without_arguments(name):
    assert _kwargs(name) == {}


@pytest.mark.parametrize("name", ["browser.capture_layout", "browser.explain_click", "browser.inspect_assets"])
def test_ref_only_tools(name):
    assert _kwargs(name, ref="r1") == {"ref": "r1"}
    with pytest.raises(AppError):
        _kwargs(name, ref="")


def test_set_viewport_checks_size_range():
    assert _kwargs("browser.set_viewport", width=1280, height=720) == {
        "width": 1280,
        "height": 720,
    }
    with pytest.raises(AppError):
        _kwargs("browser.set_viewport", width=100, height=720)
    with pytest.raises(AppError):
        _kwargs("browser.set_viewport", width="1280", height=720)


def test_navigate_passes_checked_url():
    assert _kwargs("browser.navigate", url="https://example.com/x") == {"url": "https://example.com/x"}


def test_dom_tree_passes_checked_level():
    assert _kwargs("browser.dom_tree", level="minimal") == {"level": "minimal"}


def test_eval_js_passes_checked_expression():
    assert _kwargs("browser.eval_js", expression="1+1") == {"expression": "1+1"}


def test_click_and_hover_take_ref():
    assert _kwargs("browser.click", ref="r1") == {"ref": "r1"}
    assert _kwargs("browser.hover", ref="r1") == {"ref": "r1"}


@pytest.mark.parametrize("name", ["browser.fill", "browser.type"])
def test_fill_and_type_take_ref_and_text(name):
    assert _kwargs(name, ref="r1", text="hello") == {"ref": "r1", "text": "hello"}
    with pytest.raises(AppError):
        _kwargs(name, ref="r1", text="")


def test_press_takes_key():
    assert _kwargs("browser.press", key="Enter") == {"key": "Enter"}


def test_select_takes_ref_and_value():
    assert _kwargs("browser.select", ref="r1", value="v") == {"ref": "r1", "value": "v"}


def test_scroll_builds_direction_and_amount():
    assert _kwargs("browser.scroll", direction="up", amount=200) == {
        "direction": "up",
        "amount": 200,
    }
    assert _kwargs("browser.scroll", direction="down", amount=200, ref="r1") == {
        "direction": "down",
        "amount": 200,
        "ref": "r1",
    }


def test_wait_defaults_to_the_criteria_mix():
    assert _kwargs("browser.wait", text="登录", timeout_ms=2000) == {
        "url_contains": None,
        "text": "登录",
        "selector": None,
        "timeout_ms": 2000,
    }


# ---------------------------------------------------------------------------
# 单项校验
# ---------------------------------------------------------------------------


def test_required_str_rejects_blank():
    with pytest.raises(AppError):
        browser_tools._required_str({"ref": "  "}, "ref")


def test_optional_str_turns_blank_into_none():
    assert browser_tools._optional_str({}, "ref") is None
    assert browser_tools._optional_str({"ref": "  "}, "ref") is None
    assert browser_tools._optional_str({"ref": " r1 "}, "ref") == "r1"


def test_checked_url_requires_hostname():
    with pytest.raises(AppError):
        browser_tools._checked_url({"url": "http://"})


def test_checked_level_rejects_unknown_level():
    with pytest.raises(AppError):
        browser_tools._checked_level({"level": "everything"})


def test_checked_expression_rejects_empty_and_too_long():
    with pytest.raises(AppError):
        browser_tools._checked_expression({"expression": "   "})
    with pytest.raises(AppError):
        browser_tools._checked_expression({"expression": "x" * 4001})


def test_checked_direction_rejects_unknown_direction():
    with pytest.raises(AppError):
        browser_tools._checked_direction({"direction": "sideways"})


def test_checked_amount_rejects_non_integer_and_out_of_range():
    with pytest.raises(AppError):
        browser_tools._checked_amount({"amount": "abc"})
    with pytest.raises(AppError):
        browser_tools._checked_amount({"amount": 0})
    with pytest.raises(AppError):
        browser_tools._checked_amount({"amount": 5001})


def test_checked_timeout_requires_criteria_and_valid_range():
    with pytest.raises(AppError):
        browser_tools._checked_timeout_ms({})
    with pytest.raises(AppError):
        browser_tools._checked_timeout_ms({"text": "x", "timeout_ms": "abc"})
    with pytest.raises(AppError):
        browser_tools._checked_timeout_ms({"text": "x", "timeout_ms": 10})
    with pytest.raises(AppError):
        browser_tools._checked_timeout_ms({"text": "x", "timeout_ms": 60001})


# ---------------------------------------------------------------------------
# 标签页解析、跳转复查与结果拍平
# ---------------------------------------------------------------------------


def test_tabs_of_reads_urls_and_active_tab():
    result = SimpleNamespace(
        metadata={
            "tabs": [
                {"url": "https://a.example/", "active": True},
                {"url": "https://b.example/"},
                {"url": ""},
                "不是字典",
            ]
        }
    )
    urls, active = browser_tools._tabs_of(result)
    assert urls == ["https://a.example/", "https://b.example/"]
    assert active == "https://a.example/"


def test_tabs_of_without_metadata_returns_nothing():
    assert browser_tools._tabs_of(SimpleNamespace(metadata=None)) == ([], None)
    assert browser_tools._tabs_of(SimpleNamespace(metadata={"tabs": "不是列表"})) == ([], None)


def test_tabs_of_falls_back_to_first_url():
    result = SimpleNamespace(metadata={"tabs": [{"url": "https://a.example/"}]})
    _urls, active = browser_tools._tabs_of(result)
    assert active == "https://a.example/"


def test_tab_url_allowed_rules():
    hosts = ("allowed.example",)
    assert browser_tools._tab_url_allowed("https://allowed.example/x", hosts) is True
    assert browser_tools._tab_url_allowed("https://sub.allowed.example/x", hosts) is True
    assert browser_tools._tab_url_allowed("https://evil.example/x", hosts) is False
    # 浏览器内部页不算「跳到别的站点」。
    assert browser_tools._tab_url_allowed("about:blank", hosts) is True
    assert browser_tools._tab_url_allowed("chrome://newtab", hosts) is True
    assert browser_tools._tab_url_allowed("file:///etc/passwd", hosts) is False
    # 反斜杠绕过白名单的老套路：不能按 urlsplit 的结果相信主机名。
    assert browser_tools._tab_url_allowed("https://evil\\@allowed.example/", hosts) is False


def test_payload_flattens_result():
    result = SimpleNamespace(
        content=Path("/tmp/shot.png"),
        success=True,
        error=None,
        metadata={"a": 1},
        metrics=None,
    )
    payload = browser_tools._payload(result)
    assert payload["success"] is True
    assert payload["content"] == str(Path("/tmp/shot.png"))  # Path 要拍平成字符串
    assert payload["metadata"] == {"a": 1}


def test_persist_screenshot_without_runtime_context(tmp_path):
    shot = tmp_path / "shot.png"
    shot.write_bytes(b"png")

    async def scenario():
        return await browser_tools._persist_screenshot(
            SimpleNamespace(content=str(shot)),
            artifact_store=None,
            invocation_id=None,
            run_id=None,
        )

    assert asyncio.run(scenario()) == [{"path": "shot.png", "size": 3, "artifact_id": None}]


def test_persist_screenshot_ignores_missing_file(tmp_path):
    async def scenario():
        return await browser_tools._persist_screenshot(
            SimpleNamespace(content=str(tmp_path / "nope.png")),
            artifact_store=None,
            invocation_id=None,
            run_id=None,
        )

    assert asyncio.run(scenario()) == []
