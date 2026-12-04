"""探测当前 UI：发消息、视图标题、窄屏导航。"""

import os

from playwright.sync_api import sync_playwright

BASE = os.environ.get("E2E_FRONTEND_URL", "http://127.0.0.1:5199")

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(locale="zh-CN", viewport={"width": 1280, "height": 900})
    page.goto(BASE, wait_until="networkidle")
    page.fill('input[aria-label="用户名"]', "admin")
    page.fill('input[aria-label="密码"]', "e2e-password-123")
    page.get_by_role("button", name="登录", exact=True).click()
    page.wait_for_selector(".sidebar", timeout=10000)
    print("login ok")

    page.click("button:has-text('新建会话')")
    page.wait_for_timeout(600)
    print("composer?", page.locator(".composer textarea").count())
    page.fill(".composer textarea", "你好，做个自我介绍")
    page.press(".composer textarea", "Enter")
    try:
        page.wait_for_function(
            """() => {
                const answer = document.querySelector('.message.assistant p, .message.assistant');
                return answer && answer.textContent.length > 3;
            }""",
            timeout=20000,
        )
        print("answer:", repr(page.inner_text(".message.assistant")[:60]))
    except Exception as exc:  # noqa: BLE001
        print("answer wait failed:", str(exc).splitlines()[0])

    print("mode selects:", page.locator(".composer-tools .ctl-select-trigger").count())
    for i in range(page.locator(".ctl-select-trigger").count()):
        print(" select", i, repr(page.locator(".ctl-select-trigger").nth(i).inner_text()[:30]))

    for label in ("知识库", "记忆", "产物", "运行监控"):
        item = page.locator(f".sidebar [role=menuitem]:has-text('{label}'), .sidebar button:has-text('{label}')")
        print("view", label, "count", item.count())
        if item.count():
            item.first.click()
            page.wait_for_timeout(700)
            heads = page.locator("header h1, .workspace-page h1, .chat-head b")
            print("  header:", [h.inner_text()[:20] for h in heads.all()])

    page.set_viewport_size({"width": 420, "height": 820})
    page.wait_for_timeout(500)
    print("nav buttons 420:", [b.get_attribute("aria-label") for b in page.locator("button[aria-label]").all()][:12])
    browser.close()
