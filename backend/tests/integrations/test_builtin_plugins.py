"""内置插件的供给本身要有一道回归检查。

这些插件是**随代码发布的内容**：清单写错、入口文件丢了、技能头不合法，
都不会让单元测试变红——直到有人装上去才发现。所以这里逐个校验，
并顺带守住「三种 kind 都至少有一个示例」这件事。
"""

from __future__ import annotations

import json
import os
import sys

import pytest

from app.services.integrations import plugin_market, plugins
from app.services.skills_catalog.skill_import import parse_skill_markdown

# 市场目录随代码发布；至少要这么多条目，少了说明有人把供给删了。
MIN_BUILTIN_PLUGINS = 22


@pytest.fixture(scope="module")
def entries():
    return plugin_market.discover_market()


def test_market_ships_enough_plugins(entries):
    assert len(entries) >= MIN_BUILTIN_PLUGINS, [entry.id for entry in entries]


def test_every_kind_is_represented(entries):
    kinds = {entry.kind for entry in entries}
    assert kinds == {"tool", "skill", "hook"}, kinds


def test_every_entry_matches_its_directory(entries):
    for entry in entries:
        assert entry.directory.name == entry.name, entry.id
        assert entry.version.count(".") == 2, entry.id


def test_every_tool_plugin_is_runnable(entries):
    for entry in entries:
        if entry.kind != "tool":
            continue
        spec = plugins.load_plugin_spec(entry.directory)
        assert spec is not None, entry.id
        assert spec.command, f"{entry.id} 没有 command"
        # command 指向的脚本必须真在：argv[0] 可能是解释器，最后一个参数是脚本
        script = spec.command[-1]
        assert (entry.directory / script).is_file(), f"{entry.id} 缺少 {script}"


def test_every_ui_entry_exists(entries):
    for entry in entries:
        if not entry.ui_entry:
            continue
        assert (entry.directory / entry.ui_entry).is_file(), entry.id
        # 只出 ui/ 子树（见 api/v1/tools/plugin_ui.py）
        assert entry.ui_entry.startswith("ui/")


def test_every_hook_declares_events_and_entry(entries):
    for entry in entries:
        if entry.kind != "hook":
            continue
        spec = plugins.load_plugin_spec(entry.directory)
        assert spec is not None, entry.id
        assert spec.entry and (entry.directory / spec.entry).is_file(), entry.id
        assert spec.hook_events, entry.id
        assert set(spec.hook_events) <= set(plugins.HOOK_EVENTS), entry.id


def test_every_skill_file_parses(entries):
    for entry in entries:
        if entry.kind != "skill":
            continue
        spec = plugins.load_plugin_spec(entry.directory)
        assert spec is not None, entry.id
        assert spec.skill_names, entry.id
        for name in spec.skill_names:
            text = (entry.directory / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
            parsed = parse_skill_markdown(text)
            assert parsed.name == name, f"{entry.id}: 文件名 {name} 与技能名 {parsed.name} 不一致"


def test_ui_plugin_entry_is_single_file_esm(entries):
    """自带前端必须是自包含 ESM：相对 import 在 blob 里没有基址，会直接失败。"""
    for entry in entries:
        if not entry.ui_entry:
            continue
        source = (entry.directory / entry.ui_entry).read_text(encoding="utf-8")
        assert "export default" in source, entry.id
        for line in source.splitlines():
            stripped = line.strip()
            assert not stripped.startswith("import "), f"{entry.id} 有相对 import：{stripped}"
            assert ' from "./' not in stripped and " from './" not in stripped, entry.id


def test_tool_plugin_scripts_start_listen_on_stdin(entries):
    """插件脚本必须从 stdin 读请求——否则调用会直接超时。"""
    for entry in entries:
        if entry.kind != "tool":
            continue
        spec = plugins.load_plugin_spec(entry.directory)
        assert spec is not None, entry.id
        source = (entry.directory / spec.command[-1]).read_text(encoding="utf-8")
        assert "sys.stdin.readline" in source, entry.id
        assert sys.version_info >= (3, 12)


# 每个工具插件的最小可用参数：不是覆盖率测试，是「装上去点一下不会炸」。
# http_request 用 dry_run：冒烟测试必须离线、确定性，不能拿测试机的外网赌。
SMOKE_ARGS = {
    "json_query": {"json": '{"a": {"b": [10, 20]}}', "path": "a.b.1"},
    "regex_extract": {"text": "订单 A1 与 B2", "pattern": r"[A-Z]\d"},
    "base64_codec": {"text": "你好", "mode": "encode"},
    "hash_text": {"text": "你好", "algorithm": "sha256"},
    "uuid_gen": {"count": 2},
    "time_convert": {"value": "1700000000"},
    "csv_to_json": {"csv": "name,value\na,1\nb,2\n"},
    "weather_card": {"city": "北京"},
    "http_request": {"method": "GET", "url": "https://example.com/api/items", "dry_run": True},
    "chart_card": {
        "kind": "bar",
        "labels": ["自然搜索", "投放"],
        "series": [{"name": "转化率", "values": [12.3, 8.8]}],
    },
    "csv_sql": {
        "csv": "city,sales\n北京,12\n上海,30\n",
        "query": "SELECT city, sales FROM data ORDER BY sales DESC",
    },
    "text_diff": {"before": "a\nb\n", "after": "a\nc\n"},
    "cron_describe": {"expression": "0 9 * * 1-5", "count": 2},
    "webhook_send": {"text": "巡检完成", "dry_run": True},
    "ip_calc": {"cidr": "10.0.0.0/24", "address": "10.0.0.7"},
    "url_toolkit": {"url": "https://example.com/a?b=1&utm_source=x", "strip_tracking": True},
}


def _runnable(entry):
    """把清单里的 `python` 换成当前解释器——测试机的 PATH 不保证有 python。"""
    import dataclasses

    spec = plugins.load_plugin_spec(entry.directory)
    assert spec is not None, entry.id
    argv = [sys.executable, *spec.command[1:]] if spec.command[0] == "python" else spec.command
    return dataclasses.replace(spec, command=argv)


def _run(entry, arguments, config=None):
    import asyncio

    return asyncio.run(
        plugins.run_plugin(_runnable(entry), arguments, config=config, timeout=20)
    )


def test_tool_plugins_run_end_to_end(entries):
    for entry in entries:
        if entry.kind != "tool":
            continue
        assert entry.id in SMOKE_ARGS, f"{entry.id} 没写冒烟参数"
        result = _run(entry, SMOKE_ARGS[entry.id])
        assert isinstance(result, dict) and result, entry.id


def _entry(entries, plugin_id: str):
    for entry in entries:
        if entry.id == plugin_id:
            return entry
    raise AssertionError(f"市场里没有 {plugin_id}")


def test_http_request_dry_run_does_not_touch_network(entries):
    """dry_run 在检查白名单之前就返回——没配 allowed_hosts 也能过，且不发请求。"""
    result = _run(
        _entry(entries, "http_request"),
        {
            "method": "POST",
            "url": "https://example.com/api/items",
            "query": {"page": "1"},
            "json_body": {"name": "张三"},
            "dry_run": True,
        },
    )
    assert result["dry_run"] is True
    assert result["write_method"] is True
    assert result["url"] == "https://example.com/api/items?page=1"
    assert "Content-Type" in result["headers"]


def test_http_request_denies_without_allowlist(entries):
    from app.core.errors import AppError

    with pytest.raises(AppError) as excinfo:
        _run(_entry(entries, "http_request"), {"url": "https://example.com"})
    assert "allowed_hosts" in str(excinfo.value)


def test_http_request_denies_non_http_scheme(entries):
    from app.core.errors import AppError

    with pytest.raises(AppError) as excinfo:
        _run(_entry(entries, "http_request"), {"url": "file:///etc/passwd"})
    assert "http/https" in str(excinfo.value)


def test_http_request_denies_private_network(entries):
    from app.core.errors import AppError

    # 主机在白名单里，但解析到回环地址且没开 allow_private_networks。
    with pytest.raises(AppError) as excinfo:
        _run(
            _entry(entries, "http_request"),
            {"url": "http://127.0.0.1:9/health"},
            config={"allowed_hosts": "127.0.0.1"},
        )
    assert "非公网" in str(excinfo.value)


def test_http_request_write_method_needs_switch(entries):
    from app.core.errors import AppError

    with pytest.raises(AppError) as excinfo:
        _run(
            _entry(entries, "http_request"),
            {"method": "POST", "url": "https://example.com/api", "json_body": {"a": 1}},
            config={"allowed_hosts": "example.com"},
        )
    assert "allow_write_methods" in str(excinfo.value)


def test_chart_card_rejects_mismatched_series(entries):
    from app.core.errors import AppError

    with pytest.raises(AppError) as excinfo:
        _run(
            _entry(entries, "chart_card"),
            {"labels": ["a", "b"], "series": [{"name": "n", "values": [1]}]},
        )
    assert "必须一致" in str(excinfo.value)


def test_chart_card_normalises_payload(entries):
    result = _run(
        _entry(entries, "chart_card"),
        {
            "kind": "line",
            "title": "趋势",
            "labels": ["一月", "二月"],
            "series": [{"name": "订单", "values": [3, 5]}],
        },
    )
    assert result["points"] == 2
    assert result["data"]["kind"] == "line"
    assert result["data"]["series"][0]["values"] == [3, 5]


def _run_hook(entry, payload):
    import subprocess

    script = entry.directory / "hook.py"
    completed = subprocess.run(
        [sys.executable, str(script)],
        input=json.dumps(payload, ensure_ascii=False),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        # 平台跑钩子时会设置这个变量；测试里直连子进程也要给，
        # 否则 Windows 默认按 GBK 输出，读回来就是乱码。
        env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1"},
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout.strip().splitlines()[0])


def test_pii_redact_masks_before_tool_arguments(entries):
    entry = _entry(entries, "pii_redact")
    arguments = {
        "note": "联系 13812345678 或 zhang.san@example.com",
        "id": "110101199003071234",
        "card": "6222020200112233445",
        "password": "hunter2",
        "nested": {"Authorization": "Bearer abc"},
    }
    body = _run_hook(entry, {"event": "before_tool", "tool": "echo", "arguments": arguments})

    assert body["ok"] is True
    cleaned = body["arguments"]
    assert "13812345678" not in json.dumps(cleaned, ensure_ascii=False)
    assert "138****5678" in cleaned["note"]
    assert "z***@example.com" in cleaned["note"]
    assert cleaned["password"] == "***"
    assert cleaned["nested"]["Authorization"] == "***"
    assert cleaned["id"].endswith("1234") and "*" in cleaned["id"]
    assert "*" in cleaned["card"]


def test_pii_redact_masks_after_tool_result(entries):
    entry = _entry(entries, "pii_redact")
    body = _run_hook(
        entry,
        {
            "event": "after_tool",
            "tool": "echo",
            "result": {"text": "邮箱 a@b.com，卡号 6222020200112233"},
        },
    )
    text = body["result"]["text"]
    assert "a***@b.com" in text
    assert "a@b.com" not in text
    assert "6222020200112233" not in text


def test_csv_sql_infers_numbers_and_orders(entries):
    result = _run(
        _entry(entries, "csv_sql"),
        {
            "csv": "city,sales\n北京,12\n上海,30\n",
            "query": "SELECT city, sales FROM data ORDER BY sales DESC",
        },
    )
    assert result["columns"] == ["city", "sales"]
    assert result["rows"] == [["上海", 30], ["北京", 12]]
    assert result["row_count"] == 2


def test_csv_sql_rejects_writes(entries):
    from app.core.errors import AppError

    with pytest.raises(AppError) as excinfo:
        _run(
            _entry(entries, "csv_sql"),
            {"csv": "a\n1\n", "query": "DELETE FROM data"},
        )
    assert "readonly" in str(excinfo.value).lower()


def test_csv_sql_caps_rows(entries):
    result = _run(
        _entry(entries, "csv_sql"),
        {"csv": "n\n1\n2\n3\n", "query": "SELECT n FROM data ORDER BY n"},
        config={"max_rows": 2},
    )
    assert result["rows"] == [[1], [2]]
    assert result["truncated"] is True


def test_text_diff_counts_changes(entries):
    result = _run(
        _entry(entries, "text_diff"),
        {"before": "a\nb\n", "after": "a\nc\n"},
    )
    assert result["identical"] is False
    assert result["added"] == 1
    assert result["removed"] == 1
    assert "-b" in result["diff"] and "+c" in result["diff"]


def test_text_diff_identical(entries):
    result = _run(
        _entry(entries, "text_diff"),
        {"before": "same\n", "after": "same\n"},
    )
    assert result["identical"] is True
    assert result["added"] == 0 and result["removed"] == 0


def test_cron_describe_next_runs_are_weekdays_at_nine(entries):
    from datetime import datetime

    result = _run(
        _entry(entries, "cron_describe"),
        {"expression": "0 9 * * 1-5", "count": 3},
    )
    assert result["valid"] is True
    assert "周一" in result["description"]
    assert len(result["next_runs"]) == 3
    for item in result["next_runs"]:
        moment = datetime.fromisoformat(item)
        assert moment.hour == 9 and moment.minute == 0
        assert moment.weekday() < 5


def test_cron_describe_rejects_bad_expression(entries):
    from app.core.errors import AppError

    with pytest.raises(AppError) as excinfo:
        _run(_entry(entries, "cron_describe"), {"expression": "0 99 * * *"})
    assert "范围" in str(excinfo.value)


def test_webhook_send_dry_run_builds_format_payload(entries):
    result = _run(
        _entry(entries, "webhook_send"),
        {"text": "巡检完成", "dry_run": True},
        config={"format": "dingtalk"},
    )
    assert result["dry_run"] is True
    assert result["payload"] == {"msgtype": "text", "text": {"content": "巡检完成"}}


def test_webhook_send_rejects_non_http_url(entries):
    from app.core.errors import AppError

    with pytest.raises(AppError) as excinfo:
        _run(
            _entry(entries, "webhook_send"),
            {"text": "hi"},
            config={"webhook_url": "file:///etc/passwd"},
        )
    assert "http/https" in str(excinfo.value)


def test_webhook_send_denies_private_network(entries):
    from app.core.errors import AppError

    with pytest.raises(AppError) as excinfo:
        _run(
            _entry(entries, "webhook_send"),
            {"text": "hi"},
            config={"webhook_url": "http://127.0.0.1:9/hook"},
        )
    assert "非公网" in str(excinfo.value)


def test_ip_calc_reports_range_and_membership(entries):
    result = _run(
        _entry(entries, "ip_calc"),
        {"cidr": "10.0.0.0/24", "address": "10.0.0.7"},
    )
    assert result["network"] == "10.0.0.0"
    assert result["broadcast"] == "10.0.0.255"
    assert result["first_host"] == "10.0.0.1"
    assert result["last_host"] == "10.0.0.254"
    assert result["num_addresses"] == 256
    assert result["address_in_network"] is True
    assert result["is_private"] is True


def test_ip_calc_slash_31_has_no_host_math(entries):
    result = _run(_entry(entries, "ip_calc"), {"cidr": "10.0.0.0/31"})
    assert result["first_host"] == "10.0.0.0"
    assert result["last_host"] == "10.0.0.1"


def test_url_toolkit_parses_and_strips_tracking(entries):
    result = _run(
        _entry(entries, "url_toolkit"),
        {"url": "HTTPS://Example.com:443/a?b=1&utm_source=x&b=2", "strip_tracking": True},
    )
    assert result["scheme"] == "https"
    assert result["host"] == "example.com"
    assert result["query"] == {"b": ["1", "2"]}
    assert result["removed_tracking"] == 1
    assert "utm_source" not in result["normalized"]


def test_path_guard_denies_sensitive_paths(entries):
    entry = _entry(entries, "path_guard")
    denied = _run_hook(
        entry,
        {
            "event": "before_tool",
            "tool": "local_directory.read",
            "arguments": {"path": "config/.env"},
        },
    )
    assert "凭据" in denied["deny"] or "敏感" in denied["deny"]

    allowed = _run_hook(
        entry,
        {
            "event": "before_tool",
            "tool": "local_directory.read",
            "arguments": {"path": "src/app.ts"},
        },
    )
    assert "deny" not in allowed


def test_path_guard_ignores_other_tools(entries):
    body = _run_hook(
        _entry(entries, "path_guard"),
        {"event": "before_tool", "tool": "echo", "arguments": {"text": ".env"}},
    )
    assert "deny" not in body
