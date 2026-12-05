"""Measure lexical memory review against manually labeled JSONL cases."""

import argparse
import json
from pathlib import Path

from pydantic import BaseModel, Field, StrictBool

from app.services.memory_store.memory import MEMORY_REVIEW_THRESHOLD, score, tokens


class Case(BaseModel):
    id: str = Field(min_length=1)
    profile: str = ""
    instructions: str = ""
    memory: str = Field(min_length=1)
    conflict: StrictBool


def evaluate(cases: list[Case], threshold: float = MEMORY_REVIEW_THRESHOLD) -> dict:
    counts = {"true_positive": 0, "true_negative": 0, "false_positive": 0, "false_negative": 0}
    errors = []
    for case in cases:
        overlap = score(tokens(case.profile + "\n" + case.instructions), case.memory)
        flagged = overlap >= threshold
        category = ("true" if flagged == case.conflict else "false") + ("_positive" if flagged else "_negative")
        counts[category] += 1
        if flagged != case.conflict:
            errors.append({"id": case.id, "category": category, "score": round(overlap, 6)})
    tp = counts["true_positive"]
    fp = counts["false_positive"]
    fn = counts["false_negative"]
    tn = counts["true_negative"]
    return {
        "threshold": threshold,
        "samples": len(cases),
        **counts,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "false_positive_rate": fp / (fp + tn) if fp + tn else None,
        "errors": errors,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--threshold", type=float, default=MEMORY_REVIEW_THRESHOLD)
    args = parser.parse_args()
    if not 0 < args.threshold <= 1:
        parser.error("threshold must be in (0, 1]")
    cases = []
    ids = set()
    with args.dataset.open(encoding="utf-8-sig") as source:
        for line_number, line in enumerate(source, 1):
            if not line.strip():
                continue
            try:
                case = Case.model_validate_json(line)
            except ValueError:
                parser.error(f"invalid sample on line {line_number}")
            if case.id in ids:
                parser.error(f"duplicate sample ID on line {line_number}")
            ids.add(case.id)
            cases.append(case)
    if not cases:
        parser.error("dataset is empty")
    print(json.dumps(evaluate(cases, args.threshold), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
