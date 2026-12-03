import sqlite3
import sys

db = sys.argv[1] if len(sys.argv) > 1 else ".tmp-migration-check.db"
c = sqlite3.connect(db)
names = {r[0] for r in c.execute("select name from sqlite_master where type='table'").fetchall()}
want = {
    "conversation_versions",
    "membership_invitations",
    "user_identities",
    "oidc_providers",
    "model_download_jobs",
    "runtime_settings",
    "tool_catalogs",
    "tool_catalog_items",
    "backup_runs",
}
print("total tables:", len(names))
print("present:", sorted(want & names))
print("missing:", sorted(want - names))
print("alembic head:", c.execute("select version_num from alembic_version").fetchall())
for col, table in (
    ("persona_code", "agents"),
    ("tool_names", "agents"),
    ("is_system", "knowledge_bases"),
    ("email", "users"),
):
    cols = {r[1] for r in c.execute(f"PRAGMA table_info({table})").fetchall()}
    print(f"{table}.{col}:", "OK" if col in cols else "MISSING")
