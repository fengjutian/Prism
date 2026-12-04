"""探测 composer 的输入元素。"""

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
    page.wait_for_timeout(800)
    print("editable:", page.locator("[contenteditable=true]").count())
    for el in page.locator("[contenteditable=true]").all():
        print(" ", el.get_attribute("class"), el.get_attribute("role"), el.get_attribute("aria-label"))
    print("textbox role:", page.locator("[role=textbox]").count())
    print("composer html:", page.inner_html(".composer")[:700])
    browser.close()
