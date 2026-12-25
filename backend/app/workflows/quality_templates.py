"""Reusable quality checks. Each tool step is dispatched through the normal workflow gateway."""


def _tool(name, **args):
    return {"kind": "tool", "agent": "{{input.agent}}", "tool": name, "input": args}


def _template(key, name, description, sample, nodes, output):
    return {
        "id": key,
        "name": name,
        "description": description,
        "parameters": ["agent", *sample],
        "sample_input": {"agent": "", **sample},
        "spec": {"name": name, "nodes": nodes, "output": output},
    }


def _visual():
    pair = {
        "reference": "{{input.reference}}",
        "candidate": "{{input.candidate}}",
        "max_ratio": "{{input.max_ratio}}",
        "max_shift": "{{input.max_shift}}",
    }
    return _template(
        "site-regression",
        "网站复刻验收",
        "并行核对两份静态页面依赖，汇聚后比较三种视口。超出阈值时生成差异报告。",
        {
            "reference": "reference/index.html",
            "candidate": "candidate/index.html",
            "max_ratio": 0.01,
            "max_shift": 4,
        },
        [
            {"id": "reference_assets", **_tool("site.assets", path=pair["reference"]), "next": "visual_check"},
            {"id": "candidate_assets", **_tool("site.assets", path=pair["candidate"]), "next": "visual_check"},
            {
                "id": "visual_check",
                **_tool("site.regression", **pair),
                "retry": {"max": 2},
                "next": "quality_gate",
            },
            {
                "id": "quality_gate",
                "kind": "branch",
                "when": "{{visual_check.result.passed}}",
                "then": "accepted",
                "else": "evidence",
            },
            {"id": "accepted", "kind": "noop", "input": {"passed": True}},
            {"id": "evidence", **_tool("site.report", **pair)},
        ],
        {"passed": "{{quality_gate.result}}", "comparison": "{{visual_check.result}}"},
    )


def _batch():
    return _template(
        "site-batch",
        "多页面响应式巡检",
        "逐页检查三种视口的溢出与图片加载，最多十页。",
        {"pages": ["index.html", "about.html"]},
        [
            {
                "id": "responsive_pages",
                "kind": "loop",
                "over": "{{input.pages}}",
                "max": 10,
                "step": _tool("site.responsive", path="{{item}}"),
            }
        ],
        {"results": "{{responsive_pages.items}}", "truncated": "{{responsive_pages.truncated}}"},
    )


def _review():
    nodes = [
        {"id": "review_" + key, **_tool("workflow." + key, path="{{input.path}}"), "next": "summary"}
        for key in ("plan", "requirements", "lint")
    ]
    nodes.append(
        {
            "id": "summary",
            "kind": "noop",
            "input": {
                "plan": "{{review_plan.result}}",
                "requirements": "{{review_requirements.result}}",
                "lint": "{{review_lint.result}}",
            },
        }
    )
    return _template(
        "workflow-review",
        "工作流运行前检查",
        "并行检查节点依赖、所需工具和配置风险，不执行待检查的工作流。",
        {"path": "workflow.json"},
        nodes,
        {"issues": "{{review_lint.result.issues}}", "tools": "{{review_requirements.result.tools}}"},
    )


def _api():
    return _template(
        "api-regression",
        "本地 API 回归测试",
        "先检查 OpenAPI 的响应示例，校验通过后再运行本地用例。",
        {"path": "openapi.json", "cases": "cases.json"},
        [
            {
                "id": "example_review",
                **_tool("api.example_check", path="{{input.path}}"),
                "next": "valid_examples",
            },
            {
                "id": "valid_examples",
                "kind": "branch",
                "when": "len(example_review.result.issues) == 0 and example_review.result.checked > 0",
                "then": "api_report",
                "else": "fix_examples",
            },
            {"id": "api_report", **_tool("api.test_report", path="{{input.path}}", cases="{{input.cases}}")},
            {"id": "fix_examples", "kind": "noop", "input": {"issues": "{{example_review.result.issues}}"}},
        ],
        {"examples_ready": "{{valid_examples.result}}", "issues": "{{example_review.result.issues}}"},
    )


QUALITY_TEMPLATES = [_visual(), _batch(), _review(), _api()]
