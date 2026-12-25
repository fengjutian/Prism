FROM python:3.12-slim
WORKDIR /app
# 构建上下文是**仓库根**：独立包都在 packages/ 下，必须和 requirements 一起进来。
# requirements.txt 里的 `-e ../packages/<name>` 相对 /app 解析，正好是 /packages/<name>。
COPY packages/harness /packages/harness
COPY packages/gateway /packages/gateway
COPY packages/memory /packages/memory
COPY packages/workflow-dsl /packages/workflow-dsl
COPY packages/sqlite-write-queue /packages/sqlite-write-queue
COPY packages/prism-tools /packages/prism-tools
COPY backend/requirements.txt ./
COPY backend/requirements/ ./requirements/
RUN pip install --no-cache-dir -r requirements.txt
# 启动时会执行 Alembic 迁移，因此迁移脚本与配置必须进镜像。
COPY backend/alembic.ini ./
COPY backend/alembic ./alembic
COPY backend/app ./app
# 插件目录与市场目录要进镜像：代码里 `plugin_root()` / `market_root()` 在未配置
# PLUGIN_DIR / PLUGIN_MARKET_DIR 时分别落到 /app/plugins、/app/market/plugins。
# 不拷的话容器里既没有示例插件、也没有内置供给，界面上的插件页永远是空的。
COPY backend/plugins ./plugins
COPY backend/market ./market
EXPOSE 8000
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000"]
