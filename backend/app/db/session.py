from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.core.config import settings

# 每种后端的连接参数按需给，不要给别的方言塞它不认识的参数。
connect_args: dict = {}
if settings.is_sqlite:
    connect_args["check_same_thread"] = False
elif settings.is_mysql:
    # PyMySQL 默认就会用 utf8mb4；显式声明是为了不依赖驱动版本更新前的默认值。
    # 建库/建表仍应使用 utf8mb4（见 README「SQLite → MySQL」）。
    connect_args.update({"charset": "utf8mb4", "connect_timeout": 10})

engine_kwargs: dict = {
    "connect_args": connect_args,
    "pool_pre_ping": True,
}
if settings.is_mysql:
    # 服务端 wait_timeout 默认 8 小时，连接池里的连接可能先被服务端单方面掐掉。
    # 提前回收，避免拿到已断的连接到 pool_pre_ping 之外的地方（例如长事务）。
    engine_kwargs["pool_recycle"] = 1800
    # REPEATABLE READ（MySQL 默认）在 Web 请求里会带来间隙锁和读到旧快照的问题；
    # 这里按 PostgreSQL / SQLite 的语义统一成读已提交。
    engine_kwargs["isolation_level"] = "READ COMMITTED"

engine = create_engine(settings.database_url, **engine_kwargs)


if settings.is_sqlite:

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_connection, connection_record):  # noqa: ANN001 - DBAPI 回调
        """开 WAL：运行任务在写、回放端点在读，两者不能互相卡死。

        SQLite 默认的 rollback journal 下，写事务会阻塞读者，
        断线重连的回放就会撞上 "database is locked"。
        """
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)

class Base(DeclarativeBase):
    pass

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# 注册租户过滤（必须在 Base 定义之后导入，否则无法引用）
import app.db.tenancy  # noqa: E402, F401
