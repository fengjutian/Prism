"""探针：验证 PasswordAuthService.authenticate() 改成 commit() 后的跨租户行为。

假设：commit() 会 expire 所有 ORM 对象（expire_on_commit=True 默认值），
之后访问 user.subject 会触发一次 refresh SELECT；而这条 SELECT 受租户过滤
（with_loader_criteria）约束，于是非 default 租户的密码用户会拿不到行。
"""
import os
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="probe-expire-"))
os.environ["DATABASE_URL"] = "sqlite:///" + (TMP / "probe.db").as_posix()
os.environ["MODEL_PROVIDER"] = "mock"
os.environ["MODEL_API_KEY"] = ""
os.environ["LOG_LEVEL"] = "WARNING"
os.environ["ARTIFACT_DIR"] = (TMP / "artifacts").as_posix()
os.environ["CRON_ENABLED"] = "false"
os.environ["KNOWLEDGE_INDEX_ENABLED"] = "false"
os.environ["AUTH_ENABLED"] = "true"

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from sqlalchemy import text  # noqa: E402

from app.core.security import hash_password  # noqa: E402
from app.core.tenancy import DEFAULT_TENANT, reset_tenant, set_tenant  # noqa: E402
from app.db.session import Base, SessionLocal, engine  # noqa: E402
from app.models.entities import Membership, PasswordSession, User  # noqa: E402
from app.services.password_auth import PasswordAuthService  # noqa: E402
from app.services.tenants import ensure_tenant_exists  # noqa: E402

Base.metadata.create_all(engine)

TENANT_A = "tenant-a"


def make_user(tenant: str, subject: str) -> tuple[str, str]:
    """建一个属于 tenant 的密码用户，返回 (user_id, 原始 session token)。"""
    tok = set_tenant(tenant)
    try:
        with SessionLocal() as db:
            ensure_tenant_exists(db, tenant, name=tenant)
            user = User(
                subject=subject,
                display_name=subject,
                auth_source="local",
                password_hash=hash_password("correct-horse-1"),
                tenant_id=tenant,
            )
            db.add(user)
            db.flush()
            db.add(Membership(subject=subject, role="admin", tenant_id=tenant))
            db.commit()
            db.refresh(user)

            raw, session, _u = PasswordAuthService(db).login(
                username=subject, password="correct-horse-1"
            )
            db.commit()
            return user.id, raw
    finally:
        reset_tenant(tok)


def probe(tenant: str, subject: str) -> None:
    print(f"\n=== tenant={tenant} subject={subject} ===")
    user_id, raw = make_user(tenant, subject)

    # 模拟 deps.get_principal：认证发生在 set_tenant 之前，此时 current_tenant() 是默认值。
    with SessionLocal() as db:
        authed = PasswordAuthService(db).authenticate(raw)
        print("authenticate() ->", "None" if authed is None else "ok")
        if authed is None:
            return
        user, session = authed
        print("  session.last_used_at =", session.last_used_at)
        try:
            # 这一行就是 deps.py 里 principal_for(key_id=password_user.subject, ...) 的取值。
            print("  user.subject =", user.subject)
            print("  user.tenant_id =", user.tenant_id)
            print("  RESULT: 属性访问成功")
        except Exception as exc:  # noqa: BLE001
            print(f"  RESULT: 属性访问抛错 -> {type(exc).__name__}: {exc}")


probe(DEFAULT_TENANT, "local:alice")
probe(TENANT_A, "local:bob")

with engine.begin() as conn:
    rows = conn.execute(text("SELECT subject, tenant_id FROM users")).fetchall()
print("\nusers 表:", rows)
