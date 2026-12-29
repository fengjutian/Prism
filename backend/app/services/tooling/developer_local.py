"""Authorized offline local tools, bounded inputs and artifact-only transforms."""

import json
import re
import shutil
import tomllib
from collections import Counter

from defusedxml.ElementTree import fromstring
from PIL import Image, ImageChops

from app.services.tooling.office.local import local_visual
from app.services.tooling.workspace.local_directory import read_local_bytes

from . import contract_reports, source_reports


def _json(data):
    obj = json.loads(data.decode("utf-8-sig"))
    if not isinstance(obj, dict):
        raise ValueError
    return obj


def _shell(op, a, inputs):
    if op == "path_tools":
        return {
            "available": {
                n: bool(shutil.which(n))
                for n in (
                    "python",
                    "git",
                    "node",
                    "npm",
                    "cargo",
                    "go",
                    "java",
                    "dotnet",
                    "ruff",
                    "uv",
                    "cmake",
                    "docker",
                )
            }
        }
    raw = inputs[0]
    if op == "env_names":
        first, second = [
            set(re.findall(r"(?m)^[ \t]*(?:export[ \t]+)?([A-Za-z_]\w*)[ \t]*=", d.decode("utf-8-sig")))
            for d in inputs
        ]
        return {"only_first": sorted(first - second)[:200], "only_second": sorted(second - first)[:200]}
    if op in ("junit", "coverage_report"):
        root = fromstring(raw)
        if op == "junit":
            cases = list(root.iter("testcase"))
            return {
                "total": len(cases),
                "failed": [
                    c.get("name", "")[:150]
                    for c in cases
                    if c.find("failure") is not None or c.find("error") is not None
                ][:100],
                "duration": sum(float(c.get("time", 0)) for c in cases),
            }
        return {
            "files": sorted(
                [(c.get("filename", "")[:180], float(c.get("line-rate", 0))) for c in root.iter("class")],
                key=lambda x: x[1],
            )[:100]
        }
    if op.startswith("npm_") or op == "lock_versions":
        obj = _json(raw)
        if op == "npm_dependencies":
            return {
                k: sorted(obj.get(k, {}))[:100]
                for k in ["dependencies", "devDependencies", "peerDependencies", "optionalDependencies"]
            }
        if op == "npm_engines":
            return {"engines": obj.get("engines", {}), "manager": obj.get("packageManager")}
        if op == "npm_workspaces":
            return {"workspaces": obj.get("workspaces", [])}
        versions = {}
        for key, package in obj["packages"].items():
            if "node_modules/" in key and package.get("version"):
                versions.setdefault(key.rsplit("node_modules/", 1)[-1], set()).add(package["version"])
        return {"multiple": {k: sorted(v) for k, v in versions.items() if len(v) > 1}}
    text = raw.decode("utf-8-sig")
    if op in ("python_project", "cargo_manifest"):
        obj = tomllib.loads(text)
        if op == "python_project":
            return {
                "backend": obj.get("build-system", {}).get("build-backend"),
                "scripts": list(obj.get("project", {}).get("scripts", {})),
                "python": obj.get("project", {}).get("requires-python"),
            }
        return {
            "name": obj.get("package", {}).get("name"),
            "features": list(obj.get("features", {})),
            "targets": [p.get("name") for p in obj.get("bin", [])],
            "lib": "lib" in obj,
        }
    lines = text.splitlines()
    if op == "python_requirements":
        groups = {"pinned": [], "other": []}
        for line in lines:
            match = re.match(r"^([A-Za-z0-9_.-]+)(?:\[[^]]+\])?\s*(==)?", line.strip())
            if match and not match[1].startswith("-"):
                groups["pinned" if match[2] else "other"].append(match[1])
        return groups
    if op == "log_levels":
        return {
            "counts": dict(
                Counter(
                    m.upper()
                    for m in re.findall(r"\b(DEBUG|INFO|WARN(?:ING)?|ERROR|CRITICAL|FATAL|TRACE)\b", text, re.I)
                )
            )
        }
    if op == "log_timeline":
        return {"minutes": Counter(re.findall(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d", text)).most_common(200)}
    if op == "log_repeat":
        return {
            "patterns": [
                p for p in Counter(re.sub(r"\d+", "#", s[:160]) for s in lines).most_common(50) if p[1] > 1
            ]
        }
    if op == "log_tail":
        return {"lines": [s[:180] for s in lines[-a["lines"] :]]}
    if op == "log_search":
        pattern = re.compile(re.escape(a["needle"]), re.I)
    else:
        pattern = re.compile(
            r'^\s*(Traceback |File ".*", line \d+|\w+(Error|Exception):)'
            if op == "tracebacks"
            else r"\b(error|fatal|critical|exception|failed)\b",
            re.I,
        )
    results = []
    for i, s in enumerate(lines, 1):
        if pattern.search(s):
            results.append([i, s[:240]])
        if len(results) >= 100:
            break
    return {"matches": results}


def _lum(rgb):
    r, g, b = [v / 3294.6 if v <= 10 else ((v / 255 + 0.055) / 1.055) ** 2.4 for v in rgb]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _desktop(op, a, inputs):
    if op == "scale_point":
        return {"pixels": [round(a[k] * a["dpi"] / 96) for k in ("x", "y")]}
    if "rects" in a:
        boxes = []
        for x, y, w, h in a["rects"]:
            if w <= 0 or h <= 0:
                raise ValueError
            boxes.append((x, y, x + w, y + h))
        if op == "hit_test":
            return {
                "top_index": next(
                    (
                        i
                        for i in reversed(range(len(boxes)))
                        if boxes[i][0] <= a["x"] < boxes[i][2] and boxes[i][1] <= a["y"] < boxes[i][3]
                    ),
                    None,
                )
            }
        xs = sorted({x for b in boxes for x in b[::2]})
        ys = sorted({y for b in boxes for y in b[1::2]})
        area = Counter()
        for i, x in enumerate(xs[:-1]):
            for j, y in enumerate(ys[:-1]):
                n = sum(left <= x < r and t <= y < b for left, t, r, b in boxes)
                area[n] += (xs[i + 1] - x) * (ys[j + 1] - y)
        total = sum(area.values())
        if op == "monitor_map":
            return {"bounds": [xs[0], ys[0], xs[-1], ys[-1]], "covered": total - area[0], "gaps": area[0]}
        overlap = total - area[0] - area[1]
        return {"overlap": overlap, "ratio": overlap / total}
    if op.startswith("ui_") or op in ("tab_sequence", "accessibility"):
        sets = []
        for data in inputs:
            rows = json.loads(data)
            if not isinstance(rows, list) or len(rows) > 1000:
                raise ValueError
            controls = {str(c["id"]): c for c in rows}
            if len(controls) != len(rows):
                raise ValueError
            sets.append(controls)
        first = sets[0]
        if op == "ui_diff":
            second = sets[1]
            return {
                "added": sorted(second.keys() - first.keys()),
                "removed": sorted(first.keys() - second.keys()),
                "changed": sorted(k for k in first.keys() & second.keys() if first[k] != second[k]),
            }
        if op == "tab_sequence":
            return {
                "order": sorted(
                    [k for k, v in first.items() if v.get("tab", -1) >= 0 and v.get("enabled", True)],
                    key=lambda k: first[k]["tab"],
                )
            }
        if op == "accessibility":
            return {
                "missing": [
                    k
                    for k, c in first.items()
                    if c.get("role") in ("button", "textbox", "checkbox", "combobox") and not c.get("name")
                ]
            }
        children = {}
        for k, c in first.items():
            children.setdefault(str(c.get("parent")), []).append(k)
        return {"children": children}
    pics, _ = local_visual._pictures(inputs)
    pic = pics[0].convert("RGB")
    if op == "changed_region":
        if pic.size != pics[1].size:
            raise ValueError
        return {"bounds": ImageChops.difference(pic, pics[1].convert("RGB")).getbbox()}
    if op == "locate_color":
        diff = ImageChops.difference(pic, Image.new("RGB", pic.size, a["color"]))
        r, g, b = diff.split()
        mask = ImageChops.lighter(ImageChops.lighter(r, g), b).point(lambda v: 255 if v <= a["tolerance"] else 0)
        return {"bounds": mask.getbbox(), "pixels": mask.histogram()[255]}
    point = pic.getpixel((a["x"], a["y"]))
    if op == "sample_color":
        return {"rgb": point}
    u, v = sorted([_lum(point), _lum(pic.getpixel((a["x2"], a["y2"])))])
    return {"ratio": round((v + 0.05) / (u + 0.05), 2)}


def process(name, a, grant):
    kind, op = name.split(".")
    paths = a.get("paths", [a["path"]] if "path" in a else [])
    inputs = []
    budget = 16 * 1024**2 if kind == "desktop" else 4 * 1024**2
    for path in paths:
        raw = read_local_bytes(path, grant_key=grant)
        budget -= len(raw)
        if budget < 0 or (kind != "desktop" and raw.count(b"\n") > 100000):
            raise ValueError
        inputs.append(raw)
    if kind == "code":
        result = source_reports.report(op, a, paths, inputs)
    elif kind == "api":
        result = contract_reports.report(op, a, inputs)
    elif kind == "desktop":
        result = _desktop(op, a, inputs)
    else:
        result = _shell(op, a, inputs)
    if isinstance(result, dict) and len(json.dumps(result, allow_nan=False, ensure_ascii=False)) > 100000:
        raise ValueError
    return result
