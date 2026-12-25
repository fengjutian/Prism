"""Closed command sets for user-approved language project checks."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

from app.core.errors import AppError, ErrorCode
from app.services.tooling.workspace.local_directory import read_local_bytes

PYTHON = {
    "shell.python.coverage": "-m pytest -q --cov=. --cov-report=term-missing",
    "shell.python.last_failed": "-m pytest -q --last-failed --last-failed-no-failures=none",
    "shell.python.lint_stats": "-m ruff check --statistics .",
    "shell.python.packages": "-m pip --disable-pip-version-check list --format=freeze",
    "shell.python.slow_tests": "-m pytest -q --durations=10 --durations-min=0",
    "shell.python.deps_check": "-m pip --disable-pip-version-check check",
    "shell.python.fmt_check": "-m ruff format --check .",
    "shell.python.collect": "-m pytest --collect-only -q",
    "shell.python.test": "-m unittest discover",
    "shell.python.pytest": "-m pytest -q",
    "shell.python.build": "-m pip wheel --no-deps --no-index --no-build-isolation --wheel-dir dist .",
    "shell.python.lint": "-m ruff check .",
    "shell.python.typecheck": "-m mypy .",
}
RUST = {
    "shell.rust.release": "cargo build --offline --release",
    "shell.rust.features": "cargo tree --offline -e features",
    "shell.rust.collect": "cargo test --offline -- --list",
    "shell.rust.duplicates": "cargo tree --offline --workspace --duplicates",
    "shell.rust.all_targets": "cargo check --offline --workspace --all-targets",
    "shell.rust.tree": "cargo tree --offline",
    "shell.rust.doc": "cargo doc --offline --no-deps",
    "shell.rust.doctest": "cargo test --offline --doc",
    "shell.rust.check": "cargo check --offline",
    "shell.rust.build": "cargo build --offline",
    "shell.rust.test": "cargo test --offline",
    "shell.rust.clippy": "cargo clippy --offline",
    "shell.rust.fmt_check": "cargo fmt --all -- --check",
}
GO = {
    "shell.go.modules": "go list -mod=readonly -m all",
    "shell.go.verify": "go mod verify",
    "shell.go.collect": "go test -mod=readonly -list=. ./...",
    "shell.go.benchmark": 'go test -mod=readonly -run="^$" -bench=. -benchmem -benchtime=1x ./...',
    "shell.go.build": "go build -mod=readonly ./...",
    "shell.go.test": "go test -mod=readonly -count=1 ./...",
    "shell.go.coverage": "go test -mod=readonly -cover ./...",
    "shell.go.vet": "go vet -mod=readonly ./...",
    "shell.go.packages": "go list -mod=readonly ./...",
}
MAVEN = {
    "shell.maven.validate": "-B -ntp validate",
    "shell.maven.compile": "-B -ntp compile",
    "shell.maven.test": "-B -ntp test",
    "shell.maven.package": "-B -ntp package",
    "shell.maven.verify": "-B -ntp verify",
}
GRADLE = {
    "shell.gradle.classes": "--no-daemon --console=plain classes",
    "shell.gradle.test": "--no-daemon --console=plain test",
    "shell.gradle.build": "--no-daemon --console=plain build",
    "shell.gradle.tasks": "--no-daemon --console=plain tasks",
    "shell.gradle.dependencies": "--no-daemon --console=plain dependencies",
}
TOOLS = {
    "shell.maven.validate": "本机审批后使用 Maven 校验项目配置，可能执行项目脚本并联网。",
    "shell.maven.compile": "本机审批后使用 Maven 编译主源码，可能执行项目脚本并联网。",
    "shell.maven.test": "本机审批后使用 Maven 运行单元测试，可能执行项目脚本并联网。",
    "shell.maven.package": "本机审批后使用 Maven 打包项目，可能执行项目脚本并联网。",
    "shell.maven.verify": "本机审批后使用 Maven 运行验证阶段，可能执行项目脚本并联网。",
    "shell.gradle.classes": "本机审批后使用 Gradle 编译主类及资源，可能执行项目脚本并联网。",
    "shell.gradle.test": "本机审批后使用 Gradle 运行测试，可能执行项目脚本并联网。",
    "shell.gradle.build": "本机审批后使用 Gradle 构建并检查项目，可能执行项目脚本并联网。",
    "shell.gradle.tasks": "本机审批后使用 Gradle 列出可用任务，可能执行项目脚本并联网。",
    "shell.gradle.dependencies": "本机审批后使用 Gradle 查看依赖树，可能执行项目脚本并联网。",
    "shell.python.coverage": "本机审批后运行 pytest 并显示覆盖率和未覆盖行，需要 pytest-cov。",
    "shell.python.last_failed": "本机审批后仅重跑 pytest 缓存中失败的测试，无记录时不运行。",
    "shell.python.lint_stats": "本机审批后按规则统计 Ruff 代码问题。",
    "shell.rust.release": "本机审批后离线构建 Rust 发布版本。",
    "shell.rust.features": "本机审批后离线查看 Rust 依赖启用的特性。",
    "shell.rust.collect": "本机审批后离线编译并列出 Rust 测试，可能执行自定义测试程序。",
    "shell.go.modules": "本机审批后列出 Go 模块依赖和版本，可能联网下载依赖。",
    "shell.go.verify": "本机审批后校验 Go 模块缓存中的依赖文件，可能联网下载依赖。",
    "shell.go.collect": "本机审批后列出 Go 顶层测试和基准，可能执行初始化代码，可能联网下载依赖。",
    "shell.go.benchmark": "本机审批后执行 Go 单次基准测试并统计内存分配，可能联网下载依赖。",
    "shell.go.build": "本机审批后构建 Go 模块全部包，可能联网下载依赖。",
    "shell.go.test": "本机审批后运行 Go 测试，禁用测试结果缓存，可能联网下载依赖。",
    "shell.go.coverage": "本机审批后统计 Go 测试覆盖率，可能联网下载依赖。",
    "shell.go.vet": "本机审批后运行 Go 静态检查，可能联网下载依赖。",
    "shell.go.packages": "本机审批后列出 Go 模块中的包，可能联网下载依赖。",
    "shell.python.packages": "本机审批后列出当前 Python 环境已安装的包名和版本。",
    "shell.python.slow_tests": "本机审批后运行 pytest 并报告最慢的 10 个测试阶段。",
    "shell.rust.duplicates": "本机审批后离线列出 Rust 工作区中存在多个版本的依赖。",
    "shell.rust.all_targets": "本机审批后离线检查 Rust 工作区全部目标，包括测试、示例和基准。",
    "shell.python.deps_check": "本机审批后检查当前 Python 环境已安装依赖的兼容性。",
    "shell.python.fmt_check": "本机审批后检查 Python 格式，需要预装 Ruff。",
    "shell.python.collect": "本机审批后收集 pytest 用例，可能执行导入和插件代码。",
    "shell.rust.tree": "本机审批后离线查看 Rust 依赖树。",
    "shell.rust.doc": "本机审批后离线生成 Rust 项目文档。",
    "shell.rust.doctest": "本机审批后离线运行 Rust 文档示例测试。",
    "shell.python.test": "本机审批后运行 Python unittest 自动发现测试。",
    "shell.python.pytest": "本机审批后运行 Python pytest 测试，需要预装 pytest。",
    "shell.python.build": "本机审批后离线构建 Python wheel 到 dist，需预装构建依赖。",
    "shell.python.lint": "本机审批后运行 Python Ruff 代码检查，不自动修复。",
    "shell.python.typecheck": "本机审批后运行 Python mypy 类型检查。",
    "shell.rust.check": "本机审批后运行 Rust cargo check 离线编译检查。",
    "shell.rust.build": "本机审批后执行 Rust Cargo 离线构建。",
    "shell.rust.test": "本机审批后执行 Rust Cargo 离线测试。",
    "shell.rust.clippy": "本机审批后执行 Rust Clippy 离线静态检查。",
    "shell.rust.fmt_check": "本机审批后检查 Rust 工作区格式，不修改源码。",
}
PYTHON_FILES = ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt")


def _python(root: Path) -> str:
    if os.name == "nt":
        return r".venv\Scripts\python.exe" if (root / ".venv/Scripts/python.exe").is_file() else "python"
    return ".venv/bin/python" if (root / ".venv/bin/python").is_file() else "python3"


def plan(name: str, root: Path, grant: str) -> dict:
    # 各分支的清单长度不同（maven/gradle/go/rust/python），统一按变长元组标注
    markers: tuple[str, ...]
    files: tuple[str, ...]
    if name in MAVEN or name in GRADLE:
        if name in MAVEN:
            markers = ("pom.xml",)
            wrapper = "mvnw.cmd" if os.name == "nt" else "mvnw"
            files = (
                *markers,
                wrapper,
                ".mvn/wrapper/maven-wrapper.properties",
                ".mvn/wrapper/maven-wrapper.jar",
                ".mvn/maven.config",
                ".mvn/jvm.config",
                ".mvn/extensions.xml",
            )
            program, options = "mvn", MAVEN[name]
        else:
            markers = ("build.gradle", "build.gradle.kts")
            wrapper = "gradlew.bat" if os.name == "nt" else "gradlew"
            files = (
                *markers,
                wrapper,
                "settings.gradle",
                "settings.gradle.kts",
                "gradle.properties",
                "gradle/wrapper/gradle-wrapper.properties",
                "gradle/wrapper/gradle-wrapper.jar",
                "gradle/libs.versions.toml",
                "gradle.lockfile",
            )
            program, options = "gradle", GRADLE[name]
        if (root / wrapper).is_file():
            program = f".{os.sep}{wrapper}"
        command = f"{program} {options}"
    elif name in GO:
        markers = ("go.mod",)
        files = (*markers, "go.sum", "go.work", "go.work.sum")
        command = GO[name]
    elif name in RUST:
        markers = ("Cargo.toml",)
        files = (*markers, "Cargo.lock")
        command = RUST[name]
    else:
        markers = files = PYTHON_FILES
        command = f"{_python(root)} {PYTHON[name]}"
    digests = {}
    for file in files:
        if (root / file).is_file():
            data = read_local_bytes(file, grant_key=grant)
            digests[file] = hashlib.sha256(data).hexdigest()
    if not any(file in digests for file in markers):
        raise AppError(
            ErrorCode.TOOL_ARGUMENTS_INVALID, "授权根目录缺少对应的项目清单或构建文件。", status_code=422
        )
    return {"command": command, "manifests": digests}
