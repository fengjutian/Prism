# 容器镜像构建 · 验收证据

- 验收结论：暂缓
- 口径：按产品决定，项目以**宿主机本地运行**为标准路径，容器验证不作为当前阻断项；但它是明确的欠账，不是遗漏。

## compose-build-backend · docker compose build backend 能装上 prism-memory 并启动

- 状态：待验证
- 原因：项目决定暂缓容器验证；本机 Docker 引擎不可达，无法在本地补这条证据。
- 前置：可用的 Docker 引擎、`backend/Dockerfile`（已加 `COPY packages/memory` 与 `requirements.txt` 里的 `-e ../packages/memory`）、`docker-compose.yml` 的 backend 服务。
- 复现命令：`docker compose build backend && docker compose up backend`，检查镜像里装上了 `prism-memory` 且服务能起来。
- 影响面：镜像从未实际构建过，`COPY packages/memory` 与 `-e ../packages/memory` 这两处改动只有静态检查覆盖过。
