"""探针 3：确认 commit() 之后对象是否被 expire，以及 refresh SELECT 是否被租户过滤。

要回答三个问题：
  Q1  authenticate() 返回后，user/session 是否处于 expired 状态？
  Q2  访问 user.subject 时是否真的发出了一条 SELECT？
  Q3  这条 SELECT 里有没有 tenant_id 条件？current_tenant() 此时是什么？
"""
import os
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="probe-sql-"))
os.environ["DATABASE_URL"] = "sqlite:///" + (TMP / "probe.db").as_posix()
os.environ["MODEL_PROVIDER"] = "mock"
os.environ["MODEL_API_KEY"] = ""
os.environ["LOG_LEVEL"] = "WARNING"
os.environ["ARTIFACT_DIR"] = (TMP / "artifacts").as_posix()
os.environ["CRON_ENABLED"] = "false"
os.environ["KNOWLEDGE_INDEX_ENABLED"] = "false"

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from sqlalchemy import event, inspect  # noqa: E402

from app.core.security import hash_password  # noqa: E402
from app.core.tenancy import DEFAULT_TENANT, current_tenant, reset_tenant, set_tenant  # noqa: E402
from app.db.session import Base, SessionLocal, engine  # noqa: E402
from app.models.entities import Membership, User  # noqa: E402
from app.services.password_auth import PasswordAuthService  # noqa: E402

Base.metadata.create_all(engine)

TENANT_A = "tenant-a"

STATEMENTS: list[str] = []


@event.listens_for(engine, "before_cursor_execute")
def _log(conn, cursor, statement, params, context, executemany):
    STATEMENTS.append(" ".join(statement.split()))


tok = set_tenant(TENANT_A)
try:
    with SessionLocal() as db:
        user = User(
            subject="local:bob",
            display_name="bob",
            auth_source="local",
            password_hash=hash_password("correct-horse-1"),
            tenant_id=TENANT_A,
        )
        db.add(user)
        db.flush()
        db.add(Membership(subject="local:bob", role="admin", tenant_id=TENANT_A))
        db.commit()
        raw, _session, _u = PasswordAuthService(db).login(
            username="local:bob", password="correct-horse-1"
        )
        db.commit()
finally:
    reset_tenant(tok)

# —— 模拟 deps.get_principal 的顺序 ——
with SessionLocal() as db:
    STATEMENTS.clear()
    # 注意：此刻 current_tenant() 应为 DEFAULT（还没有 set_tenant）
    print("current_tenant() before authenticate =", current_tenant())

    authed = PasswordAuthService(db).authenticate(raw)
    user, session = authed

    print("Q1 user expired attrs:", inspect(user).expired_attributes)
    print("Q1 session expired attrs:", inspect(session).expired_attributes)

    STATEMENTS.clear()
    subj = user.subject
    print("Q2 user.subject =", subj)
    print("Q2 SELECTs emitted on attribute access:")
    for s in STATEMENTS:
        print("   ", s)

    STATEMENTS.clear()
    tid = user.tenant_id
    print("Q3 user.tenant_id =", tid)
    for s in STATEMENTS:
        print("   ", s)

print("\n--- 最终结论依据 ---")
print("default tenant user id:", user.id)
