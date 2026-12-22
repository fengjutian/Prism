"""Render the Agent's live preview in a disposable, preview-only Chromium context."""

import hashlib
import tempfile
from functools import partial
from importlib import import_module
from pathlib import Path
from urllib.parse import urlsplit

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.services.artifacts.service import CollectedArtifact
from app.services.tooling.workspace.actions import SMOKE, invalid

_load_sync_api = partial(import_module, "playwright.sync_api")



def inspect_preview(url, steps=None, *, inspection=None, arguments=None):
    Error = _load_sync_api().Error
    sync_playwright = _load_sync_api().sync_playwright

    origin = urlsplit(url)
    report = {"entry_http_status": None, "page_errors": [], "failed_requests": [], "steps": []}

    def append(key, value):
        if len(report[key]) < 40:
            report[key].append(value)

    def restrict(route):
        dest = urlsplit(route.request.url)
        if (dest.scheme, dest.netloc) == (origin.scheme, origin.netloc) and route.request.method in {
            "GET",
            "HEAD",
        }:
            route.continue_()
        else:
            route.abort("blockedbyclient")

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=settings.browser_chrome_bin or None)
            context = browser.new_context(service_workers="block", accept_downloads=False)
            context.route("**/*", restrict)
            context.route_web_socket("**/*", lambda socket: socket.close())
            page = context.new_page()
            page.set_default_timeout(2500)
            page.on("pageerror", lambda error: append("page_errors", str(error)[:1000]))
            page.on(
                "requestfailed",
                lambda req: append("failed_requests", {"url": req.url[:1000], "reason": req.failure}),
            )
            page.on(
                "response",
                lambda resp: append("failed_requests", {"url": resp.url[:1000], "status": resp.status})
                if resp.status >= 400
                else None,
            )
            response = page.goto(url, wait_until="load", timeout=10000)
            report["entry_http_status"] = response.status if response else None
            if inspection is not None:
                return inspection(page, arguments or {})
            for index, step in enumerate(steps or [], start=1):
                action = step["action"]
                item = {"step": index, "action": action, "selector": step["selector"]}
                report["steps"].append(item)
                target = page.locator("css=" + step["selector"])
                try:
                    if action == "fill":
                        if "value" not in step:
                            raise invalid("填写步骤需要 value")
                        target.fill(step["value"])
                    elif action == "click":
                        target.click()
                    elif action == "visible":
                        target.wait_for(state="visible")
                    else:
                        raise invalid("未知验收动作")
                    item["passed"] = True
                except Error as exc:
                    item.update(passed=False, error=str(exc)[:1000])
                    break
            report["visible_elements"] = page.locator("body *:visible").count()
            report["ok"] = (
                report["entry_http_status"] == 200
                and report["visible_elements"] > 0
                and not report["page_errors"]
                and not report["failed_requests"]
                and all(item["passed"] for item in report["steps"])
            )
            screenshot = page.screenshot(timeout=5000) if steps else None
            return report, screenshot
    except Error as exc:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED, f"预览浏览器检查失败：{str(exc)[:800]}", status_code=422
        ) from exc


def save_evidence(data, store, invocation_id, run_id, *, tool=SMOKE, filename="smoke-test.png"):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / filename
        path.write_bytes(data)
        rows = store.persist(
            invocation_id=invocation_id,
            run_id=run_id,
            tool_name=tool,
            artifacts=[
                CollectedArtifact(
                    relative_path=path.name, source=path, size=len(data), sha256=hashlib.sha256(data).hexdigest()
                )
            ],
        )
        return rows[0].id if rows else None
