"""Fixed projections in a separate CDP world. No supplied JS, field values or URL queries."""

import json
from urllib.parse import urlsplit

from app.core.errors import AppError, ErrorCode
from app.services.tooling.developer_catalog import BROWSER

_SCRIPT = r"""
((op) => {
	const list = (s) => Array.from(document.querySelectorAll(s)).slice(0, 500);
	const cut = (s) => String(s || "").slice(0, 100);
	const text = (e) => cut(e.getAttribute("aria-label") || e.innerText);
	const tag = (e) => e.localName;
	const bounds = (e) => {
		let r = e.getBoundingClientRect();
		return [r.x, r.y, r.width, r.height].map(Math.round);
	};
	const box = (e) => ({ tag: tag(e), bounds: bounds(e) });
	const css = (e) => getComputedStyle(e);
	const origin = (u) => {
		try {
			return new URL(u, document.baseURI).origin;
		} catch {
			return null;
		}
	};
	const items = (s, f) => list(s).slice(0, 100).map(f);
	const hist = (xs) => {
		let m = new Map();
		for (let s of xs) m.set(cut(s), (m.get(cut(s)) || 0) + 1);
		return [...m].sort((a, b) => b[1] - a[1]).slice(0, 24);
	};
	const controls = "button,input:not([type=hidden]),select,textarea,a[href],[tabindex]";
	const all = list("body,body *");
	const freq = (key) => hist(all.map((e) => css(e)[key]));
	const colors = () => hist(all.flatMap((e) => [css(e).color, css(e).backgroundColor]));
	const lum = (c) => {
		let [r, g, b] = c
			.match(/\d+/g)
			.slice(0, 3)
			.map((x) => x / 255)
			.map((x) => (x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4));
		return 0.2126 * r + 0.7152 * g + 0.0722 * b;
	};
	const heads = "h1,h2,h3,h4,h5,h6";
	const match = (f, project = box) => all.filter(f).slice(0, 80).map(project);
	switch (op) {
		case "page_info":
			return {
				title: cut(document.title),
				language: cut(document.documentElement.lang),
				viewport: [innerWidth, innerHeight],
				ready: document.readyState,
			};
		case "headings":
			return items(heads, (e, i, a) => ({
				level: +e.tagName[1],
				text: text(e),
				skip: i > 0 && +e.tagName[1] > +a[i - 1].tagName[1] + 1,
			}));
		case "landmarks":
			return items("nav,main,header,footer,aside,section,[role]", (e) => ({
				...box(e),
				role: cut(e.role),
			}));
		case "forms":
			return items("form", (e) => ({
				method: e.method,
				fields: Array.from(e.elements)
					.slice(0, 30)
					.map((c) => ({ type: cut(c.type), required: c.required })),
			}));
		case "labels":
			return list("input:not([type=hidden]),select,textarea")
				.filter(
					(e) =>
						e.getClientRects().length &&
						!e.labels?.length &&
						!e.ariaLabel &&
						!e.hasAttribute("aria-labelledby"),
				)
				.slice(0, 80)
				.map(box);
		case "buttons":
			return items("button,[role=button]", (e) => ({
				...box(e),
				text: text(e),
				disabled: e.matches(":disabled,[aria-disabled=true]"),
				visible: e.checkVisibility(),
			}));
		case "links":
			return items("a[href]", (e) => ({
				text: text(e),
				origin: origin(e.href),
				external: origin(e.href) !== location.origin,
			}));
		case "downloads":
			return items("a[download]", (e) => ({ text: text(e), origin: origin(e.href) }));
		case "tables":
			return items("table", (e) => ({
				rows: e.rows.length,
				columns: e.rows[0]?.cells.length || 0,
				headers: Array.from(e.querySelectorAll("th")).slice(0, 12).map(text),
			}));
		case "images":
			return items("img", (e) => ({
				...box(e),
				loaded: e.complete,
				broken: e.complete && !e.naturalWidth,
				natural: [e.naturalWidth, e.naturalHeight],
			}));
		case "alt_missing":
			return items("img:not([alt])", box);
		case "focus_order":
			return list(controls)
				.filter((e) => e.tabIndex >= 0 && !e.disabled && e.getClientRects().length)
				.sort((a, b) => (a.tabIndex || 1e9) - (b.tabIndex || 1e9))
				.slice(0, 100)
				.map(box);
		case "active_element":
			return document.activeElement ? box(document.activeElement) : {};
		case "dialogs":
			return items("dialog[open],[role=dialog],[role=alertdialog]", (e) => ({
				...box(e),
				modal: e.matches(":modal,[aria-modal=true]"),
			}));
		case "frames":
			return items("iframe,frame", (e) => ({ ...box(e), origin: origin(e.src) }));
		case "media":
			return items("video,audio", (e) => ({
				...box(e),
				paused: e.paused,
				muted: e.muted,
				time: e.currentTime,
				duration: e.duration,
			}));
		case "scroll_areas":
			return match(
				(e) => /scroll|auto/.test(css(e).overflowY) && e.scrollHeight > e.clientHeight,
				(e) => ({ ...box(e), remaining: e.scrollHeight - e.clientHeight - e.scrollTop }),
			);
		case "performance":
			return performance
				.getEntriesByType("navigation")
				.slice(0, 1)
				.map((e) => ({
					ttfb: e.responseStart - e.requestStart,
					dom: e.domContentLoadedEventEnd,
					load: e.loadEventEnd,
				}));
		case "resources":
			return hist(performance.getEntriesByType("resource").map((e) => e.initiatorType)).map(
				([type, count]) => ({
					type,
					count,
					bytes: performance
						.getEntriesByType("resource")
						.filter((e) => e.initiatorType === type)
						.reduce((a, e) => a + e.transferSize, 0),
				}),
			);
		case "web_colors":
			return colors();
		case "web_fonts":
			return hist(all.map((e) => css(e).fontWeight + " " + css(e).fontFamily));
		case "web_spacing":
			return { margin: freq("margin"), padding: freq("padding"), gap: freq("gap") };
		case "web_radii":
			return freq("borderRadius");
		case "web_shadows":
			return freq("boxShadow");
		case "web_tokens":
			return {
				colors: colors(),
				fonts: freq("fontFamily"),
				fontSizes: freq("fontSize"),
				radius: freq("borderRadius"),
				gaps: freq("gap"),
			};
		case "web_breakpoints":
			return Array.from(document.styleSheets)
				.slice(0, 60)
				.flatMap((s) => {
					try {
						return Array.from(s.cssRules)
							.filter((r) => r instanceof CSSMediaRule)
							.slice(0, 40)
							.map((r) => cut(r.conditionText));
					} catch {
						return [];
					}
				})
				.slice(0, 100);
		case "web_overflow":
			return match(
				(e) =>
					e.getBoundingClientRect().right > innerWidth + 1 || e.getBoundingClientRect().left < -1,
			);
		case "web_sticky":
			return match(
				(e) => ["sticky", "fixed"].includes(css(e).position),
				(e) => ({ ...box(e), position: css(e).position }),
			);
		case "web_grids":
			return match(
				(e) => css(e).display.includes("grid"),
				(e) => ({ ...box(e), columns: cut(css(e).gridTemplateColumns) }),
			);
		case "web_flex":
			return match(
				(e) => css(e).display.includes("flex"),
				(e) => ({
					...box(e),
					direction: css(e).flexDirection,
					align: css(e).alignItems,
					justify: css(e).justifyContent,
				}),
			);
		case "web_typography":
			return items(heads + ",p", (e) => ({
				tag: tag(e),
				size: css(e).fontSize,
				line: css(e).lineHeight,
				weight: css(e).fontWeight,
			}));
		case "web_contrast":
			return match(
				(e) =>
					e.children.length === 0 &&
					e.innerText?.trim() &&
					[css(e).color, css(e).backgroundColor].every((c) => c.startsWith("rgb(")),
				(e) => {
					let a = lum(css(e).color),
						b = lum(css(e).backgroundColor);
					return {
						...box(e),
						ratio: +((Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)).toFixed(2),
					};
				},
			);
		case "web_targets":
			return list(controls)
				.filter((e) => e.getClientRects().length && Math.min(...bounds(e).slice(2)) < 24)
				.slice(0, 80)
				.map(box);
		case "web_fragments":
			return list('a[href^="#"]')
				.filter((e) => e.hash && !document.getElementById(e.hash.slice(1)))
				.slice(0, 80)
				.map(box);
		case "web_metadata":
			return items(
				'meta[name=description],meta[property^="og:"],meta[name^="twitter:"]',
				(e) => ({
					key: cut(e.name || e.getAttribute("property")),
					content: cut(e.content.split("?")[0]),
				}),
			);
		case "web_outline":
			return hist(
				all
					.filter((e) => e.childElementCount)
					.map((e) => tag(e) + ">" + Array.from(e.children).slice(0, 12).map(tag).join(",")),
			);
		case "web_viewport":
			return {
				meta: cut(document.querySelector("meta[name=viewport]")?.content),
				viewport: innerWidth,
				content: document.documentElement.scrollWidth,
				overflow: document.documentElement.scrollWidth > innerWidth,
			};
	}
})(%s);
"""


def _origin(url):
    parts = urlsplit(str(url))
    return parts.hostname if parts.scheme in ("http", "https") else None


async def report(session, name):
    try:
        if name == "browser.tabs":
            tabs = (await session.list_tabs()).metadata["tabs"]
            return {"items": [{"host": _origin(t.get("url")), "active": bool(t.get("active"))} for t in tabs[:64]]}
        if name not in BROWSER:
            raise ValueError
        send = session._internal.client.send
        frame = (await send("Page.getFrameTree", {}))["frameTree"]["frame"]
        if not _origin(frame["url"]):
            raise ValueError
        world = await send("Page.createIsolatedWorld", {"frameId": frame["id"], "worldName": "prism-audit"})
        out = await send(
            "Runtime.evaluate",
            {
                "contextId": world["executionContextId"],
                "expression": _SCRIPT % json.dumps(name.split(".")[1]),
                "returnByValue": True,
                "timeout": 3000,
            },
        )
        if "exceptionDetails" in out:
            raise ValueError
        items = out["result"]["value"]
        if len(json.dumps(items, ensure_ascii=False)) > 64000:
            raise ValueError
        return {"items": items}
    except Exception as exc:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED, "页面检查失败，请确认当前页面可访问。", status_code=422
        ) from exc
