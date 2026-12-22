"""Metrics for labelled retrieval runs, with explicit missing-result handling."""


def retrieval_metrics(expected: dict[str, set[str]], actual: dict[str, list[str]], k: int):
    if k < 1 or not expected or not all(expected.values()):
        raise ValueError("Each query requires relevant documents and positive k")
    recall = rr = 0.0
    for query, relevant in expected.items():
        ranked = actual.get(query, [])[:k]
        recall += len(relevant.intersection(ranked)) / len(relevant)
        rr += next((1 / rank for rank, doc in enumerate(ranked, 1) if doc in relevant), 0.0)
    return {"recall_at_k": recall / len(expected), "mrr_at_k": rr / len(expected)}
