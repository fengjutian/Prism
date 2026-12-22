"""Capture observations while the caller holds the browser profile's action guard."""

import json
from functools import partial
from importlib import import_module

from app.services.tooling.preview.checks import save_evidence

_load_tools = partial(import_module, "app.services.browser.tools")


NETWORK = """(() => {
  const rows = performance.getEntriesByType('resource');
  const groups = {};
  const resources = rows.slice(-200).map(r => {
    const u = new URL(r.name, location.href);
    const path = u.pathname.toLowerCase();
    const type = /\.(woff2?|ttf|otf)$/.test(path) ? 'font' :
      /\.css$/.test(path) ? 'stylesheet' : /\.(js|mjs)$/.test(path) ? 'script' :
      /\.(png|jpe?g|webp|gif|svg|avif|ico)$/.test(path) ? 'image' : r.initiatorType;
    groups[type] = (groups[type] || 0) + 1;
    return {type, url: ['http:', 'https:'].includes(u.protocol) ?
      (u.origin + u.pathname).slice(0,1000) : u.protocol,
      http_status:r.responseStatus || null, duration_ms:Math.round(r.duration)};
  });
  return {total:rows.length, truncated:rows.length>resources.length, groups, resources};
})()"""


async def observe(session, profile, name, store, invocation_id, run_id):
    _after_action = _load_tools()._after_action
    _payload = _load_tools()._payload
    _persist_screenshot = _load_tools()._persist_screenshot

    await _after_action(session, profile, name)
    client = session._internal.client
    expression = (
        NETWORK
        if name.endswith("network_summary")
        else ("({url:location.href,width:innerWidth,height:innerHeight})")
    )
    response = await client.send("Runtime.evaluate", {"expression": expression, "returnByValue": True})
    content = response["result"]["value"]
    if name.endswith("network_summary"):
        return {"success": True, "content": content}
    tree = _payload(await session.dom_tree(level="interactive"))
    if not tree["success"]:
        return tree
    shot = await session.screenshot()
    if not shot.success:
        return _payload(shot)
    await _after_action(session, profile, name)
    artifacts = await _persist_screenshot(shot, artifact_store=store, invocation_id=invocation_id, run_id=run_id)
    content.update(
        dom=tree["content"], screenshot_artifact_id=artifacts[0].get("artifact_id") if artifacts else None
    )
    if store and invocation_id and run_id:
        key = save_evidence(
            json.dumps(content, ensure_ascii=False).encode(),
            store,
            invocation_id,
            run_id,
            tool=name,
            filename="page-state.json",
        )
        artifacts.append({"artifact_id": key, "path": "page-state.json"})
    return {"success": True, "content": content, "artifacts": artifacts}
