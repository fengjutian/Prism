# prism-workflow-dsl

工作流定义 DSL：**解析、校验、拓扑关系、变量与条件求值、Mermaid 渲染**。
与平台无关，只 import 标准库；JSON 解析零依赖，YAML 是可选依赖（`prism-workflow-dsl[yaml]`）。

## 安装

```bash
pip install -e packages/workflow-dsl
pip install -e "packages/workflow-dsl[test]"   # pytest + ruff + mypy + PyYAML
```

## 最小用法

```python
import prism_workflow_dsl as dsl

spec = dsl.load(
    {
        "name": "weekly",
        "nodes": [
            {"id": "draft", "kind": "agent", "agent": "writer", "prompt": "写周报"},
            {"id": "gate", "kind": "branch", "when": "{{draft.length}} > 0", "then": ["yes"], "else": ["no"]},
            {"id": "yes", "kind": "noop"},
            {"id": "no", "kind": "noop"},
        ],
        "edges": [{"from": "draft", "to": "gate"}],
    }
)

print(dsl.to_mermaid(spec))

# 也可以用 JSON / YAML 文本
yaml_spec = dsl.load("nodes:\n  - {id: a, kind: noop}\n")
```

更完整的写法见 `docs/features/workflows/workflow-dsl.md`（Prism 仓库）。

## 主要 API

| 名称 | 作用 |
|---|---|
| `load(spec)` | 解析 dict / JSON / YAML，校验并返回 `WorkflowSpec` |
| `parse_text(text)` | 仅把 JSON / YAML 文本解析成 dict |
| `resolve(value, scope)` | 解析 `{{path}}` 模板；整串是变量时保留原始类型 |
| `evaluate(expression, scope)` | 条件求值（AST 白名单，无 IO） |
| `evaluate_value(expression, scope)` | 求值并返回原始类型 |
| `to_mermaid(spec)` | 渲染 Mermaid 流程图 |
| `WorkflowSpecError` | 定义不合法；宿主通常映射为 HTTP 422 |

`WorkflowSpecError` 带有 `code = "validation_error"` 与 `status_code = 422`，
`message` / `details` 与宿主错误契约一致。宿主可以注册自己的异常处理器来翻译文案，
但不要求 DSL 依赖宿主的错误类型。

## 节点类型

`agent` / `tool` / `branch` / `loop` / `approval` / `noop` / `script` / `http` /
`form` / `delay` / `subflow`。并行不设专门节点：一个节点出两条边就是并行，
一个节点进两条边就是汇聚。

## 验证

```bash
cd packages/workflow-dsl
ruff check .
mypy
pytest
```
