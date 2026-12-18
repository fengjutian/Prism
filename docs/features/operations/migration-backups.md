# 数据库迁移前备份

应用启动发现 Alembic 版本落后时，会在执行迁移前创建一致性备份：

- SQLite 使用在线备份 API；
- PostgreSQL 使用 `pg_dump --format=custom`；
- MySQL 使用 `mysqldump --single-transaction`，也兼容 `mariadb-dump`。

外部数据库的备份默认写入 `backend/.local/database-backups`，可通过
`DATABASE_BACKUP_DIR` 指定持久化目录。数据库密码只通过子进程环境传递，不写入命令参数或文件名。

如果数据库已经处于最新版本，不会创建备份。如果 dump 工具缺失、执行失败或生成空文件，迁移会中止，
应用不会带着未备份的数据继续升级。相同数据库和目标迁移版本已有非空备份时会直接复用。

该机制只保护应用自动迁移这一时刻。生产部署仍应配置独立的定时备份、异地保存、保留策略和恢复演练。
