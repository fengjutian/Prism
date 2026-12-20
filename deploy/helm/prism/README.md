# Prism Helm chart（单副本基线）

这是私有化部署的第一版 Helm chart，默认 `replicaCount: 1`，覆盖：

- backend / frontend Deployment 与 Service
- migration Job（pre-install / pre-upgrade hook，默认关闭）
- 可选 PVC、Ingress、PDB
- `/livez`、`/readyz` 探针（readiness 会检查数据库连通性与 Alembic schema 是否到 head）

## 安装

```sh
helm install prism ./deploy/helm/prism \
  --namespace prism --create-namespace \
  -f my-values.yaml
```

前端 nginx 把 `/api` 和 `/health` 代理到固定的 `backend:8000`，因此本 chart 的 backend Service
名称固定为 `backend`；**一个 namespace 只放一个 release**。前端 Service 同样固定为 `frontend`。

## 生产建议

1. 使用外部 PostgreSQL / MySQL，把完整 `DATABASE_URL` 放进预先创建的 Secret：

```yaml
secrets:
  existingSecret: prism-secrets
```

```sh
kubectl create secret generic prism-secrets \
  --namespace prism \
  --from-literal=DATABASE_URL='postgresql+psycopg://...'
```

2. 需要跨副本实时事件流时，配置：

```yaml
config:
  runStreamBackend: redis
  redisUrl: redis://redis:6379/0
```

3. 外部数据库场景打开迁移 Job：

```yaml
migrations:
  enabled: true
```

此时 backend Deployment 会自动设置 `SKIP_MIGRATIONS=1`，由 Job 执行一次 `alembic upgrade head`。

4. 使用 SQLite 的单机路径保持 `migrations.enabled: false`，由应用启动时自己迁移；PVC 是
   ReadWriteOnce，默认 Deployment 策略为 `Recreate` 避免两个 Pod 同时写 SQLite。

## 浏览器粘性

`frontend` Service 默认使用 `sessionAffinity: ClientIP`，把同一客户端尽量固定到同一
frontend Pod；如果 Ingress 控制器支持 Cookie 粘性，可在 `ingress.annotations` 里追加
`nginx.ingress.kubernetes.io/affinity: cookie` 等配置。

## 尚未支持

- **多副本**：cron、索引 worker、运行事件流、浏览器会话等仍需要按
  [private-deployment.md](../../../docs/features/operations/private-deployment.md) 的租约/抢占/流式扇出方案改造；
  chart 已提供 `.Values.config.runStreamBackend=redis` 与浏览器 ClientIP 粘性作为运行前提。
- 独立 executor、对象存储、pgvector 内置数据库等，本 chart 暂不包含。
