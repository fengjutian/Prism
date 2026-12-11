"""Fixed CDP inspections on the same target used by octop-browser's DOM refs."""

from app.core.errors import AppError, ErrorCode

EXPLAIN_CLICK = """function() {
    const doc = this.ownerDocument;
    const rect = this.getBoundingClientRect();
    const left = Math.max(0, rect.left), right = Math.min(doc.documentElement.clientWidth, rect.right);
    const top = Math.max(0, rect.top), bottom = Math.min(doc.documentElement.clientHeight, rect.bottom);
    const point = right > left && bottom > top ? {x:(left+right)/2, y:(top+bottom)/2} : null;
    let hit = point && doc.elementFromPoint(point.x, point.y);
    while (hit?.shadowRoot) {
        const child = hit.shadowRoot.elementFromPoint(point.x, point.y);
        if (!child || child === hit) break;
        hit = child;
    }
    let matched = false;
    for (let node = hit; node; node = node.assignedSlot || node.parentElement || node.getRootNode().host) {
        if (node === this) { matched = true; break; }
    }
    const describe = el => el && ({tag:el.localName, id:el.id.slice(0,120),
        classes:(el.getAttribute('class') || '').slice(0,200)});
    const disabled = this.matches(':disabled') || !!this.closest('button:disabled');
    const reason = !rect.width || !rect.height ? 'no_layout_box' : !point ? 'outside_viewport' :
        disabled ? 'disabled' : this.closest('[inert]') ? 'inert' :
        getComputedStyle(this).visibility !== 'visible' ? 'hidden' :
        matched ? 'target_hit' : getComputedStyle(this).pointerEvents === 'none' ? 'pointer_events_none' :
        hit ? 'other_element_hit' : 'no_hit';
    return {reason, point, target:describe(this), hit:describe(hit), disabled,
        aria_disabled:this.closest('[aria-disabled]')?.getAttribute('aria-disabled') === 'true',
        scope:'document', matches_target:matched};
}"""


async def measure(session, name, arguments):
    target = session._internal
    send = target.client.send
    if name == "browser.set_viewport":
        await send("Emulation.setDeviceMetricsOverride", {**arguments, "mobile": False, "deviceScaleFactor": 1})
        metrics = await send("Page.getLayoutMetrics")
        viewport = metrics["cssLayoutViewport"]
        return {"width": viewport["clientWidth"], "height": viewport["clientHeight"]}
    entry = target.ref_cache.lookup_entry(arguments["ref"])
    if entry is None:
        raise AppError(ErrorCode.VALIDATION_ERROR, "元素引用已失效，请重新读取 DOM 树", status_code=422)
    node = {"backendNodeId": entry.backend_node_id} if entry.backend_node_id else {"nodeId": entry.node_id}
    handle = (await send("DOM.resolveNode", node))["object"]["objectId"]
    try:
        if name == "browser.inspect_assets":
            await send("DOM.enable")
            await send("CSS.enable")
            await send("DOM.getDocument")
            node_id = (await send("DOM.requestNode", {"objectId": handle}))["nodeId"]
            fonts = await send("CSS.getPlatformFontsForNode", {"nodeId": node_id})
            result = await send(
                "Runtime.callFunctionOn",
                {
                    "objectId": handle,
                    "returnByValue": True,
                    "functionDeclaration": """function() {
                    const rect = this.getBoundingClientRect();
                    const image = this.localName === 'img';
                    return {tag:this.localName, current_src:image ? this.currentSrc.slice(0,2048) : null,
                        natural_width:image ? this.naturalWidth : null,
                        natural_height:image ? this.naturalHeight : null,
                        rendered_width:rect.width, rendered_height:rect.height};
                }""",
                },
            )
            return {**result["result"]["value"], "fonts": fonts["fonts"]}
        result = await send(
            "Runtime.callFunctionOn",
            {
                "objectId": handle,
                "returnByValue": True,
                "functionDeclaration": EXPLAIN_CLICK
                if name == "browser.explain_click"
                else """function() {
              const rect = this.getBoundingClientRect(), css = getComputedStyle(this);
              const styles = {};
              for (const key of ['color','backgroundColor','fontFamily','fontSize','fontWeight',
                                 'lineHeight','margin','padding','display','gap','borderRadius'])
                styles[key] = css[key];
              return {x:rect.x,y:rect.y,width:rect.width,height:rect.height,styles,
                      viewport:{width:innerWidth,height:innerHeight}, scroll:{x:scrollX,y:scrollY}};
            }""",
            },
        )
        if "exceptionDetails" in result:
            raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, "无法读取元素布局", status_code=422)
        return result["result"]["value"]
    finally:
        await send("Runtime.releaseObject", {"objectId": handle})
