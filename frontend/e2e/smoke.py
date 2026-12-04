"""用 headless Chromium 真实走一遍前端。

覆盖：登录页 → 建 Agent → 建会话 → 流式发消息 → 各视图 →
窄屏与手机宽度布局，并保存截图。

地址可用环境变量覆盖，方便 CI 或本地换端口：
  E2E_FRONTEND_URL（默认 http://localhost:5173）
  E2E_BACKEND_URL（默认 http://127.0.0.1:8000）
  E2E_USERNAME / E2E_PASSWORD（默认 admin / e2e-password-123，来自 BOOTSTRAP_ADMIN_*）
"""

import os
import sys
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

BASE = os.environ.get("E2E_FRONTEND_URL", "http://localhost:5173")
API_BASE = os.environ.get("E2E_BACKEND_URL", "http://127.0.0.1:8000")
API_KEY = os.environ.get("E2E_API_KEY", "oak_e2e_admin_key_0001")
USERNAME = os.environ.get("E2E_USERNAME", "admin")
PASSWORD = os.environ.get("E2E_PASSWORD", "e2e-password-123")


def launch(p):
    """优先用系统已安装的浏览器，避免下载 Chromium。"""
    for channel in ("msedge", "chrome"):
        try:
            return p.chromium.launch(channel=channel)
        except Exception as exc:  # noqa: BLE001 - 逐个降级
            print(f"[warn] 无法使用 {channel}: {exc}")
    print("[warn] 回退到 Playwright 自带 Chromium")
    return p.chromium.launch()


def open_view(page, label):
    """侧栏菜单项是 role=menuitem。"""
    page.get_by_role("menuitem", name=label).click()


def main() -> int:
    shots = Path(sys.argv[1])
    shots.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        browser = launch(p)
        # 断言用的是中文文案，而 CI 浏览器的 Accept-Language 是 en-US：服务端 i18n
        # 会据此回英文，所有中文选择器都会落空。语境固定成 zh-CN，与用例口径一致。
        page = browser.new_page(locale="zh-CN", viewport={"width": 1280, "height": 900})
        page.goto(BASE, wait_until="networkidle")

        # ---- 1. 登录 ----
        assert page.locator('input[aria-label="用户名"]').count() == 1, "应显示用户名输入框"
        page.screenshot(path=str(shots / "00-gate.png"))
        page.fill('input[aria-label="用户名"]', USERNAME)
        page.fill('input[aria-label="密码"]', PASSWORD)
        page.get_by_role("button", name="登录", exact=True).click()
        page.wait_for_selector(".sidebar", timeout=10000)
        print("[ok] 用户名密码登录")

        # ---- 2. 新建 Agent（走 window.prompt）----
        page.once("dialog", lambda dialog: dialog.accept("demo-agent"))
        page.click(".label button")
        page.wait_for_selector(".agent", timeout=10000)
        print("[ok] 新建 Agent:", page.inner_text(".agent strong"))

        # ---- 3. 新建会话 ----
        page.click("button:has-text('新建会话')")
        page.wait_for_selector(".chat-head", timeout=10000)
        print("[ok] 新建会话:", page.inner_text(".chat-head b"))

        # ---- 4. 流式发消息 ----
        page.fill(".composer textarea", "你好，做个自我介绍")
        page.press(".composer textarea", "Enter")

        # 等到流结束：发送按钮回到「发送 ↑」且已有助手消息
        page.wait_for_function(
            """() => {
                const button = document.querySelector('.composer .composer-send');
                const answer = document.querySelector('.message.assistant p');
                return button && button.textContent.includes('发送')
                    && answer && answer.textContent.length > 5;
            }""",
            timeout=20000,
        )
        answer = page.inner_text(".message.assistant p")
        print("[ok] 流式回答:", answer[:28].replace("\n", " "))
        page.screenshot(path=str(shots / "01-chat.png"))

        # ---- 4b. 会话模式切换 ----
        page.click(".composer-tools .ui-select-trigger")
        page.wait_for_timeout(400)
        active = page.inner_text(".composer-tools .ui-select-value").strip().lower()
        assert active == "plan", f"模式未切换: {active}"
        print("[ok] 会话模式切换到:", active)
        page.screenshot(path=str(shots / "01b-plan-mode.png"))

        # ---- 5. 四个视图 ----
        for label, name in [("工具", "02-tools"), ("运行", "03-runs"), ("组织", "04-org")]:
            open_view(page, label)
            page.wait_for_timeout(800)
            page.screenshot(path=str(shots / f"{name}.png"))
            print(f"[ok] 视图 {label}: 标题 =", page.inner_text("header h1"))

        # ---- 6. 定时任务 ----
        open_view(page, "定时")
        page.wait_for_timeout(500)
        page.get_by_placeholder("cron 表达式，例如 0 9 * * *").fill("0 9 * * *")
        page.click("button:has-text('创建任务')")
        page.wait_for_selector(".ui-table tbody tr", timeout=10000)
        rows = page.locator(".ui-table tbody tr").count()
        print("[ok] 创建定时任务，列表行数:", rows)
        page.screenshot(path=str(shots / "08-cron.png"))
        assert page.inner_text(".ui-table tbody tr >> nth=0").find("0 9 * * *") >= 0

        # ---- 7. HITL：需要审批的工具 ----
        api = httpx.Client(
            base_url=f"{API_BASE}/api/v1",
            headers={"Authorization": f"Bearer {API_KEY}"},
            trust_env=False,
            timeout=20,
        )
        agent_id = api.get("/agents").json()["items"][0]["id"]
        api.post(
            "/tools",
            json={
                "name": "echo",
                "description": "需要人工审批的回显",
                "input_schema": {
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                    "additionalProperties": False,
                },
                "requires_approval": True,
            },
        )
        api.post(
            "/policy-rules",
            json={"agent_id": agent_id, "tool_name": "echo", "effect": "allow"},
        )

        open_view(page, "对话")
        page.wait_for_timeout(300)
        page.fill(".composer textarea", 'CALL:echo {"text":"hi"}')
        page.press(".composer textarea", "Enter")
        page.wait_for_selector(".approval-card", timeout=25000)
        print("[ok] 运行已暂停，出现待审批卡片")
        page.screenshot(path=str(shots / "09-approval.png"))

        page.click("button:has-text('批准并执行')")
        page.wait_for_timeout(2000)
        remaining = page.locator(".approval-card").count()
        print("[ok] 批准后剩余待审批:", remaining)
        assert remaining == 0

        # ---- 8. 长期记忆 ----
        open_view(page, "记忆")
        page.wait_for_timeout(600)
        page.locator(".memory-content").fill("项目统一使用深色主题")
        page.click("button:has-text('保存记忆')")
        page.wait_for_timeout(900)
        rows = page.locator(".ui-table tbody tr").count()
        print("[ok] 记忆条数:", rows)
        assert rows >= 1
        page.screenshot(path=str(shots / "10-memory.png"))

        # ---- 8b. 知识库：建库 → 导入文档 → 检索 ----
        open_view(page, "知识库")
        page.wait_for_timeout(600)
        page.get_by_placeholder("知识库名称，例如 运维手册").fill("运维手册")
        page.click("button:has-text('创建知识库')")
        page.wait_for_selector(".base-item", timeout=10000)
        page.click(".base-item >> nth=0")
        page.wait_for_timeout(500)

        page.get_by_placeholder("文档名称").fill("预算手册")
        page.get_by_placeholder("粘贴纯文本内容，服务端自动切块并向量化").fill(
            "预算管理的第一条原则是先冻结非必要支出。任何超过五万元的采购都需要财务复核。",
        )
        page.click("button:has-text('导入文档')")
        page.wait_for_selector(".ui-table tbody tr", timeout=10000)
        print("[ok] 知识库文档数:", page.locator(".ui-table tbody tr").count())

        # 上传文件导入（解析 .txt）
        upload_file = shots / "upload.txt"
        upload_file.write_text("灾备机房在深圳，所有线上变更必须走灰度发布。", encoding="utf-8")
        page.set_input_files(".upload-row input[type=file]", str(upload_file))
        page.wait_for_timeout(1500)
        print("[ok] 上传后文档数:", page.locator(".ui-table tbody tr").count())
        assert page.locator(".ui-table tbody tr").count() >= 2

        page.fill(".ui-input-search input", "预算超支了怎么办")
        page.click("button:has-text('搜索')")
        page.wait_for_selector(".knowledge-hits .ui-list-item", timeout=10000)
        hit = page.inner_text(".knowledge-hits .ui-list-item")
        print("[ok] 检索命中:", hit.replace("\n", " ")[:40])
        assert "预算" in hit, f"检索结果应包含「预算」：{hit}"
        page.screenshot(path=str(shots / "11-knowledge.png"))

        # ---- 8c. 用量报表 ----
        open_view(page, "用量")
        page.wait_for_timeout(800)
        assert page.locator(".stat").count() >= 1, "用量面板应显示指标卡"
        print("[ok] 用量指标:", page.inner_text(".stat-grid").replace("\n", " "))
        page.screenshot(path=str(shots / "12-usage.png"))

        # ---- 8d. 产物中心 ----
        open_view(page, "产物")
        page.wait_for_timeout(800)
        assert page.inner_text("header h1").strip() == "产物", "应切到产物视图"
        # 列表接口必须调通：不能冒出错误提示
        assert page.locator(".error").count() == 0, page.inner_text(".error span")
        body_text = page.inner_text(".workspace-page")
        # 本机没有 Docker，产物列表为空是正常的：面板要能正常渲染（表头或空态）
        assert ("产物 ID" in body_text) or ("还没有产物" in body_text), body_text[:80]
        print("[ok] 产物视图:", body_text.replace("\n", " ")[:40])
        page.screenshot(path=str(shots / "13-artifacts.png"))

        # ---- 9. 窄屏 / 手机宽度 ----
        open_view(page, "对话")
        page.set_viewport_size({"width": 900, "height": 820})
        page.wait_for_timeout(500)
        page.screenshot(path=str(shots / "05-narrow-900.png"))
        page.get_by_role("button", name="打开导航").click()
        page.wait_for_selector(".ui-drawer", timeout=5000)
        print("[ok] 900px 下导航收进抽屉")
        page.screenshot(path=str(shots / "05b-narrow-drawer.png"))
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)

        page.set_viewport_size({"width": 420, "height": 820})
        page.wait_for_timeout(500)
        page.screenshot(path=str(shots / "06-mobile-420.png"))
        page.get_by_role("button", name="打开导航").click()
        page.wait_for_selector(".ui-drawer", timeout=5000)
        assert page.locator(".ui-drawer .workspace-nav").count() == 1, "抽屉里应有导航"
        print("[ok] 420px 下抽屉内导航可见")
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)

        # 页面不应出现横向滚动（表格改用自身滚动）
        overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
        print("[ok] 横向溢出像素:", overflow)
        assert overflow <= 1, "手机宽度下不应出现整页横向滚动"

        # ---- 7. 错误提示 ----
        page.set_viewport_size({"width": 1280, "height": 900})
        page.wait_for_selector(".sidebar", state="visible", timeout=10000)
        open_view(page, "工具")
        page.wait_for_timeout(400)
        # 故意用一个非法 schema 触发后端 422
        page.fill(".stack input >> nth=0", "bad-tool")
        page.fill(".stack textarea", "{not json}")
        page.click("button:has-text('注册工具')")
        page.wait_for_selector(".error", timeout=5000)
        print("[ok] 错误提示:", page.inner_text(".error span")[:40])
        page.screenshot(path=str(shots / "07-error.png"))

        browser.close()

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
