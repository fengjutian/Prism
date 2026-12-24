# Python、Rust、SQLite 和 Git 工具

## 本机执行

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

Python 优先选择项目 .venv，回退到系统解释器。项目根目录应有 pyproject.toml、setup.py、setup.cfg 或 requirements.txt。Python 的可选工具和构建依赖需预先安装。Rust 需要 Cargo.toml 和本机工具链，离线构建仍可能运行 build.rs、过程宏及测试代码。

## SQLite 快照

database.tables、database.schema、database.indexes、database.query、database.explain 分别授权。仅处理授权目录内的独立 SQLite 数据库文件，支持 .db、.sqlite、.sqlite3，最大 16 MiB。使用数据库导出或备份的独立副本，不支持 WAL 模式、视图、虚拟表、外部连接和写入。查询结果可能包含业务数据，请只授予必要的工具并选择必要的列。

先用 `database.tables` 传入 `{"path":"demo.db"}`，再用 schema 或 indexes 加上 `"table":"orders"`。query 与 explain 使用相同结构，例如 `{"path":"demo.db","table":"orders","columns":["id","amount"],"where":{"status":"open"},"limit":20}`。条件仅支持等值与空值，默认最多 20 行，上限 100 行。explain 返回查询计划。数据库不接受 SQL 文本。

## Git 只读

在平台配置允许的 Git 仓库根目录。Agent 启用目录隔离时，仓库也必须位于当前授权目录内。git.branches 列出本地分支，git.tags 列出标签，git.tracked_files 列出索引中的文件，git.changed_files 列出指定提交相对第一父提交变更的路径。均使用 `{"repo":"demo"}`，可传 limit。changed_files 可传 revision，支持 HEAD 和 7 至 64 位十六进制提交 ID。不会切换分支、修改索引或访问远端。
