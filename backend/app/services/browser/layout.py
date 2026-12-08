"""Fixed CDP inspections on the same target used by octop-browser's DOM refs."""

from app.core.errors import AppError, ErrorCode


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
        result = await send(
            "Runtime.callFunctionOn",
            {
                "objectId": handle,
                "returnByValue": True,
                "functionDeclaration": """function() {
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
