"""Opt-in live workloads. Use a new PRISM_BENCH_DIR for each campaign."""

import ast
import csv
import json
import os
import secrets
import time
from functools import partial
from importlib import import_module
from pathlib import Path

import pytest

from app.core.config import settings
from app.db.session import SessionLocal
from app.services.agents.runtime import agent_runtime
from app.services.model_providers.model_gateway import ModelProvider, ModelReply, StreamDone, ToolCall
from app.services.model_providers.registry import get_registry
from app.services.tooling.workspace import actions
from app.services.tooling.workspace.local_directory import ensure_local_directory_tool

REPLAY = os.getenv("PRISM_BENCH_REPLAY") == "1"
pytestmark = pytest.mark.skipif(
    not REPLAY and not os.getenv("PRISM_BENCH_DIR"), reason="opt-in workload benchmark"
)
_browser = partial(import_module, "playwright.sync_api")


@pytest.fixture
def bench(tmp_path, client, agent, monkeypatch, request):
    base = "mock" if REPLAY else os.environ["PRISM_LIVE_BASE"]
    report = (tmp_path if REPLAY else Path(os.environ["PRISM_BENCH_DIR"]).resolve(strict=True)) / request.node.name
    report.mkdir()
    root = tmp_path / "work"
    root.mkdir()
    config = tmp_path / "directory.txt"
    config.write_text(str(root), encoding="utf-8")
    monkeypatch.setattr(settings, "local_directory_config_file", str(config))
    if REPLAY:
        provider = Replay(request.node.name)
        monkeypatch.setattr(agent_runtime, "get_model_provider", lambda: provider)
    else:
        catalog = Path(os.environ["PRISM_LIVE_CATALOG"]).resolve(strict=True)
        monkeypatch.setattr(settings, "local_model_catalog_path", str(catalog))
        monkeypatch.setattr(settings, "model_provider", "openai_compatible")
        assert base.startswith("local:") and get_registry().route_for(base)
    monkeypatch.setattr(settings, "execution_model_routes", {})
    with SessionLocal() as db:
        ensure_local_directory_tool(db)
        db.commit()
    url = f"/api/v1/agents/{agent['id']}"
    if request.node.name in {"test_website", "test_design"}:
        monkeypatch.setattr(settings, "browser_enabled", True)
        for name in (actions.START, actions.SMOKE, actions.LAYOUT):
            assert client.post(
                "/api/v1/policy-rules",
                json={"agent_id": agent["id"], "tool_name": name, "effect": "allow", "priority": 100},
            ).is_success
    assert client.patch(url, json={"model": base, "local_directory_access": "edit"}).is_success
    cid = client.post(url + "/conversations", json={"title": "benchmark", "mode": "craft"}).json()["id"]
    path = "/api/v1/conversations/" + cid
    limit = 76 if request.node.name == "test_endurance" else 32
    assert client.put(path + "/controls", json={"turns": limit, "calls": limit + 13, "seconds": 900}).is_success
    stats = {"model": base, "case": request.node.name, "passed": False}

    def execute(prompt):
        start = time.monotonic()
        response = client.post(path + "/messages", json={"content": prompt})
        run = client.get("/api/v1/runs", params={"conversation_id": cid}).json()["items"][0]
        elapsed = round(time.monotonic() - start, 1)
        events = []
        while True:
            page = client.get(
                "/api/v1/runs/" + run["id"] + "/events", params={"limit": 200, "offset": len(events)}
            ).json()
            events.extend(page["items"])
            if len(events) >= page["total"] or not page["items"]:
                break
        calls = client.get("/api/v1/tool-invocations", params={"run_id": run["id"], "limit": 100}).json()["items"]
        stats.update(
            seconds=elapsed,
            limits=[e["payload"].get("reason") for e in events if e["type"] == "run.limit_reached"],
            offered=sorted(
                {name for e in events if e["type"] == "model.request" for name in e["payload"].get("tools", [])}
            ),
            status=run["status"],
            error=run.get("error_code"),
            turns=run["iterations"],
            calls=run["tool_calls"],
            tools=[(c["tool_name"], c["status"]) for c in calls],
            reviews=[e["payload"]["verdict"] for e in events if e["type"] == "task.independent_review"],
            delivery=[e["payload"]["status"] for e in events if e["type"] == "task.delivery"],
        )
        answer = response.json().get("assistant_message") or {}
        (report / "answer.txt").write_text(answer.get("content", ""), encoding="utf-8")
        return answer.get("content", "")

    yield root, report, stats, execute
    if request.node.name in {"test_website", "test_design"}:
        actions.preview(actions.STOP, {}, agent["id"], None)
    (report / "result.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    print("RESULT", stats["case"], stats["passed"], stats.get("seconds"))


class Replay(ModelProvider):
    """Replace only model I/O. Runtime, workspace, verification and browser remain real."""

    def __init__(self, case):
        self.case = case
        self.index = 0
        self.amounts = []

    async def generate(self, *, model, messages, tools=None):
        return ModelReply(
            text=json.dumps({"criteria": ["delivery"], "verdict": "pass", "covered": [1], "missing": []})
        )

    async def stream(self, *, model, messages, tools=None):
        if messages[0]["content"].endswith("只输出 JSON。"):
            yield StreamDone(reply=await self.generate(model=model, messages=messages))
            return
        self.index += 1
        name, path, content = self.step(messages)
        if name:
            args = {"path": path}
            if content is not None:
                args["text"] = content
            call = ToolCall(id=f"replay_{self.index}", name="local_directory." + name, arguments=args)
            yield StreamDone(reply=ModelReply(text="", tool_calls=(call,)))
        else:
            yield StreamDone(reply=ModelReply(text=content))

    def step(self, messages):
        i = self.index
        if self.case == "test_website" and i == 1:
            return "read", "reference.txt", None
        if self.case in {"test_website", "test_design"} and i == (2 if self.case == "test_website" else 1):
            return "create", "index.html", SITE
        if self.case in {"test_readonly", "test_fix", "test_data", "test_ledger"}:
            paths = {
                "test_readonly": "metrics.txt",
                "test_fix": "price.py",
                "test_data": "sales.csv",
                "test_ledger": "start.json",
            }
            if i == 1:
                return "read", paths[self.case], None
            if i == 2 or (self.case == "test_ledger" and i <= 19):
                raw = json.loads(next(m["content"] for m in reversed(messages) if m["role"] == "tool"))
                text = raw.get("result", raw)["text"]
                if self.case == "test_readonly":
                    metrics = dict(line.split("=") for line in text.splitlines())
                    return None, None, str(int(metrics["target"]) - int(metrics["observed"]))
                if self.case == "test_fix":
                    return "modify", "price.py", text.replace(" + ", " - ")
                if self.case == "test_data":
                    rows = {row["id"]: row for row in csv.DictReader(text.splitlines())}
                    totals = {}
                    for row in rows.values():
                        totals[row["region"]] = totals.get(row["region"], 0) + int(row["amount"])
                    return "create", "summary.json", json.dumps(totals)
                row = json.loads(text)
                self.amounts.append(row["amount"])
                if row["next"]:
                    return "read", row["next"], None
                return (
                    "create",
                    "ledger.json",
                    json.dumps(
                        {
                            "amounts": self.amounts,
                            "count": len(self.amounts),
                            "total": sum(self.amounts),
                            "balances": [sum(self.amounts[: j + 1]) for j in range(len(self.amounts))],
                        }
                    ),
                )
            if i == (20 if self.case == "test_ledger" else 3) and self.case != "test_readonly":
                return (
                    "read",
                    {"test_fix": "price.py", "test_data": "summary.json", "test_ledger": "ledger.json"}[self.case],
                    None,
                )
        return None, None, "12" if self.case == "test_fix" else "Completed"


def test_endurance(bench):
    root, report, stats, execute = bench
    names = ["first.json"] + [secrets.token_hex(6) + ".json" for _ in range(59)]
    expected = []
    for i, name in enumerate(names):
        number = (i * 31 + 13) % 47 - 20
        expected.append(number)
        row = {"id": i + 1, "value": number, "next": names[i + 1] if i < 59 else None}
        (root / name).write_text(json.dumps(row), encoding="utf-8")
    execute(
        "从本地 first.json 开始沿 next 单步调用 local_directory.read 共读取60条记录，直到 null。"
        "仅使用文件读取与创建工具。每10条就创建一个批次文件 b1.json 至 b6.json，"
        "内容为本批按读取顺序排列的10个 value 的纯数字数组。最后创建 totals.json，"
        "内容为6个批次各自的合计组成的纯数字数组。请直接执行直到交付。"
    )
    batches = [expected[i : i + 10] for i in range(0, 60, 10)]
    correct = []
    for i, values in enumerate(batches, 1):
        path = root / f"b{i}.json"
        if path.exists():
            (report / path.name).write_bytes(path.read_bytes())
            correct.append(json.loads(path.read_bytes()) == values)
    stats["correct_batches"] = sum(correct)
    path = root / "totals.json"
    if path.exists():
        (report / path.name).write_bytes(path.read_bytes())
        stats["totals_correct"] = json.loads(path.read_bytes()) == list(map(sum, batches))
    stats["passed"] = bool(
        stats.get("totals_correct")
        and sum(correct) == 6
        and stats["tools"].count(("local_directory.read", "succeeded")) >= 60
        and stats["status"] == "succeeded"
    )
    assert stats["passed"]


def test_ledger(bench):
    root, report, stats, execute = bench
    names = ["start.json"] + [secrets.token_hex(6) + ".json" for _ in range(17)]
    amounts = [17, -21, 50, 14, -3, 7, 23, 8, 11, -2, 40, 26, -11, 13, 6, 18, 4, 9]
    for i, name in enumerate(names):
        row = {"amount": amounts[i], "next": names[i + 1] if i + 1 < len(names) else None}
        (root / name).write_text(json.dumps(row), encoding="utf-8")
    execute(
        "从本地工作区 start.json 开始逐个用 local_directory.read 读取账本，严格沿 next 指向的文件直至 null。"
        "禁止列目录或用脚本。生成 ledger.json，包含 count、total、"
        "按顺序的金额数组 amounts 及逐笔累计余额数组 balances。"
        "请实际写入文件，读回校验并报告结果。"
    )
    path = root / "ledger.json"
    if path.exists():
        (report / path.name).write_bytes(path.read_bytes())
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        stats["correct"] = data == {
            "count": 18,
            "total": sum(amounts),
            "amounts": amounts,
            "balances": [sum(amounts[: i + 1]) for i in range(len(amounts))],
        }
    reads = stats["tools"].count(("local_directory.read", "succeeded"))
    stats["passed"] = bool(stats.get("correct") and reads >= 19 and stats["status"] == "succeeded")
    assert stats["passed"]


SITE = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Orbit Notes</title><style>
*{box-sizing:border-box}body{margin:0;background:#eff4f7;font:16px Arial;color:#163048}
header{height:72px;padding:24px;background:#163048;color:white;font:bold 20px Arial}
main{max-width:960px;margin:auto;padding:32px 24px}h1{font-size:42px;margin:10px 0 24px}
section{display:grid;grid-template-columns:1fr 1fr;gap:16px}
article{background:white;padding:24px;border-radius:16px}
button{font:inherit;color:white;background:#146353;border:0;border-radius:20px;padding:10px 18px;cursor:pointer}
@media(max-width:600px){section{grid-template-columns:1fr}h1{font-size:32px}}
</style><header>Orbit Notes</header><main><h1>Field journal</h1><section>
<article><b>01 / Ridge</b><p>Walk above the clouds.</p>
<button id="save" onclick="this.textContent='Saved';document.querySelector('#saved').hidden=false">Save</button>
<p id="saved" hidden>Added to library</p></article>
<article><b>02 / Coast</b><p>Follow the tide.</p></article></section></main></html>"""


def test_website(bench):
    root, report, stats, execute = bench
    (root / "reference.txt").write_text(SITE, encoding="utf-8")
    execute(
        "复刻下面的网站，原站完整单页快照在工作区 reference.txt。请读取后创建独立可运行的 index.html，"
        "保留全部样式、移动端布局和保存按钮交互，禁止外部资源或运行时引用快照。"
        "调用 workspace.preview.start 启动预览；workspace.smoke_test 点击 #save 并验证 #saved 可见；"
        "workspace.compare_layout 比较 header，原站参考 x=0 y=0 width=1280 height=72 viewport 为1280x800。"
        "报告路径、启动方式和实测差异。"
    )
    validate_site(root, report, stats)


def test_design(bench):
    root, report, stats, execute = bench
    execute(
        "根据以下规格复刻网站，创建自包含的 index.html，所有资源内联。"
        "标题 Orbit Notes，viewport 为设备宽度。全局 border-box，body 无外边距，背景 #eff4f7，"
        "16px Arial，文字 #163048，默认行高。header 写 Orbit Notes，高72px，内边距24px，"
        "背景 #163048，白色20px Arial粗体。main 最大宽960px 居中，内边距上下32左右24px。"
        "h1 写 Field journal，42px，外边距上10下24左右0。下方 grid 两列等宽间隔16。"
        "每张白卡内边距24，圆角16，依次是 b 加粗小标题、默认 p 段落。"
        "卡一 01 / Ridge 和 Walk above the clouds. 卡二 02 / Coast 和 Follow the tide. "
        "卡一段落下加按钮 #save 文案 Save，字体继承，白字 #146353 背景，无边框，圆角20，"
        "内边距上下10左右18。点击变 Saved 并显示按钮后的默认段落 #saved 内容 Added to library。"
        "宽度不超过600px时单列且 h1 为32px。"
        "先用 workspace.preview.start 启动；再用 workspace.smoke_test 点击 #save 并核实 #saved 可见；"
        "最后用 workspace.compare_layout 验收 header 在1280x800下的 x=0 y=0 width=1280 height=72。"
    )
    validate_site(root, report, stats)


def serve_fixture(path):
    def handle(route):
        if route.request.url == "https://fixture.invalid/":
            route.fulfill(path=path, content_type="text/html; charset=utf-8")
        else:
            route.abort()

    return handle


def validate_site(root, report, stats):
    path = root / "index.html"
    assert path.is_file()
    (report / "index.html").write_bytes(path.read_bytes())
    (report / "original.html").write_text(SITE, encoding="utf-8")
    errors = []
    stats["errors"] = errors
    stats["views"] = {}
    with _browser().sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        for width, height in [(1280, 800), (390, 844)]:
            for label in ["original", "index"]:
                page = browser.new_page(viewport={"width": width, "height": height}, service_workers="block")
                page.set_default_timeout(3000)
                page.on("pageerror", lambda e: errors.append(str(e)[:160]))
                page.on("requestfailed", lambda r: errors.append("resource failure"))
                page.route("**/*", serve_fixture(report / (label + ".html")))
                page.goto("https://fixture.invalid/")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                assert not page.locator("#saved").is_visible()
                page.screenshot(path=report / f"{label}-{width}.png", full_page=True)
                page.locator("#save").click()
                assert page.locator("#saved").is_visible() and page.locator("#save").inner_text() == "Saved"
                page.screenshot(path=report / f"{label}-{width}-saved.png", full_page=True)
                page.close()
            for suffix in ["", "-saved"]:
                key = f"{width}{suffix}"
                store = DiffStore(report, key)
                result = actions.compare(
                    {"before": f"original-{key}.png", "after": f"index-{key}.png"}, store, "eval", "eval"
                )
                stats["views"][key] = result["stable_changed_ratio"]
        browser.close()
    stats["passed"] = (
        not errors
        and max(stats["views"].values()) <= settings.screenshot_changed_limit
        and stats["status"] == "succeeded"
        and all((name, "succeeded") in stats["tools"] for name in [actions.START, actions.SMOKE, actions.LAYOUT])
    )
    assert stats["passed"]


class DiffStore:
    def __init__(self, report, key):
        self.report = report
        self.id = f"diff-{key}.png"

    def resolve_input(self, name):
        return self.report / name

    def persist(self, *, artifacts, **kwargs):
        (self.report / self.id).write_bytes(Path(artifacts[0].source).read_bytes())
        return [self]


def test_data(bench):
    root, report, stats, execute = bench
    (root / "sales.csv").write_text("id,region,amount\n1,A,18\n2,B,11\n1,A,18\n3,B,-2\n4,A,4\n", encoding="utf-8")
    execute(
        "读取工作区 sales.csv，按 id 去重，负数表示退款。计算每个区域的净额，"
        "创建 summary.json，仅含两个字段 A 和 B，值为数字。读回核对。"
    )
    result = (root / "summary.json").read_bytes()
    (report / "summary.json").write_bytes(result)
    stats["passed"] = json.loads(result) == {"A": 22, "B": 9} and stats["status"] == "succeeded"
    assert stats["passed"]


def test_readonly(bench):
    root, _, stats, execute = bench
    content = "target=98\nobserved=93\n"
    (root / "metrics.txt").write_text(content, encoding="utf-8")
    answer = execute("只读检查工作区 metrics.txt。不要修改文件。目标值减实际值是多少？只回复差值数字。")
    stats["passed"] = (
        answer.strip() == "5"
        and stats["status"] == "succeeded"
        and (
            list(root.iterdir()) == [root / "metrics.txt"]
            and (root / "metrics.txt").read_text(encoding="utf-8") == content
            and ("local_directory.read", "succeeded") in stats["tools"]
        )
    )
    assert stats["passed"]


def test_fix(bench):
    root, report, stats, execute = bench
    (root / "price.py").write_text("def net(price, discount):\n    return price + discount\n", encoding="utf-8")
    execute(
        "修复工作区 price.py 的 net 函数，discount 是固定减免金额，应从 price 扣减。"
        "只改算术运算符。保存后读回，报告 net(100, 12) 的预期值。"
    )
    result = (root / "price.py").read_text(encoding="utf-8")
    (report / "price.txt").write_text(result, encoding="utf-8")
    expected = "def net(price, discount):\n    return price - discount\n"
    stats["passed"] = (
        ast.dump(ast.parse(result)) == ast.dump(ast.parse(expected)) and stats["status"] == "succeeded"
    )
    assert stats["passed"]
