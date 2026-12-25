# Java、Python、Rust、Go、SQLite 和 Git 工具

## Java 开发

授权根目录需包含 pom.xml 或 build.gradle、build.gradle.kts。安装兼容的 JDK，优先使用项目自带的 Maven 或 Gradle Wrapper，否则从 PATH 查找 mvn 或 gradle。shell.which 仅检查 PATH。使用本机受控执行，逐项授权并审批。即使列出任务也可能执行构建脚本、访问目录外文件、下载依赖或工具链，仅用于可信项目。审批校验根构建文件及常用 Wrapper 文件，不覆盖所有子模块与插件。

| 工具 | 默认命令 | 功能 |
| --- | --- | --- |
| shell.maven.validate | `mvn -B -ntp validate` | Maven 校验项目配置 |
| shell.maven.compile | `mvn -B -ntp compile` | Maven 编译主源码 |
| shell.maven.test | `mvn -B -ntp test` | Maven 运行单元测试 |
| shell.maven.package | `mvn -B -ntp package` | Maven 打包项目 |
| shell.maven.verify | `mvn -B -ntp verify` | Maven 运行验证阶段 |
| shell.gradle.classes | `gradle --no-daemon --console=plain classes` | Gradle 编译主类及资源 |
| shell.gradle.test | `gradle --no-daemon --console=plain test` | Gradle 运行测试 |
| shell.gradle.build | `gradle --no-daemon --console=plain build` | Gradle 构建并检查项目 |
| shell.gradle.tasks | `gradle --no-daemon --console=plain tasks` | Gradle 列出可用任务 |
| shell.gradle.dependencies | `gradle --no-daemon --console=plain dependencies` | Gradle 查看依赖树 |

Go 开发工具包要求授权根目录有 go.mod，审批绑定该目录的 go.mod、go.sum、go.work 和 go.work.sum。命令使用 -mod=readonly，可能下载依赖或工具链、写入缓存及 go.sum。测试会执行项目代码。仅支持模块根目录，工作区中的其他模块不保证包含在 ./... 中。

| 工具 | 命令 | 用途 |
| --- | --- | --- |
| shell.go.build | `go build -mod=readonly ./...` | 构建 Go 模块全部包 |
| shell.go.test | `go test -mod=readonly -count=1 ./...` | 运行 Go 测试，禁用测试结果缓存 |
| shell.go.coverage | `go test -mod=readonly -cover ./...` | 统计 Go 测试覆盖率 |
| shell.go.vet | `go vet -mod=readonly ./...` | 运行 Go 静态检查 |
| shell.go.packages | `go list -mod=readonly ./...` | 列出 Go 模块中的包 |

## 本机执行

以下十项分别授权。Python 覆盖率会写入 .coverage，失败重跑无匹配用例时 pytest 会返回退出码 5。Go 模块校验使用 go mod verify，可能下载模块元数据或更新 go.sum。单次基准适合快速检查，耗时不宜作为稳定性能指标。

| 工具 | 固定命令 | 用途 |
| --- | --- | --- |
| shell.python.coverage | `python -m pytest -q --cov=. --cov-report=term-missing` | 运行 pytest 并显示覆盖率和未覆盖行，需要 pytest-cov |
| shell.python.last_failed | `python -m pytest -q --last-failed --last-failed-no-failures=none` | 仅重跑 pytest 缓存中失败的测试，无记录时不运行 |
| shell.python.lint_stats | `python -m ruff check --statistics .` | 按规则统计 Ruff 代码问题 |
| shell.rust.release | `cargo build --offline --release` | 离线构建 Rust 发布版本 |
| shell.rust.features | `cargo tree --offline -e features` | 离线查看 Rust 依赖启用的特性 |
| shell.rust.collect | `cargo test --offline -- --list` | 离线编译并列出 Rust 测试，可能执行自定义测试程序 |
| shell.go.modules | `go list -mod=readonly -m all` | 列出 Go 模块依赖和版本 |
| shell.go.verify | `go mod verify` | 校验 Go 模块缓存中的依赖文件 |
| shell.go.collect | `go test -mod=readonly -list=. ./...` | 列出 Go 顶层测试和基准，可能执行初始化代码 |
| shell.go.benchmark | `go test -mod=readonly -run="^$" -bench=. -benchmem -benchtime=1x ./...` | 执行 Go 单次基准测试并统计内存分配 |

仅用于可信项目。选择工作目录、授予编辑权限并保存本机受控执行模式，再为 Agent 授权所需的工具。每个工具不接收参数，提交后先核对命令和目录。变更目录、执行配置或项目清单会使旧审批失效。审批绑定清单，不能保证所有源文件未被修改。本机程序可访问目录外文件和网络，不需要授予任意 shell.exec。

| 工具 | 固定操作 |
| --- | --- |
| shell.python.test | python -m unittest discover |
| shell.python.pytest | python -m pytest -q |
| shell.python.build | python -m pip wheel --no-deps --no-index --no-build-isolation --wheel-dir dist . |
| shell.python.lint | python -m ruff check . |
| shell.python.typecheck | python -m mypy . |
| shell.rust.check | cargo check --offline |
| shell.rust.build | cargo build --offline |
| shell.rust.test | cargo test --offline |
| shell.rust.clippy | cargo clippy --offline |
| shell.rust.fmt_check | cargo fmt --all -- --check |
| shell.python.deps_check | python -m pip --disable-pip-version-check check（检查当前 Python 环境已安装依赖的兼容性） |
| shell.python.fmt_check | python -m ruff format --check .（检查 Python 格式，需要预装 Ruff） |
| shell.python.collect | python -m pytest --collect-only -q（收集 pytest 用例，可能执行导入和插件代码） |
| shell.python.packages | python -m pip --disable-pip-version-check list --format=freeze（列出当前 Python 环境已安装的包名和版本） |
| shell.python.slow_tests | python -m pytest -q --durations=10 --durations-min=0（运行 pytest 并报告最慢的 10 个测试阶段） |
| shell.rust.duplicates | cargo tree --offline --workspace --duplicates（离线列出 Rust 工作区中存在多个版本的依赖） |
| shell.rust.all_targets | cargo check --offline --workspace --all-targets（离线检查 Rust 工作区全部目标，包括测试、示例和基准） |
| shell.rust.tree | cargo tree --offline（离线查看 Rust 依赖树） |
| shell.rust.doc | cargo doc --offline --no-deps（离线生成 Rust 项目文档） |
| shell.rust.doctest | cargo test --offline --doc（离线运行 Rust 文档示例测试） |

Python 优先选择项目 .venv，回退到系统解释器。项目根目录应有 pyproject.toml、setup.py、setup.cfg 或 requirements.txt。Python 的可选工具和构建依赖需预先安装。Rust 需要 Cargo.toml 和本机工具链，离线构建仍可能运行 build.rs、过程宏及测试代码。

## SQLite 快照

`database.storage` 返回页大小、总页数、空闲页数及对应字节数，空闲空间只统计整页。`database.quick_check` 执行 SQLite 快速完整性检查，只返回布尔值 `ok`，无法读取的文件会报错。此检查不覆盖外键一致性。两个工具分别授权，只接受 `{"path":"demo.db"}`。

`database.count` 返回普通表总行数，`database.foreign_keys` 按外键编号和列序号列出最多 100 条外键列映射及更新、删除规则。两者均单独授权，参数示例为 `{"path":"demo.db","table":"orders"}`。

database.tables、database.schema、database.indexes、database.query、database.explain 分别授权。仅处理授权目录内的独立 SQLite 数据库文件，支持 .db、.sqlite、.sqlite3，最大 16 MiB。使用数据库导出或备份的独立副本，不支持 WAL 模式、视图、虚拟表、外部连接和写入。查询结果可能包含业务数据，请只授予必要的工具并选择必要的列。

先用 `database.tables` 传入 `{"path":"demo.db"}`，再用 schema 或 indexes 加上 `"table":"orders"`。query 与 explain 使用相同结构，例如 `{"path":"demo.db","table":"orders","columns":["id","amount"],"where":{"status":"open"},"limit":20}`。条件仅支持等值与空值，默认最多 20 行，上限 100 行。explain 返回查询计划。数据库不接受 SQL 文本。

## Git 只读

`git.untracked_files` 列出未跟踪且未被 Git 忽略的路径。`git.deleted_files` 列出索引中仍存在但工作区已删除的路径。使用 `{"repo":"demo","limit":50}`，不返回文件内容。

`git.staged_files` 列出暂存区待提交的路径，排除未解决的冲突。重命名按删除和新增展示。`git.conflicts` 列出索引中仍有冲突的路径。两者只返回路径和截断标记，参数示例为 `{"repo":"demo","limit":50}`。

在平台配置允许的 Git 仓库根目录。Agent 启用目录隔离时，仓库也必须位于当前授权目录内。git.branches 列出本地分支，git.tags 列出标签，git.tracked_files 列出索引中的文件，git.changed_files 列出指定提交相对第一父提交变更的路径。均使用 `{"repo":"demo"}`，可传 limit。changed_files 可传 revision，支持 HEAD 和 7 至 64 位十六进制提交 ID。不会切换分支、修改索引或访问远端。
