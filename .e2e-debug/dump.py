"""登录后 dump 侧栏与主要按钮，用于修 e2e 选择器。"""

import os

from playwright.sync_api import sync_playwright

BASE = os.environ.get("E2E_FRONTEND_URL", "http://127.0.0.1:5199")
USER = "admin"
PASSWORD = "e2e-password-123"

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(locale="zh-CN", viewport={"width": 1280, "height": 900})
    page.goto(BASE, wait_until="networkidle")
    page.fill('input[aria-label="用户名"]', USER)
    page.fill('input[aria-label="密码"]', PASSWORD)
    page.get_by_role("button", name="登录", exact=True).click()
    page.wait_for_selector(".sidebar", timeout=10000)
    print("LOGIN OK")
    print("--- sidebar buttons ---")
    for el in page.query_selector_all(".sidebar button, .sidebar a, .sidebar [role=menuitem]"):
        print(repr(el.inner_text()), el.get_attribute("class"), el.get_attribute("role"))
    print("--- all visible buttons ---")
    for el in page.query_selector_all("button"):
        if el.is_visible():
            print(repr(el.inner_text()[:40]), el.get_attribute("class"))
    print("--- sidebar html (first 1500) ---")
    print(page.inner_html(".sidebar")[:1500])
    browser.close()
