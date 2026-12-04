"""探测聊天与各视图标题、窄屏导航按钮。"""

from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(locale="zh-CN", viewport={"width": 1280, "height": 900})
    page.goto("http://127.0.0.1:5199", wait_until="networkidle")
    page.fill('input[aria-label="用户名"]', "admin")
    page.fill('input[aria-label="密码"]', "e2e-password-123")
    page.get_by_role("button", name="登录", exact=True).click()
    page.wait_for_selector(".sidebar")

    page.click("button:has-text('新建会话')")
    page.wait_for_selector(".cs-message-input__content-editor", timeout=10000)
    editor = page.locator(".cs-message-input__content-editor")
    editor.click()
    editor.fill("你好，做个自我介绍")
    page.keyboard.press("Enter")
    try:
        page.wait_for_function(
            "() => { const a = document.querySelector('.message.assistant');"
            " return a && a.textContent.length > 3; }",
            timeout=20000,
        )
        print("answer:", page.inner_text(".message.assistant")[:60].replace("\n", " "))
    except Exception as exc:  # noqa: BLE001
        print("answer failed:", str(exc).splitlines()[0])

    for label in ("知识库", "记忆", "产物", "运行监控", "组织与权限"):
        item = page.locator(".sidebar [role=menuitem]", has_text=label)
        print("nav", label, "count", item.count(), "text", item.first.inner_text() if item.count() else "")
        if item.count():
            item.first.click()
            page.wait_for_timeout(900)
            heads = page.locator("h1, header h1, .workspace-page h1")
            print("  url:", page.url, "heads:", [h.inner_text()[:24] for h in heads.all()][:4])

    page.set_viewport_size({"width": 420, "height": 820})
    page.wait_for_timeout(600)
    labels = [b.get_attribute("aria-label") for b in page.locator("button[aria-label]").all()]
    print("aria buttons:", [x for x in labels if x])
    print("overflow:", page.evaluate("() => document.documentElement.scrollWidth - window.innerWidth"))
    browser.close()
