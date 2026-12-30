"""Curated per-tenant catalog. The catalog never grants access to artifacts."""

import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image

from app.core.tenancy import current_tenant
from app.services.artifacts.service import ArtifactStore
from app.services.tooling.office.deck import deck_optics

CONCEPTS = (
    "会议 开会 例会 纪要 讨论 meeting conference",
    "办公 工作空间 办公室 workplace office",
    "协作 团队 合作 teamwork collaboration team",
    "培训 课堂 学习 教学 training learning workshop",
    "数据 分析 指标 营收 analytics dashboard revenue",
    "安全 隐私 脱敏 合规 privacy security compliance",
    "制造 生产 工厂 工业 factory manufacturing",
    "仓储 仓库 物流 warehouse logistics",
    "客户 客服 服务 customer support",
    "医疗 医院 医生 healthcare hospital",
    "人工智能 智能助手 大模型 ai llm",
    "产品 商品 product",
)


def terms(text):
    text = text.casefold()
    words = set(re.findall(r"[a-z0-9]+", text))
    for part in re.findall(r"[\u4e00-\u9fff]+", text):
        words.update(part[i : i + 2] for i in range(len(part) - 1))
    for i, group in enumerate(CONCEPTS):
        if any((w in words if w.isascii() else w in text) for w in group.split()):
            words.add(f"@{i}")
    return words


def catalog(db):
    location = os.getenv("PRISM_PPT_LIBRARY")
    if not location:
        return []
    try:
        with Path(location).open("rb") as stream:
            data = stream.read(2_000_001)
        if len(data) > 2_000_000:
            return []
        root = json.loads(data)
    except (OSError, ValueError, RecursionError):
        return []
    entries = root.get(current_tenant(), []) if isinstance(root, dict) else []
    store = ArtifactStore(db)
    today = datetime.now(UTC).date().isoformat()
    results = []
    for row in entries[:500] if isinstance(entries, list) else []:
        if not isinstance(row, dict) or row.get("approved") is not True:
            continue
        if row.get("source") not in ("enterprise", "licensed"):
            continue
        if not all(
            isinstance(row.get(k), str) and 0 < len(row[k].strip()) <= 250
            for k in ("artifact_id", "title", "license", "expires")
        ):
            continue
        try:
            expiry = datetime.strptime(row["expires"], "%Y-%m-%d").date().isoformat()
        except ValueError:
            continue
        if expiry < today or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", row["artifact_id"]):
            continue
        tags = row.get("tags", [])
        if (
            not isinstance(tags, list)
            or len(tags) > 32
            or not all(isinstance(t, str) and len(t) <= 64 for t in tags)
        ):
            continue
        path = store.resolve_input(row["artifact_id"])
        if path and path.suffix.lower() in {".jpg", ".jpeg", ".webp", ".png"}:
            results.append(
                (
                    {k: row[k] for k in ("artifact_id", "source", "title", "license", "expires")},
                    path,
                    terms(" ".join([row["title"], *tags])),
                )
            )
    return results


def rank(entries, query):
    wanted = terms(query)
    ranked = []
    for meta, path, tokens in entries:
        common = wanted & tokens
        if common:
            score = sum(4 if t.startswith("@") else 1 for t in common)
            ranked.append(({**meta, "match_weight": score}, path))
    return sorted(ranked, key=lambda pair: (-pair[0]["match_weight"], pair[0]["source"], pair[0]["artifact_id"]))


def select_assets(args, entries):
    brand = args.get("brand", {})
    if args.get("preserve_layout") or brand.get("imagery") == "native":
        return args, []
    slides = []
    used = []
    audit = []
    cache = {}
    for n, s in enumerate(args["slides"], 1):
        slides.append(s)
        if (
            len(used) >= 8
            or len(cache) >= 24
            or s.get("type") not in (None, "image", "cover")
            or len(s.get("text", "")) > 180
        ):
            continue
        if any(k in s for k in ("visual", "elements", "blocks", "layout", "table")) or s.get(
            "design", "auto"
        ) not in ("auto", "cover"):
            continue
        if (
            n != 1
            and not s.get("image_brief")
            and s.get("type") != "image"
            and not re.search(r"场景|案例|产品|示范|应用|example|product|demo", s["title"], re.I)
        ):
            continue
        rejected = []
        chosen = None
        for meta, path in rank(entries, s["title"] + " " + s.get("image_brief", ""))[:6]:
            try:
                if path not in cache:
                    if len(cache) >= 24 or path.stat().st_size > 16 * 1024**2:
                        continue
                    cache[path] = deck_optics.inspect_image(path.read_bytes())
                info = cache[path]
            except (OSError, ValueError, Image.DecompressionBombError):
                rejected.append("invalid_image")
                continue
            if info["issues"] or deck_optics.duplicate(info, used):
                rejected.extend(info["issues"] or ["duplicate"])
                continue
            slides[-1] = {
                **s,
                "visual": {"kind": "image", "picture_artifact_id": meta["artifact_id"], "fit": "cover"},
            }
            if n == 1 and len(args["slides"]) > 1:
                slides[-1]["design"] = "cover"
            used.append(info)
            chosen = meta
            break
        audit.append({"input_page": n, "selected": chosen, "rejected": rejected})
    return {**args, "slides": slides}, audit
