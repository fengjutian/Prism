# 知识图谱：多分辨率社区、指代消解与 GraphRAG 评测

## 多分辨率层级社区

社区摘要现在按两个分辨率生成：

- 全局摘要：`level=0`
- 粗粒度社区：`level=1`，使用全部关系
- 细粒度社区：`level=2`，只使用强度 ≥ `KNOWLEDGE_GRAPH_FINE_EDGE_THRESHOLD`（默认 7）的关系

细粒度社区的 `parent_key` 指向所属粗粒度社区。若阈值过滤后社区与粗粒度完全相同则跳过，
避免重复摘要。全局摘要的实体/关系计数只统计粗粒度社区，避免两层重复计数。

## 指代消解建议

`POST /api/v1/knowledge-bases/{base_id}/graph/coreference/suggest` 会把可见实体名交给
配置的模型，要求它只输出同义实体组：

```json
[
  {"canonical": "预算管理", "aliases": ["预算", "预算管理模块"]}
]
```

服务端只接受本次输入里出现过的名字，并去掉未知项和重复项。它只给建议，不自动合并；
合并仍走现有别名接口。实现：
`backend/app/services/knowledge_base/graph_coref.py`。

## GraphRAG 对照实验

在 backend 目录运行：

```bash
python -m evals.graphrag_compare \
  --base-id <knowledge-base-id> \
  --cases cases.json \
  --json-out result.json \
  --summary-eval
```

`cases.json`：

```json
[
  {"query": "预算审批流程", "expected_terms": ["预算", "审批"]},
  {"query": "谁负责财务", "expected_terms": ["财务负责人"]}
]
```

脚本对同一批问题比较：

- `baseline`：现有混合检索的文本片段
- `graphrag`：图谱事实 + 社区摘要 + 图谱召回片段

指标：`hit`、`expected_terms` 覆盖率（`recall`）、首个命中排名的倒数（`mrr`）、耗时。
`--summary-eval` 额外输出每个社区的实体覆盖率、关系覆盖率与长度，用于评估社区摘要质量。
`--without-communities` 可只比较事实 + 片段。

该脚本默认只测检索证据是否命中预期词，不调用 LLM 判分，因此结果可复现。加上
`--llm-judge` 后会做端到端答案质量实验：

```bash
python -m evals.graphrag_compare \
  --base-id <id> --cases cases.json --llm-judge \
  --model gpt-4o-mini --judge-model gpt-4o-mini
```

对 baseline / graphrag 两侧分别让模型只根据检索证据作答，再让评审模型输出
`correctness`、`groundedness`、`completeness`（1–5）。结果会记录每题答案、评分和耗时；
模型未配置或调用失败会写进该题的 `error`，不影响其他题。这个模式会产生额外模型调用成本，
默认关闭。实现：`backend/evals/graphrag_compare.py`。
