"""探针 2：端到端验证「非 default 租户的密码用户」在新 commit() 之后能否正常鉴权。

关键顺序（app/api/deps.py）：
  1. authenticate(raw)         <- 这里 commit()，所有 ORM 对象被 expire
  2. password_user.subject     <- 访问已过期属性 -> 触发 refresh SELECT
  3. set_tenant(principal.tenant_id)  <- 租户上下文此刻才切过去

refresh SELECT 受租户过滤约束，而第 2 步时 current_tenant() 还是 "default"。
"""
import os
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="probe-e2e-"))
os.environ["DATABASE_URL"] = "sqlite:///" + (TMP / "probe.db").as_posix()
os.environ["MODEL_PROVIDER"] = "mock"
os.environ["MODEL_API_KEY"] = ""
os.environ["LOG_LEVEL"] = "WARNING"
os.environ["ARTIFACT_DIR"] = (TMP / "artifacts").as_posix()
os.environ["CRON_ENABLED"] = "false"
os.environ["KNOWLEDGE_INDEX_ENABLED"] = "false"

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.security import hash_password  # noqa: E402
from app.core.tenancy import reset_tenant, set_tenant  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models.entities import Membership, User  # noqa: E402
from app.services.tenants import ensure_tenant_exists  # noqa: E402

TENANT_A = "tenant-a"
SUBJECT = "local:bob"

with TestClient(app) as client:
    # lifespan 里已经跑完 alembic 迁移，现在可以写数据了。
    tok = set_tenant(TENANT_A)
    try:
        with SessionLocal() as db:
            ensure_tenant_exists(db, TENANT_A, name=TENANT_A)
            user = User(
                subject=SUBJECT,
                display_name="bob",
                auth_source="local",
                password_hash=hash_password("correct-horse-1"),
                tenant_id=TENANT_A,
            )
            db.add(user)
            db.flush()
            db.add(Membership(subject=SUBJECT, role="admin", tenant_id=TENANT_A))
            db.commit()
            print("created user:", user.id, "tenant:", user.tenant_id)
    finally:
        reset_tenant(tok)

    login = client.post(
        "/api/v1/auth/password/login",
        json={"username": "bob", "password": "correct-horse-1"},
    )
    print("login status:", login.status_code)
    if login.status_code != 200:
        print("login body:", login.text[:800])
        raise SystemExit(1)
    token = login.json()["access_token"]

    me = client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})
    print("GET /api/v1/me status:", me.status_code)
    print("me body:", me.text[:800])

    agents = client.get("/api/v1/agents", headers={"Authorization": f"Bearer {token}"})
    print("GET /api/v1/agents status:", agents.status_code)
    print("agents body:", agents.text[:300])
