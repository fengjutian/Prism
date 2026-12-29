# 隔离执行器的 Office 能力镜像。
#
# 内置技能 office-documents 依赖这个镜像：
#   python-docx / openpyxl / python-pptx  读写 Word / Excel / PowerPoint
#   LibreOffice（soffice）+ Poppler        把文档渲染成页面图片做预览
#
# 构建（**仓库根目录**作为构建上下文）：
#   docker build -f docker/executor-office/Dockerfile -t prism/executor-office:1 .
#
# 启用（backend/.env）：
#   EXECUTOR_OFFICE_IMAGE=prism/executor-office:1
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
        python-pptx==1.0.2 \
        pypdfium2==4.30.0

# 图表：**可选**能力（matplotlib 装完约 +120 MB，默认不装）。
# 开启方式：docker build --build-arg CHARTS=on
# 装好后可用：python3 /opt/oaos/charts/render_chart.py --check
ARG CHARTS=off
RUN if [ "$CHARTS" = "on" ]; then \
      pip install --no-cache-dir "matplotlib==3.10.0" \
      && apt-get update \
      && apt-get install -y --no-install-recommends graphviz \
      && rm -rf /var/lib/apt/lists/*; \
    fi
COPY docker/executor-office/charts/render_chart.py /opt/oaos/charts/render_chart.py
RUN chmod 0755 /opt/oaos/charts/render_chart.py
COPY docker/executor-office/charts/render_diagram.py /opt/oaos/charts/render_diagram.py
RUN chmod 0755 /opt/oaos/charts/render_diagram.py
COPY docker/executor-office/charts/add_chart_slide.py /opt/oaos/charts/add_chart_slide.py
RUN chmod 0755 /opt/oaos/charts/add_chart_slide.py
COPY docker/executor-office/charts/add_picture_slide.py /opt/oaos/charts/add_picture_slide.py
RUN chmod 0755 /opt/oaos/charts/add_picture_slide.py

# 证据表渲染：调研交付的 xlsx 由固定 schema 生成，列名/状态/超链接不随模型漂移。
COPY docker/executor-office/evidence/render_evidence.py /opt/oaos/evidence/render_evidence.py
RUN chmod 0755 /opt/oaos/evidence/render_evidence.py
COPY docker/executor-office/evidence/render_research_bundle.py /opt/oaos/evidence/render_research_bundle.py
RUN chmod 0755 /opt/oaos/evidence/render_research_bundle.py

# 模板：**构建时生成**，仓库里不存二进制（模板是代码，改了要能评审）。
# 产物：/opt/oaos/templates/docx/{report,proposal,weekly,minutes}.docx
#       /opt/oaos/templates/pptx/corp-16x9.pptx
# 路径与 backend/app/services/tooling/office/shared/templates.py 的常量一致，测试会断言。
COPY docker/executor-office/templates/build_templates.py /opt/oaos/office-templates/build_templates.py
RUN python3 /opt/oaos/office-templates/build_templates.py --out /opt/oaos/templates
COPY docker/executor-office/templates/inspect_deck.py /opt/oaos/office-templates/inspect_deck.py
COPY docker/executor-office/templates/design_deck.py /opt/oaos/office-templates/design_deck.py
RUN chmod 0755 /opt/oaos/office-templates/inspect_deck.py

# 预览脚本：路径与内置技能正文里引用的完全一致，改一处要同时改两处。
COPY backend/app/builtin_skills/office-documents/scripts/render.py /opt/oaos/office-documents/render.py

RUN chmod 0755 /opt/oaos/office-documents/render.py
