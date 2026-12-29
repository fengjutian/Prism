"""Compare authorized static page snapshots, with no outbound requests or page scripts."""

import base64
import io
import json
import mimetypes
import re
import threading
from collections import Counter
from functools import partial
from importlib import import_module
from pathlib import PurePosixPath
from urllib.parse import quote, unquote, urlsplit

from PIL import Image, ImageChops, ImageDraw, ImageOps

from prism_tools.engines.local import local_visual, local_zip
from prism_tools.engines.shared.support import AppError, ErrorCode

from . import bundle
from .browser_script import _SCRIPT

_playwright = partial(import_module, "playwright.sync_api")
_slots = threading.BoundedSemaphore(2)
SIZES = [{"width": 390, "height": 844}, {"width": 768, "height": 1024}, {"width": 1440, "height": 900}]
_ORIGIN = "https://prism.invalid"
_POLICY = (
    "default-src 'none'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
    "font-src 'self' data:; script-src 'none'; frame-src 'none'; object-src 'none'; base-uri 'none'"
)
_HTML = {".html", ".htm"}
_PICS = {".jpg", ".jpeg", ".webp", ".png"}
_METRICS = r"""() => {
 const items=[],seen=new Map();
 const root=document.documentElement;
 const path=el=>{
   let parts=[];
   for(let n=el;n&&n!==document.body&&parts.length<8;n=n.parentElement){
     if(n.id){parts.unshift('#'+CSS.escape(n.id));break;}
     let index=1;
     for(let p=n.previousElementSibling;p;p=p.previousElementSibling)if(p.localName===n.localName)index++;
     parts.unshift(n.localName+':nth-of-type('+index+')');
   }
   return parts.join(' > ').slice(-300)
 };
 for(const el of document.querySelectorAll('body *')){
   if(items.length>=250)break;
   const r=el.getBoundingClientRect(), s=getComputedStyle(el);
   if(!r.width||!r.height||r.bottom<=0||r.top>=innerHeight||s.visibility==='hidden'||s.opacity==='0')continue;
   const key=path(el),i=seen.get(key)||0;
   seen.set(key,i+1);
   const style={};
   for(const prop of ['color','backgroundColor','fontSize','fontFamily','fontWeight',
                      'lineHeight','borderRadius','padding','gap','display']){
      style[prop]=s[prop].slice(0,100);
   }
   items.push({key:i?key+' ['+i+']':key,rect:[r.x,r.y,r.width,r.height].map(Math.round),style});
 }
 const meta=name=>document.querySelector('meta[name="'+name+'" i]')?.content.trim();
 const seo={
   missing_title:!document.title.trim(),
   missing_description:!meta('description'),
   missing_viewport:!meta('viewport'),
   missing_h1:!Array.from(document.querySelectorAll('h1')).some(e=>e.textContent.trim())
 };
 const accessibility={
   missing_language:!root.lang.trim(),
   images_without_alt:document.querySelectorAll('img:not([alt]):not([role="presentation"]):not([role="none"])').length,
   unlabeled_controls:Array.from(document.querySelectorAll('select,textarea,input:not([type=hidden]):not([type=submit]):not([type=reset]):not([type=button]):not([type=image])'))
     .filter(e=>!e.labels?.length&&!e.getAttribute('aria-label')?.trim()&&!e.getAttribute('aria-labelledby')?.trim()).length
 };
 return {items,seo,accessibility,scroll_width:root.scrollWidth,scroll_height:root.scrollHeight,
 overflow:Math.max(0,root.scrollWidth-innerWidth),
 broken_images:Array.from(document.images).filter(e=>!e.naturalWidth).length};
}"""


def _png(pic):
    buf = io.BytesIO()
    pic.save(buf, "PNG")
    return buf.getvalue()


def _source(path, grant):
    if PurePosixPath(path).suffix.lower() in _PICS:
        pics, _ = local_visual._pictures([grant(path)])
        return pics[0].convert("RGB")
    if PurePosixPath(path).suffix.lower() not in _HTML:
        raise ValueError
    manifest = bundle.bundle(path, grant)
    files = {}
    remaining = 32 * 1024**2
    for name in manifest["files"]:
        if PurePosixPath(name).suffix.lower() not in _HTML | _PICS | {
            ".css",
            ".gif",
            ".svg",
            ".ico",
            ".avif",
            ".woff",
            ".woff2",
            ".otf",
            ".ttf",
        }:
            continue
        raw = grant(name)
        remaining -= len(raw)
        if remaining < 0:
            raise ValueError
        files[name] = raw
    return path, files


def _capture(browser, src, viewport, audit=None):
    if isinstance(src, Image.Image):
        if src.size != (viewport["width"], viewport["height"]):
            raise AppError(ErrorCode.VALIDATION_ERROR, "参考截图尺寸必须与比较视口一致。", status_code=422)
        return src, None
    entry, files = src
    missing = set()
    ctx = browser.new_context(
        viewport=viewport,
        device_scale_factor=1,
        java_script_enabled=False,
        accept_downloads=False,
        service_workers="block",
        reduced_motion="reduce",
        locale="zh-CN",
    )

    def route(request):
        url = urlsplit(request.request.url)
        key = unquote(url.path[1:])
        if (
            url.scheme != "https"
            or url.netloc != "prism.invalid"
            or key not in files
            or request.request.method != "GET"
        ):
            missing.add(key[:160] if url.netloc == "prism.invalid" else "[external]")
            request.abort()
            return
        mime = mimetypes.guess_type(key)[0] or "application/octet-stream"
        if PurePosixPath(key).suffix.lower() in _HTML:
            mime = "text/html; charset=utf-8"
        request.fulfill(body=files[key], content_type=mime, headers={"Content-Security-Policy": _POLICY})

    try:
        ctx.route("**/*", route)
        page = ctx.new_page()
        page.set_default_timeout(4000)
        page.goto(_ORIGIN + "/" + quote(entry, safe="/"), wait_until="load")
        page.evaluate("""() => {
          const style=document.createElement('style');
          style.textContent='*,*::before,*::after{transition:none!important;animation:none!important}';
          document.head.append(style);
          document.body.getBoundingClientRect();
        }""")
        for _ in range(20):
            if page.evaluate("document.fonts.status") == "loaded":
                break
            page.wait_for_timeout(50)
        if audit:
            if audit == "tabs":
                return {"items": [{"host": "prism.invalid", "active": True}]}
            items = page.evaluate((_SCRIPT % json.dumps(audit)).strip().rstrip(";"))
            if len(json.dumps(items, ensure_ascii=False)) > 64000:
                raise ValueError
            return {"items": items}
        facts = page.evaluate(_METRICS)
        facts["missing"] = sorted(missing)[:20]
        pic = base64.b64decode(ctx.new_cdp_session(page).send("Page.captureScreenshot", {"format": "png"})["data"])
        return Image.open(io.BytesIO(pic)).convert("RGB"), facts
    finally:
        ctx.close()


def _tokens(facts):
    result = [":root {"]
    for key in ("color", "backgroundColor", "fontSize", "fontWeight", "borderRadius", "gap", "padding"):
        values = Counter(item["style"][key] for item in facts["items"])
        for i, (value, _) in enumerate(values.most_common(8), 1):
            if re.fullmatch(r"[\w(),.% /-]+", value) and "url" not in value.lower():
                result.append(f"  --{key}-{i}: {value};")
    return "css", ("\n".join(result + ["}"]) + "\n").encode()


def _layout(left, right, limit):
    a, b = ({item["key"]: item for item in f["items"]} for f in (left, right))
    changes = []
    largest = 0
    for key in sorted(a.keys() & b.keys()):
        delta = [y - x for x, y in zip(a[key]["rect"], b[key]["rect"], strict=True)]
        styles = {k: [v, b[key]["style"][k]] for k, v in a[key]["style"].items() if v != b[key]["style"][k]}
        shift = max(map(abs, delta))
        largest = max(largest, shift)
        if styles or shift > limit:
            changes.append({"key": key, "delta": delta, "max_shift": shift, "styles": styles})
    changes.sort(key=lambda r: -r["max_shift"])
    return {
        "added": sorted(b.keys() - a.keys())[:12],
        "removed": sorted(a.keys() - b.keys())[:12],
        "matched": len(a.keys() & b.keys()),
        "changes": changes[:10],
        "total_changes": len(changes),
        "max_shift": largest,
    }


def _pixels(left, right, a):
    diff = ImageChops.difference(left, right)
    r, g, b = diff.split()
    mask = ImageChops.lighter(ImageChops.lighter(r, g), b).point(
        lambda x: 255 if x > a.get("tolerance", 12) else 0
    )
    valid = Image.new("L", mask.size, 255)
    for rect in a.get("ignore_regions", []):
        x, y = rect["x"], rect["y"]
        ImageDraw.Draw(valid).rectangle((x, y, x + rect["width"] - 1, y + rect["height"] - 1), fill=0)
    area = valid.histogram()[255]
    if not area:
        raise ValueError
    mask = ImageChops.darker(mask, valid)
    count = mask.histogram()[255]
    regions = []
    for y in range(0, mask.height, 96):
        for x in range(0, mask.width, 96):
            tile = mask.crop((x, y, min(x + 96, mask.width), min(y + 96, mask.height)))
            n = tile.histogram()[255]
            if n:
                regions.append({"bounds": [x, y, tile.width, tile.height], "pixels": n})
    regions.sort(key=lambda v: -v["pixels"])
    preview = ImageOps.grayscale(right).convert("RGB")
    preview = Image.blend(preview, Image.new("RGB", right.size, "white"), 0.55)
    preview.paste("#e11d48", (0, 0, *mask.size), mask)
    return {
        "changed_pixels": count,
        "compared_pixels": area,
        "ratio": round(count / area, 7),
        "bounds": mask.getbbox(),
        "hotspots": regions[:8],
        "within_budget": count / area <= a.get("max_ratio", 0.01),
    }, preview


def _check(browser, sources, viewport, a, op, files):
    right, actual = _capture(browser, sources[-1], viewport)
    if op in ("accessibility", "seo_check"):
        checks = actual["seo" if op == "seo_check" else "accessibility"]
        return {"passed": not any(checks.values()), "checks": checks}
    if op == "snapshot":
        return "png", _png(right)
    if op == "layout":
        return {**actual, "items": actual["items"][:60], "sampled": len(actual["items"])}
    if op == "design_tokens":
        return _tokens(actual)
    result = {
        "viewport": viewport,
        "overflow": actual["overflow"],
        "missing": actual["missing"],
        "broken_images": actual["broken_images"],
    }
    result["passed"] = not any((result["overflow"], result["missing"], result["broken_images"]))
    if op == "delivery_check":
        result.update(seo=actual["seo"], accessibility=actual["accessibility"])
        result["passed"] &= not any(actual["seo"].values()) and not any(actual["accessibility"].values())
        return result
    if op == "responsive":
        return result
    left, baseline = _capture(browser, sources[0], viewport)
    if baseline is not None:
        if baseline["missing"] or baseline["broken_images"]:
            result["baseline_incomplete"] = True
            result["passed"] = False
        layout = _layout(baseline, actual, a.get("max_shift", 4))
        result["layout"] = layout
        if op == "layout_diff":
            return {
                **layout,
                "passed": result["passed"]
                and not (layout["total_changes"] or layout["added"] or layout["removed"]),
            }
        if op in ("regression", "report") and layout["max_shift"] > a.get("max_shift", 4):
            result["passed"] = False
    elif op == "layout_diff":
        raise ValueError
    pixels, preview = _pixels(left, right, a)
    if op == "diff_image":
        return "png", _png(preview)
    result["pixels"] = pixels
    result["passed"] &= pixels["within_budget"]
    if op == "report":
        folder = str(viewport["width"])
        for key, img in (("reference", left), ("candidate", right), ("diff", preview)):
            files[f"{folder}/{key}.png"] = _png(img)
    return result


def _repair_plan(report):
    tasks = []
    for view in report["views"]:
        layout = view["layout"]
        fixes = {
            k: view[k] for k in ("baseline_incomplete", "missing", "broken_images", "overflow") if view.get(k)
        }
        if layout["added"] or layout["removed"]:
            fixes["structure"] = {key: layout[key] for key in ("added", "removed")}
        if layout["changes"]:
            fixes["align"] = [
                {
                    "selector": change["key"],
                    "adjust_xywh": [-v for v in change["delta"]],
                    "target_styles": {k: pair[0] for k, pair in change["styles"].items()},
                }
                for change in layout["changes"]
            ]
        if not view["pixels"]["within_budget"]:
            fixes["inspect_regions"] = view["pixels"]["hotspots"]
        if fixes:
            tasks.append({"viewport": view["viewport"], "passed": view["passed"], "fixes": fixes})
    return {"passed": report["passed"], "tasks": tasks}


def _verify(before, after):
    views = []
    for old, new in zip(before["views"], after["views"], strict=True):

        def metrics(row):
            return {
                "pixels": row["pixels"]["changed_pixels"],
                "shift": row["layout"]["max_shift"],
                "overflow": row["overflow"],
                "broken_images": row["broken_images"],
                "missing": len(row["missing"]),
                "failed": int(not row["passed"]),
            }

        previous, current = metrics(old), metrics(new)
        views.append(
            {
                "viewport": new["viewport"],
                "before": previous,
                "after": current,
                "improved": [k for k in previous if current[k] < previous[k]],
                "regressed": [k for k in previous if current[k] > previous[k]],
            }
        )
    return {
        "passed": after["passed"] and not any(v["regressed"] for v in views),
        "meets_thresholds": after["passed"],
        "views": views,
    }


def _review(browser, op, a, sources):
    if op == "repair_plan":
        return _repair_plan(_review(browser, "regression", a, sources))
    if op == "repair_verify":
        return _verify(*(_review(browser, "regression", a, [sources[0], src]) for src in sources[1:]))
    if op in ("seo_check", "accessibility"):
        return _check(browser, sources, SIZES[-1], a, op, {})
    sizes = SIZES if op in ("report", "regression", "responsive", "delivery_check") else [a["viewport"]]
    files = {}
    results = [_check(browser, sources, size, a, op, files) for size in sizes]
    if len(results) == 1:
        return results[0]
    report = {"passed": all(row["passed"] for row in results), "views": results}
    if op != "report":
        return report
    files["report.json"] = json.dumps(report, ensure_ascii=False, indent=2).encode()
    sections = []
    for row in results:
        width = row["viewport"]["width"]
        sections.append(
            f"<h2>{width}px · {row['pixels']['ratio']:.2%} · {'PASS' if row['passed'] else 'FAIL'}</h2>"
        )
        for key in ("reference", "candidate", "diff"):
            sections.append(f'<figure><figcaption>{key}</figcaption><img src="{width}/{key}.png"></figure>')
    files["index.html"] = (
        """<!doctype html><meta charset="utf-8"><title>Prism · Visual regression</title>
<style>body{background:#f1f5f9;color:#13283d;font:16px system-ui;margin:3%}
figure{display:inline-block;vertical-align:top;width:31%;margin:1%}img{width:100%;margin-top:10px}
figcaption{text-transform:uppercase;letter-spacing:2px}h2{padding-top:20px}</style>"""
        + "".join(sections)
    ).encode()
    return "zip", local_zip._pack(files)[0][1]


def process(op, a, grant):
    if op == "assets":
        return bundle.bundle(a["path"], grant)
    if not _slots.acquire(timeout=10):
        raise AppError(ErrorCode.TOOL_TIMEOUT, "页面检查超时，请稍后重试。", status_code=504)
    try:
        paths = [a["path"]] if "path" in a else [a["reference"], a["candidate"]]
        if op == "repair_verify":
            paths.insert(1, a["before"])
        if op in ("repair_verify", "repair_plan", "report", "regression") and any(
            PurePosixPath(path).suffix.lower() not in _HTML for path in paths
        ):
            raise ValueError
        if PurePosixPath(paths[-1]).suffix.lower() not in _HTML:
            raise ValueError
        sources = [_source(p, grant) for p in paths]
        try:
            api = _playwright()
            with api.sync_playwright() as p:
                browser = p.chromium.launch(executable_path=None, timeout=10000)
                try:
                    if op.startswith("browser."):
                        return _capture(browser, sources[0], SIZES[-1], op.split(".")[1])
                    return _review(browser, op, a, sources)
                finally:
                    browser.close()
        except ImportError as exc:
            raise AppError(
                ErrorCode.TOOL_EXECUTION_FAILED, "请安装 Playwright 和 Chromium。", status_code=503
            ) from exc
    finally:
        _slots.release()
