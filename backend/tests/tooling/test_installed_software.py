"""``desktop.installed_software``：只读枚举本机已安装软件。"""

from __future__ import annotations

import asyncio
import plistlib

from app.db.session import SessionLocal
from app.models.entities import ToolDefinition
from app.services.governance.policy import DIRECTORY_RESTRICTED_BUILTINS
from app.services.tooling.builtin import installed_software as tool
from app.services.tooling.core import executor as tool_executor
from app.services.tooling.core.offload import DEFAULT_ALLOWED_TOOLS


def test_paginate_filters_sorts_and_limits():
    entries = [
        {"name": "Zed", "version": "1.0", "source": "dpkg"},
        {"name": "alpha", "version": "2.0", "publisher": "Acme", "source": "dpkg"},
        {"name": "Beta", "version": "3.0", "source": "rpm"},
    ]

    filtered, total = tool._paginate(entries, query="acme", limit=10, offset=0)
    assert total == 1
    assert [item["name"] for item in filtered] == ["alpha"]

    page, total = tool._paginate(entries, query="", limit=2, offset=0)
    assert total == 3
    assert [item["name"] for item in page] == ["alpha", "Beta"]

    rest, _ = tool._paginate(entries, query="", limit=2, offset=2)
    assert [item["name"] for item in rest] == ["Zed"]


def test_dedupe_removes_same_name_and_version():
    entries = tool._dedupe(
        [
            {"name": "Demo", "version": "1.0", "source": "dpkg"},
            {"name": "demo", "version": "1.0", "source": "snap"},
            {"name": "Demo", "version": "2.0", "source": "dpkg"},
        ]
    )
    assert [(item["name"], item["version"]) for item in entries] == [
        ("Demo", "1.0"),
        ("Demo", "2.0"),
    ]


def test_normalization_drops_empty_optional_fields():
    entry = tool._normalize_entry(
        {"name": "  Demo   App ", "version": "", "publisher": "", "source": "dpkg"}
    )
    assert entry == {"name": "Demo App", "version": "", "source": "dpkg"}


def test_invalid_arguments_return_actionable_error():
    result = tool.run_installed_software({"limit": 0})
    assert "error" in result
    assert "1..500" in result["hint"]

    result = tool.run_installed_software({"query": 123})
    assert "error" in result


def test_run_paginates_collected_entries(monkeypatch):
    monkeypatch.setattr(
        tool,
        "collect_installed_software",
        lambda: [
            {"name": "Zed", "version": "1.0", "source": "dpkg"},
            {"name": "Alpha", "version": "2.0", "source": "dpkg"},
            {"name": "Beta", "version": "3.0", "source": "rpm"},
        ],
    )
    monkeypatch.setattr(tool, "_platform_family", lambda _name=None: "linux")

    result = tool.run_installed_software({"limit": 2})
    assert result["platform"] == "linux"
    assert result["total"] == 3
    assert result["returned"] == 2
    assert result["has_more"] is True
    assert result["sources"] == ["dpkg", "rpm"]
    assert [item["name"] for item in result["items"]] == ["Alpha", "Beta"]

    filtered = tool.run_installed_software({"query": "beta"})
    assert filtered["total"] == 1
    assert filtered["items"][0]["name"] == "Beta"


def test_empty_result_explains_platform_limits(monkeypatch):
    monkeypatch.setattr(tool, "collect_installed_software", lambda: [])
    monkeypatch.setattr(tool, "_platform_family", lambda _name=None: "unknown")

    result = tool.run_installed_software({})
    assert result["total"] == 0
    assert "hint" in result


def test_dpkg_parser_keeps_only_installed_packages(tmp_path):
    status = tmp_path / "status"
    status.write_text(
        "Package: curl\n"
        "Status: install ok installed\n"
        "Version: 8.5.0-2\n"
        "Description: command line tool\n"
        " continuation line\n"
        "\n"
        "Package: removed-tool\n"
        "Status: deinstall ok config-files\n"
        "Version: 1.0\n"
        "\n",
        encoding="utf-8",
    )

    entries = tool._parse_dpkg_status(status)
    assert entries == [{"name": "curl", "version": "8.5.0-2", "source": "dpkg"}]


def test_pacman_parser_reads_desc_file(tmp_path):
    package_dir = tmp_path / "demo-1.0-1"
    package_dir.mkdir()
    (package_dir / "desc").write_text(
        "%NAME%\ndemo\n\n%VERSION%\n1.0-1\n\n%PACKAGER%\nDemo Packager\n\n",
        encoding="utf-8",
    )

    entries = tool._pacman_entries(tmp_path)
    assert entries == [
        {"name": "demo", "version": "1.0-1", "publisher": "Demo Packager", "source": "pacman"}
    ]


def test_macos_scans_app_bundle(tmp_path):
    app = tmp_path / "Demo.app"
    contents = app / "Contents"
    contents.mkdir(parents=True)
    with (contents / "Info.plist").open("wb") as handle:
        plistlib.dump(
            {
                "CFBundleDisplayName": "Demo App",
                "CFBundleShortVersionString": "1.2.3",
                "CFBundleIdentifier": "com.example.demo",
            },
            handle,
        )

    entries = tool._macos_entries([tmp_path])
    assert entries == [
        {
            "name": "Demo App",
            "version": "1.2.3",
            "identifier": "com.example.demo",
            "install_location": str(app),
            "source": "macos-app-bundle",
        }
    ]


class _FakeKey:
    def __init__(self, values=None, subkeys=None):
        self.values = values or {}
        self.subkeys = subkeys or {}

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


class _FakeWinreg:
    HKEY_LOCAL_MACHINE = "HKLM"
    HKEY_CURRENT_USER = "HKCU"
    KEY_READ = 1
    KEY_WOW64_64KEY = 2
    KEY_WOW64_32KEY = 4

    def __init__(self, locations):
        self.locations = locations

    def OpenKey(self, key, path, reserved=0, access=0):
        if isinstance(key, str):
            node = self.locations.get((key, path))
            if node is None:
                raise OSError("missing key")
            return _FakeKey(subkeys=node)
        if path not in key.subkeys:
            raise OSError("missing subkey")
        return _FakeKey(values=key.subkeys[path])

    def EnumKey(self, key, index):
        names = list(key.subkeys)
        if index >= len(names):
            raise OSError("no more subkeys")
        return names[index]

    def QueryValueEx(self, key, name):
        if name not in key.values:
            raise OSError("missing value")
        return key.values[name], 1


def test_windows_registry_parsing_filters_updates_and_components():
    path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    fake = _FakeWinreg(
        {
            (_FakeWinreg.HKEY_LOCAL_MACHINE, path): {
                "Demo": {
                    "DisplayName": "Demo App",
                    "DisplayVersion": "1.0",
                    "Publisher": "Demo Corp",
                    "InstallLocation": r"C:\Demo",
                },
                "Component": {"DisplayName": "Hidden Component", "SystemComponent": 1},
                "Update": {"DisplayName": "KB123", "ReleaseType": "Update"},
                "Nameless": {"DisplayVersion": "9.9"},
            }
        }
    )

    entries = tool._dedupe(tool._windows_entries(fake))
    assert entries == [
        {
            "name": "Demo App",
            "version": "1.0",
            "publisher": "Demo Corp",
            "install_location": r"C:\Demo",
            "source": "windows-registry",
        }
    ]


def test_ensure_registers_once(client):
    with SessionLocal() as db:
        assert tool.ensure_installed_software_tool(db) == [tool.INSTALLED_SOFTWARE_TOOL]
        db.commit()

    with SessionLocal() as db:
        assert tool.ensure_installed_software_tool(db) == []
        definition = db.query(ToolDefinition).filter_by(name=tool.INSTALLED_SOFTWARE_TOOL).one()
        assert definition.read_only is True
        assert definition.execution_type == "builtin"
        assert definition.timeout_seconds == 30.0


def test_tool_is_whitelisted_and_requires_explicit_policy():
    assert tool.INSTALLED_SOFTWARE_TOOL in tool_executor.BUILTIN_IMPLEMENTATIONS
    assert tool.INSTALLED_SOFTWARE_TOOL in DIRECTORY_RESTRICTED_BUILTINS
    # 主机软件清单属于用户数据，不默认放行；注册只让它可被策略授权。
    assert tool.INSTALLED_SOFTWARE_TOOL not in DEFAULT_ALLOWED_TOOLS


def test_executor_dispatches_installed_software(monkeypatch):
    monkeypatch.setitem(
        tool_executor.BUILTIN_IMPLEMENTATIONS,
        tool.INSTALLED_SOFTWARE_TOOL,
        lambda arguments: {"echo": arguments},
    )
    definition = ToolDefinition(
        name=tool.INSTALLED_SOFTWARE_TOOL,
        execution_type="builtin",
        timeout_seconds=5.0,
    )

    result = asyncio.run(tool_executor.execute_tool(definition, {"limit": 1}))
    assert result == {"echo": {"limit": 1}}
