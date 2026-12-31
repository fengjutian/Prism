"""Bounded observations of the current document without modifying the page."""

import asyncio
import json
from time import monotonic

from app.core.errors import AppError, ErrorCode

SAMPLE = """(selector => {
    const element = selector ? document.querySelector(selector) : document.documentElement;
    const visible = el => el && el.checkVisibility() && el.getBoundingClientRect().width > 0
        && el.getBoundingClientRect().height > 0;
    const pending = [];
    if (!visible(element)) pending.push('element');
    if (document.readyState === 'loading') pending.push('document');
    if (document.fonts.status !== 'loaded') pending.push('fonts');
    if (Array.prototype.some.call(document.images, img => {
        if (img.complete) return false;
        const r = img.getBoundingClientRect();
        return visible(img) && r.bottom > 0 && r.top < innerHeight
            && r.right > 0 && r.left < innerWidth;
    })) pending.push('images');
    const nodes = [];
    if (document.body) {
        const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_ELEMENT);
        while (nodes.length < 150 && walker.nextNode()) nodes.push(walker.currentNode);
    }
    if (element) nodes.push(element);
    const layout = nodes.map(el => {
        const {x,y,width,height} = el.getBoundingClientRect();
        return [x,y,width,height];
    });
    return {pending, layout, documentStart:performance.timeOrigin};
})"""


async def wait_for_stable(client, selector, timeout_ms):
    start = unchanged = monotonic()
    deadline = start + timeout_ms / 1000
    previous = None
    pending = ["layout"]
    expression = SAMPLE + "(" + json.dumps(selector) + ")"
    while monotonic() < deadline:
        try:
            response = await asyncio.wait_for(
                client.send("Runtime.evaluate", {"expression": expression, "returnByValue": True}),
                deadline - monotonic(),
            )
        except TimeoutError:
            pending = ["observation_timeout"]
            break
        except Exception as exc:
            # Chromium discards the execution context during navigation.
            if not any(
                msg in str(exc)
                for msg in ("Execution context was destroyed", "Cannot find context with specified id")
            ):
                raise
            previous = None
            pending = ["document"]
            await asyncio.sleep(min(0.1, max(0, deadline - monotonic())))
            continue
        if "exceptionDetails" in response:
            raise AppError(ErrorCode.VALIDATION_ERROR, "无法采样页面，请检查 CSS 选择器", status_code=422)
        sample = response["result"]["value"]
        now = monotonic()
        pending = list(sample["pending"])
        if previous != sample:
            previous, unchanged = sample, now
        if now - unchanged < 0.3:
            pending.append("layout")
        if not pending:
            break
        await asyncio.sleep(min(0.1, max(0, deadline - now)))
    return {"stable": not pending, "pending": pending, "elapsed_ms": round((monotonic() - start) * 1000)}
