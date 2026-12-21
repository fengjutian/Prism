"""用 headless Chromium 真实走一遍前端的关键路径。

覆盖：登录 → 新建会话 → 发消息并等到回答 → 三个主视图 → 窄屏导航抽屉。
覆盖范围刻意收在「应用还能不能正常用」这一层：更细的审批、知识库导入、
定时任务等场景依赖的界面在改版中挪过位置，等各自的 Playwright 用例补回来，
而不是让整条冒烟长期只测登录页。

地址可用环境变量覆盖，方便 CI 或本地换端口：
  E2E_FRONTEND_URL（默认 http://localhost:5173）
  E2E_BACKEND_URL（默认 http://127.0.0.1:8000）
  E2E_USERNAME / E2E_PASSWORD（默认 admin / e2e-password-123，来自 BOOTSTRAP_ADMIN_*）
"""

import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = os.environ.get("E2E_FRONTEND_URL", "http://localhost:5173")
API_BASE = os.environ.get("E2E_BACKEND_URL", "http://127.0.0.1:8000")
USERNAME = os.environ.get("E2E_USERNAME", "admin")
PASSWORD = os.environ.get("E2E_PASSWORD", "e2e-password-123")

# 视图菜单项 → (页面标题, 截图名)
VIEWS = [
    ("知识库", "知识库", "02-knowledge"),
    ("记忆", "长期记忆", "03-memory"),
    ("产物", "产物", "04-artifacts"),
]


def launch(p):
    """优先用系统已安装的浏览器，避免下载 Chromium。"""
    for channel in ("msedge", "chrome"):
        try:
            return p.chromium.launch(channel=channel)
        except Exception as exc:  # noqa: BLE001 - 逐个降级
            print(f"[warn] 无法使用 {channel}: {exc}")
    print("[warn] 回退到 Playwright 自带 Chromium")
    return p.chromium.launch()


def open_view(page, label: str) -> None:
    """侧栏菜单项是 role=menuitem；窄屏下要先打开导航抽屉。"""
    item = page.locator(".sidebar [role=menuitem]", has_text=label)
    if not item.count():
        page.get_by_role("button", name="打开导航").click()
        item = page.locator(".ui-drawer [role=menuitem]", has_text=label)
    item.first.click()
    page.wait_for_timeout(600)


def main() -> int:
    shots = Path(sys.argv[1])
    shots.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        browser = launch(p)
        # 断言用的是中文文案，而 CI 浏览器的 Accept-Language 是 en-US：服务端 i18n
        # 会据此回英文，所有中文选择器都会落空。语境固定成 zh-CN，与用例口径一致。
        page = browser.new_page(locale="zh-CN", viewport={"width": 1280, "height": 900})
        # 浏览器构建默认走同源 `/api`（交给 Vite/nginx 反代）。冒烟里前端是
        # `python -m http.server` 起的，没有代理，所以进页面前把服务端地址写进
        # localStorage——应用每次请求都读它，不必为了测试重新构建。
        page.add_init_script(
            f'localStorage.setItem("agent-platform.api-base", "{API_BASE}/api/v1");'
        )
        page.goto(BASE, wait_until="networkidle")

        # ---- 1. 登录 ----
        # 使用浏览器登录语义定位输入框，避免把翻译后的可访问性文案当成功能契约。
        # 首屏截图放在断言前，CI 失败时也能保留实际页面状态。
        username_input = page.locator('input[autocomplete="username"]')
        password_input = page.locator('input[autocomplete="current-password"]')
        page.screenshot(path=str(shots / "00-gate.png"))
        username_input.wait_for(timeout=15000)
        password_input.wait_for(timeout=15000)
        username_input.fill(USERNAME)
        password_input.fill(PASSWORD)
        page.get_by_role("button", name="登录", exact=True).click()
        page.wait_for_selector(".sidebar", timeout=15000)
        print("[ok] 用户名密码登录")

        # ---- 2. 新建会话 → 发消息 → 等回答 ----
        # 没有历史会话时聊天区本身就是新建会话草稿，新建按钮只出现在已有会话的工具栏里。
        new_conversation = page.locator("button:has-text('新建会话')")
        if new_conversation.count():
            new_conversation.first.click()
        editor = page.locator(".cs-message-input__content-editor")
        editor.wait_for(timeout=15000)
        editor.click()
        page.keyboard.type("你好，做个自我介绍")
        page.keyboard.press("Enter")
        # 「正在思考…」也是 .chat-message-assistant，但它带 is-live；
        # 等真正落定的那条回答出现。
        page.wait_for_selector(".chat-message-assistant:not(.is-live)", timeout=30000)
        answer = page.inner_text(".chat-message-assistant:not(.is-live)")
        assert len(answer.strip()) > 3, f"回答为空：{answer!r}"
        print("[ok] 流式回答:", answer[:28].replace("\n", " "))
        page.screenshot(path=str(shots / "01-chat.png"))

        # ---- 3. 主视图 ----
        for label, heading, name in VIEWS:
            open_view(page, label)
            text = page.locator("h1").first.inner_text().strip()
            assert heading in text, f"{label} 视图标题异常：{text!r}"
            print(f"[ok] 视图 {label}: 标题 = {text}")
            page.screenshot(path=str(shots / f"{name}.png"))

        # ---- 4. 窄屏：导航收进抽屉 ----
        open_view(page, "对话")
        page.set_viewport_size({"width": 900, "height": 820})
        page.wait_for_timeout(500)
        page.screenshot(path=str(shots / "05-narrow-900.png"))
        page.get_by_role("button", name="打开导航").click()
        page.wait_for_selector(".ui-drawer", timeout=5000)
        assert page.locator(".ui-drawer [role=menuitem]").count() >= 3, "抽屉里应有导航"
        print("[ok] 900px 下导航收进抽屉")
        page.screenshot(path=str(shots / "05b-narrow-drawer.png"))
        page.keyboard.press("Escape")
        page.wait_for_timeout(300)

        page.set_viewport_size({"width": 420, "height": 820})
        page.wait_for_timeout(500)
        page.screenshot(path=str(shots / "06-mobile-420.png"))
        overflow = page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth")
        assert overflow <= 1, f"手机宽度下不应出现整页横向滚动：{overflow}px"
        print("[ok] 420px 无横向溢出")

        browser.close()

    print("\n全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
