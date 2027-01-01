# 真实 PostgreSQL 回归 · 验收证据

- 验收结论：待验证
- 口径：SQLite 是默认部署与 CI 主路径，PG/MySQL 只保留语法与迁移兼容（离线渲染校验进 CI）。
  真实实例回归是「后续可选验证」——没做之前，PG 路径不能被当成与 SQLite 等价。

## real-postgres-regression · 在真实 PostgreSQL 实例上跑通迁移与回归

- 状态：待验证
- 原因：项目以 SQLite 为主数据库，PG 真实实例回归被列为后续可选验证；CI 的 postgres job 只跑 PG 分支的迁移与列级漂移、JSON 往返，不是全量业务回归。
- 前置：一个真实 PostgreSQL 实例（CI 的 `postgres` job 只提供部分覆盖）、`TEST_POSTGRES_DSN` 之类的连接配置。
- 复现步骤：对 PG 库跑 `alembic upgrade head` → 跑 `backend/tests/platform/test_postgres_dialect.py` → 再跑一轮与租户隔离、审计哈希链、配额扣减相关的业务用例。
- 影响面：PG 下的 `.hmpkg` 整包与快照被**明确拒绝**（已测，与 SQLite 路径不同）；其余行为是否等价还没有对照证据。
