FROM python:3.12-slim
WORKDIR /app
# 构建上下文是**仓库根**：网关是独立包，必须和 requirements 一起进来。
# requirements.txt 里的 `-e ../gateway` 相对 /app 解析，正好是 /gateway。
COPY gateway /gateway
COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
# 启动时会执行 Alembic 迁移，因此迁移脚本与配置必须进镜像。
COPY backend/alembic.ini ./
COPY backend/alembic ./alembic
COPY backend/app ./app
EXPOSE 8000
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000"]
