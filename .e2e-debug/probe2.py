"""探测新建会话后的 DOM。"""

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
    page.click("button:has-text('新建会话')")
    page.wait_for_timeout(900)
    print("url:", page.url)
    print("dialogs:", page.locator("[role=dialog]").count())
    print("textarea count:", page.locator("textarea").count())
    for i in range(page.locator("textarea").count()):
        el = page.locator("textarea").nth(i)
        print(" textarea", i, el.get_attribute("class"), el.get_attribute("placeholder"))
    print("composer classes:", set(
        el.get_attribute("class") for el in page.locator("[class*=composer]").all()
    ))
    print("buttons:", [b.inner_text()[:12] for b in page.locator("button").all() if b.is_visible()][:20])
    print("body head:", page.inner_text("body")[:300].replace("\n", " | "))
    browser.close()
