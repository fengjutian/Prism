"""Read-only checks against the active preview snapshot."""

from html.parser import HTMLParser
from time import monotonic
from urllib.parse import unquote, urldefrag, urlsplit

from playwright.sync_api import Error, expect

from app.services.tooling.workspace.actions import invalid


def check_accessibility(page, args):
    if bool(args.get("opener")) != bool(args.get("dialog")):
        raise invalid("弹窗检查需要同时指定 opener 和 dialog")
    unnamed = page.get_by_role("button", name="", exact=True)
    report = {
        "unnamed_button_count": unnamed.count(),
        "unnamed_buttons": unnamed.evaluate_all("""els => els.slice(0,30).map(el =>
                  ({tag:el.localName,id:el.id,classes:el.getAttribute('class')}))"""),
    }
    order = []
    for _ in range(12):
        page.keyboard.press("Tab")
        focus = page.evaluate("""() => {
            const el = document.activeElement;
            return {tag:el.localName,id:el.id,index:Array.from(document.querySelectorAll('*')).indexOf(el)};
        }""")
        if focus in order:
            break
        order.append(focus)
    report["tab_order_sample"] = order
    if args.get("dialog"):
        opener = page.locator("css=" + args["opener"])
        dialog = page.locator("css=" + args["dialog"])
        checks = {}
        report["dialog"] = checks
        try:
            opener.click()
            dialog.wait_for(state="visible")
            checks["opened"] = True
            page.keyboard.press("Tab")
            checks["tab_inside"] = dialog.evaluate("el => el.contains(document.activeElement)")
            page.keyboard.press("Escape")
            dialog.wait_for(state="hidden")
            checks["escape_closed"] = True
            checks["focus_returned"] = opener.evaluate("el => el === document.activeElement")
        except Error as exc:
            checks["error"] = str(exc)[:600]
    return report, []


def compare_interaction(page, args):
    results = []
    for index, step in enumerate(args["steps"], start=1):
        action, state = step["action"], step["state"]
        row = {"step": index, "action": action, "selector": step["selector"], "expected": state}
        results.append(row)
        try:
            if action == "click":
                if not step.get("target"):
                    raise ValueError("点击步骤需要 target 选择器")
                page.locator("css=" + step["target"]).click(timeout=1800)
            elif action == "escape":
                page.keyboard.press("Escape")
            target = page.locator("css=" + step["selector"])
            check = expect(target)
            assertion = {
                "visible": check.to_be_visible,
                "hidden": check.to_be_hidden,
                "focused": check.to_be_focused,
            }
            assertion[state](timeout=1800)
            row["matched"] = True
        except (AssertionError, Error, ValueError) as exc:
            row.update(matched=False, detail=str(exc)[:800])
            break
    return {"matched": all(row["matched"] for row in results), "steps": results}, []


def compare_layout(page, args):
    reference = args["reference"]
    page.set_viewport_size(reference["viewport"])
    if "scroll" in reference:
        page.evaluate("p => window.scrollTo({left:p.x,top:p.y,behavior:'instant'})", reference["scroll"])
    actual = page.locator("css=" + args["selector"]).first.evaluate(
        """(el, keys) => {
        const {x,y,width,height} = el.getBoundingClientRect();
        const css = getComputedStyle(el);
        return {x,y,width,height,styles:Object.fromEntries(keys.map(k => [k,css[k] ?? null]))};
    }""",
        list(reference.get("styles", {})),
    )
    changes = {
        key: {"expected": value, "actual": actual["styles"][key]}
        for key, value in reference.get("styles", {}).items()
        if actual["styles"][key] != value
    }
    delta = {k: actual[k] - reference[k] for k in ("x", "y", "width", "height")}
    return {
        "selector": args["selector"],
        "viewport": page.viewport_size,
        "matched": not changes and not any(delta.values()) and page.viewport_size == reference["viewport"],
        "delta_px": delta,
        "style_changes": changes,
    }, []


class AnchorParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.anchors = set()

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key == "id" or (tag == "a" and key == "name"):
                self.anchors.add(value)


def verify_links(page, args):
    source = page.url
    targets = page.evaluate("""() => {
        const urls = new Set();
        for (const el of document.querySelectorAll(
            'a[href],area[href],link[href],script[src],img[src],source[src],video[src],audio[src]'
        )) {
            let url;
            try { url = new URL(el.getAttribute('href') ?? el.getAttribute('src'), document.baseURI); }
            catch { continue; }
            if (url.origin === location.origin && ['http:', 'https:'].includes(url.protocol)) urls.add(url.href);
            if (urls.size > 100) break;
        }
        return [...urls];
    }""")
    failures, cache = [], {}
    checked = 0
    deadline = monotonic() + 12
    for target in targets[:100]:
        if monotonic() >= deadline:
            break
        url, fragment = urldefrag(target)
        if urlsplit(url)[:2] != urlsplit(args["entry_url"])[:2]:
            continue
        if url not in cache:
            response = None
            anchors = None
            try:
                response = page.request.get(url, timeout=1500, max_redirects=0)
                problem = None if response.ok else f"HTTP {response.status}"
                if response.ok and "text/html" in response.headers.get("content-type", ""):
                    parser = AnchorParser()
                    parser.feed(response.text())
                    anchors = parser.anchors
            except Error as exc:
                problem = str(exc).splitlines()[0][:240]
            finally:
                if response:
                    response.dispose()
            cache[url] = problem, anchors
        problem, anchors = cache[url]
        if not problem and fragment and anchors is not None and unquote(fragment) not in anchors:
            problem = "未找到目标锚点"
        if problem:
            failures.append({"target": target, "reason": problem})
        checked += 1
    return {"source": source, "checked": checked, "truncated": checked < len(targets), "failures": failures}, []
