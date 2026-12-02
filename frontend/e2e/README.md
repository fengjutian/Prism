# 前端浏览器冒烟测试

用 Playwright 驱动 headless 浏览器，真实走一遍界面：用户名密码登录 → 新建 Agent →
新建会话 → 流式发消息 → 各视图（工具 / 运行 / 组织 / 定时 / 审批 / 记忆 / 知识库 /
用量 / 产物）→ 窄屏与手机宽度布局 → 错误提示，并保存截图。

## 前置

```bash
pip install playwright httpx
# 优先使用系统已安装的 Edge / Chrome；没有才需要下载 Chromium：
python -m playwright install chromium
```

脚本按 `msedge` → `chrome` → 自带 Chromium 的顺序尝试，所以 Windows 上通常不用下载。

## 运行

需要两个进程：

```bash
# 1. 后端（8000）
cd backend
DATABASE_URL=sqlite:///./e2e.db \
MODEL_PROVIDER=mock \
CORS_ORIGINS=http://localhost:5173 \
BOOTSTRAP_ADMIN_API_KEY=oak_e2e_admin_key_0001 \
BOOTSTRAP_ADMIN_USERNAME=admin \
BOOTSTRAP_ADMIN_PASSWORD=e2e-password-123 \
python -m uvicorn app.main:app --port 8000

# 2. 构建产物（5173）
cd frontend
npm run build
python -m http.server 5173 --directory dist
```

然后：

```bash
cd frontend
python e2e/smoke.py /tmp/e2e-shots
```

全部断言通过时会打印 `全部通过`，截图写到指定目录。

换端口时用环境变量覆盖（默认值即上面的地址）：

```bash
E2E_FRONTEND_URL=http://localhost:5175 \
E2E_BACKEND_URL=http://127.0.0.1:8000 \
E2E_API_KEY=oak_e2e_admin_key_0001 \
python e2e/smoke.py /tmp/e2e-shots
```

CI 会在独立的 `e2e` job 里重复这套流程（起 mock 后端 + 静态服务 + Playwright Chromium），
并把截图上传为 `e2e-screenshots` 产物。

## 覆盖的断言

- 未认证时显示登录页；用 BOOTSTRAP_ADMIN_* 账号密码登录
- 新建 Agent（`window.prompt`，由 Playwright 接管对话框）与会话
- 发送消息、等待流式结束并拿到回答；切换 ask/plan/craft 模式
- 工具 / 运行 / 组织视图标题正确
- 定时任务可创建；工具审批出现待办卡片、批准后清零
- 记忆写入、知识库建库 + 导入文档 + 上传文件 + 检索命中
- 用量指标卡、产物视图空态
- 900px 与 420px 下侧栏收进抽屉；整页无横向溢出
- 非法 JSON schema 触发错误提示
