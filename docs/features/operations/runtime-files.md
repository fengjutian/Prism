# 本地开发运行时文件

以下路径以 backend 为启动目录。Git 和 Docker 构建上下文均忽略 .runtime。该目录可能包含正式数据，不能整体清空。

| 目录 | 内容 | 保留规则 |
| --- | --- | --- |
| .runtime/database/ | 新建开发库及其全文索引 | 持久保存，按数据库管理 |
| .runtime/tests/pytest-*/ | 每次 pytest 的应用数据库 | 进程正常退出时关闭连接并清理 |
| .runtime/tests/eval-*/ | check_all 本地评测库与目录库 | 进程正常退出时清理 |
| .runtime/tests/legacy/ | 既有测试数据库和同名 WAL、SHM 文件 | 手动归档，自动清理不会涉及 |
| .runtime/logs/ | 手动留存的测试日志 | 按需保存，后端默认仍输出至标准输出 |
| .runtime/cache/ | pytest、Ruff 和 mypy 缓存 | 可重新生成 |
| .runtime/temp/ | check_all 子进程临时目录 | 先确认相关进程已退出 |

显式 DATABASE_URL 优先。没有显式设置时，若启动目录内已有 agent_platform.db，将继续使用它及旁边的 artifact_fts.db。两个位置均有主库时，旧位置优先。SQLite 迁移备份保存在所选数据库旁的 backups/database/。桌面客户端、Compose 和 Helm 保持各自指定的持久化路径。

如需迁移旧主库，先停止所有使用该库的进程并验证备份，避免把仍在写入的数据库和 WAL 分开。切换前确认目标位置没有其他数据库。遇到没有主库的 WAL 或 SHM 时保留原件，不能仅凭文件名判断数据是否可恢复。

在 backend 下使用 PowerShell 留存测试日志的示例

```powershell
New-Item -ItemType Directory -Force .runtime/logs | Out-Null
python -m pytest *> .runtime/logs/pytest.log
```
