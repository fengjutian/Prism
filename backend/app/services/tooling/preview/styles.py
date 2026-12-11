"""CSS diagnostics for a disposable local preview tab."""

import re
from secrets import token_hex
from urllib.parse import unquote, urlsplit

from app.services.tooling.workspace.actions import invalid


def trace_style(page, args):
    prop = args["property"].strip()
    if not re.fullmatch(r"(?:--)?[a-zA-Z][\w-]{0,100}", prop):
        raise invalid("请指定一个 CSS 属性名")
    page.set_viewport_size({"width": args.get("width", 1440), "height": args.get("height", 900)})
    selector = args["selector"]
    target = page.locator("css=" + selector).first
    computed = target.evaluate("(el, p) => getComputedStyle(el).getPropertyValue(p)", prop)
    client = page.context.new_cdp_session(page)
    headers = {}
    client.on("CSS.styleSheetAdded", lambda e: headers.update({e["header"]["styleSheetId"]: e["header"]}))
    client.send("DOM.enable")
    client.send("CSS.enable")
    root = client.send("DOM.getDocument")["root"]["nodeId"]
    node = client.send("DOM.querySelector", {"nodeId": root, "selector": selector})["nodeId"]
    matches = client.send("CSS.getMatchedStylesForNode", {"nodeId": node})
    rules = [m["rule"] for m in matches.get("matchedCSSRules", [])]
    marker = "--prism-trace-" + token_hex(8)
    page.evaluate("p => CSS.registerProperty({name:p,syntax:'*',inherits:false})", marker)
    candidates, edits = [], []
    for rule in rules:
        style = rule["style"]
        sheet = style.get("styleSheetId")
        span = style.get("range")
        if not sheet or not span or "cssText" not in style:
            continue
        relevant = [
            d
            for d in style["cssProperties"]
            if d.get("range")
            and not d.get("disabled")
            and d.get("parsedOk", True)
            and (d["name"] == prop or any(v["name"] == prop for v in d.get("longhandProperties", [])))
        ]
        if not relevant:
            continue
        declaration = ([d for d in relevant if d.get("important")] or relevant)[-1]
        header = headers.get(sheet, {})
        candidates.append(
            {
                "selector": rule["selectorList"]["text"],
                "property": declaration["name"],
                "value": declaration["value"],
                "source": unquote(urlsplit(header.get("sourceURL", "")).path),
                "line": declaration["range"]["startLine"] + header.get("startLine", 0) + 1,
                "media": [m["text"] for m in rule.get("media", [])],
            }
        )
        priority = " !important" if declaration.get("important") else ""
        edits.append(
            {
                "styleSheetId": sheet,
                "range": span,
                "text": f"{style['cssText']};{marker}:r{len(candidates)}{priority};",
            }
        )
    # Apply from the bottom so multiline edits cannot shift a later source range.
    for edit in sorted(
        edits, key=lambda e: (e["styleSheetId"], e["range"]["startLine"], e["range"]["startColumn"]), reverse=True
    ):
        client.send("CSS.setStyleTexts", {"edits": [edit]})
    inline = target.evaluate(
        """(el, [prop,marker]) => {
      const value=el.style.getPropertyValue(prop);
      if(value) el.style.setProperty(marker,'inline',el.style.getPropertyPriority(prop));
      return value;
    }""",
        [prop, marker],
    )
    winning = target.evaluate("(el,p) => getComputedStyle(el).getPropertyValue(p).trim()", marker)
    winner = {"source": "style attribute", "property": prop, "value": inline} if winning == "inline" else None
    if re.fullmatch(r"r\d+", winning):
        winner = candidates[int(winning[1:]) - 1]
    return {
        "property": prop,
        "computed": computed,
        "viewport": page.viewport_size,
        "winning_declaration": winner,
        "scope": "direct author declarations",
        "candidates": candidates,
    }, []


def check_responsive(page, _args):
    results, images = [], []
    for width, height in [(390, 844), (768, 1024), (1440, 900)]:
        page.set_viewport_size({"width": width, "height": height})
        page.reload(wait_until="load", timeout=10000)
        result = page.evaluate("""() => {
          const vw=document.documentElement.clientWidth, offenders=[];
          for(const el of document.body.querySelectorAll('*')){
            const r=el.getBoundingClientRect();
            if(r.width && (r.right>vw+1 || r.left < -1)) offenders.push({
              tag:el.localName,id:el.id,classes:el.getAttribute('class'),
              left:Math.round(r.left),right:Math.round(r.right)});
            if(offenders.length>=25) break;
          }
          return {overflow_px:Math.max(0,document.documentElement.scrollWidth-vw),offenders};
        }""")
        results.append({"width": width, "height": height, **result})
        images.append(page.screenshot(timeout=5000))
    return {"viewports": results}, images
