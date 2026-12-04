"""内置插件的供给本身要有一道回归检查。

这些插件是**随代码发布的内容**：清单写错、入口文件丢了、技能头不合法，
都不会让单元测试变红——直到有人装上去才发现。所以这里逐个校验，
并顺带守住「三种 kind 都至少有一个示例」这件事。
"""

from __future__ import annotations

import sys

import pytest

from app.services.integrations import plugin_market, plugins
from app.services.skills_catalog.skill_import import parse_skill_markdown

# 市场目录随代码发布；至少要这么多条目，少了说明有人把供给删了。
MIN_BUILTIN_PLUGINS = 8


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
            assert " from \"./" not in stripped and " from './" not in stripped, entry.id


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
SMOKE_ARGS = {
    "json_query": {"json": '{"a": {"b": [10, 20]}}', "path": "a.b.1"},
    "regex_extract": {"text": "订单 A1 与 B2", "pattern": r"[A-Z]\d"},
    "base64_codec": {"text": "你好", "mode": "encode"},
    "hash_text": {"text": "你好", "algorithm": "sha256"},
    "uuid_gen": {"count": 2},
    "time_convert": {"value": "1700000000"},
    "csv_to_json": {"csv": "name,value\na,1\nb,2\n"},
    "weather_card": {"city": "北京"},
}


def test_tool_plugins_run_end_to_end(entries):
    import asyncio
    import dataclasses

    for entry in entries:
        if entry.kind != "tool":
            continue
        spec = plugins.load_plugin_spec(entry.directory)
        assert spec is not None, entry.id
        assert entry.id in SMOKE_ARGS, f"{entry.id} 没写冒烟参数"
        # 测试环境里 `python` 不保证在 PATH 上，换成当前解释器
        argv = [sys.executable, *spec.command[1:]] if spec.command[0] == "python" else spec.command
        runnable = dataclasses.replace(spec, command=argv)
        result = asyncio.run(plugins.run_plugin(runnable, SMOKE_ARGS[entry.id], timeout=20))
        assert isinstance(result, dict) and result, entry.id
