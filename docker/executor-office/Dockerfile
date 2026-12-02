# 隔离执行器的 Office 能力镜像。
#
# 内置技能 office-documents 依赖这个镜像：
#   python-docx / openpyxl / python-pptx  读写 Word / Excel / PowerPoint
#   LibreOffice（soffice）+ Poppler        把文档渲染成页面图片做预览
#
# 构建（**仓库根目录**作为构建上下文）：
#   docker build -f docker/executor-office/Dockerfile -t open-agent-os/executor-office:1 .
#
# 启用（backend/.env）：
#   EXECUTOR_OFFICE_IMAGE=open-agent-os/executor-office:1
#   EXECUTOR_TIMEOUT_SECONDS=300
#
# 体积提示：装完 LibreOffice 未压缩约 600 MB。用不到这套能力就别构建、也别配这个镜像。
FROM python:3.12-slim

# HOME 指向 /tmp：执行器把根文件系统挂成只读，只留 /tmp 与 /workspace 可写，
# 而 LibreOffice 启动时会在 HOME 下写用户配置。
ENV HOME=/tmp \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

# 渲染器：只装 writer/calc/impress 三个组件，不装完整套件。
# fonts-noto-cjk 是中文文档能正常渲染的前提。
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libreoffice-writer \
        libreoffice-calc \
        libreoffice-impress \
        poppler-utils \
        fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/*

# Office 文件读写。
RUN pip install --no-cache-dir \
        python-docx==1.2.0 \
        openpyxl==3.1.5 \
        python-pptx==1.0.2

# 预览脚本：路径与内置技能正文里引用的完全一致，改一处要同时改两处。
COPY backend/app/builtin_skills/office-documents/scripts/render.py /opt/oaos/office-documents/render.py

RUN chmod 0755 /opt/oaos/office-documents/render.py
