#!/usr/bin/env python3
"""校验「验收口径」：文档里的能力状态必须与机器可读的验收清单一致。

**为什么需要它**：这个仓库的文档用「✅ 已实现」覆盖了「代码写完 + 单测绿」。
于是一件事在 roadmap、feature 文档、功能索引里会同时呈现三种互斥状态
（`docs/features/README.md` 写「📋 计划」、`planned-backlog.md` 写「✅ 已实现」、
`roadmap.md` 又写另一句），而机器没有任何办法发现。本门禁把验收口径变成
**可判定的数据**，让「做完没做完」不再靠人读三份文档对账。

规则：

1. `docs/acceptance/spec.json` 是**唯一来源**：每条能力登记状态、涉及文档、
   未完成的验收项，以及验收证据文件的位置。
2. 每份登记文档必须带一行机器标记
   `<!-- acceptance: <id> status: <status> -->`，并原样包含 spec 里的状态文案；
   标记里的状态与 spec 不一致 → 失败（这正是三份文档互相打架的现场）。
3. 状态与证据**强绑定**：写 `implemented` 就不许还有待验收项；
   写 `implemented_pending_env` 就必须至少有一条待验收项。
4. 验收证据文件里，每条待办要写清**状态 / 原因 / 前置条件**；
   标为已验证的还必须有**验证日期**——「口头验收」不许过。
5. spec 里登记的「禁止表述」不得再出现在该能力的文档里
   （例如「本版不做语义缓存」——能力早已落地，这句话还在）。

用法::

    python scripts/check_acceptance.py            # 打印问题清单
    python scripts/check_acceptance.py --quiet    # 只在有问题时输出

有问题时退出码为 1。
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC_PATH = ROOT / "docs" / "acceptance" / "spec.json"

# 合法的能力状态。语义：
#   implemented             实现 + 验收证据齐备
#   implemented_pending_env 实现已落地，但还有依赖真实环境的验收项没做
#   deferred                实现已落地，验收被明确暂缓（有决定，不是遗漏）
#   in_progress             开发中
#   planned                 已立项未动工
#   not_started             明确不做
STATUSES = (
    "implemented",
    "implemented_pending_env",
    "deferred",
    "in_progress",
    "planned",
    "not_started",
)

# 状态 → 可见文案。文档里必须原样出现这段中文（spec 里的 status_label），
# 免得机器状态对了、人看到的口径还是旧的。
PENDING_STATE_TEXT = {"pending": "待验证", "verified": "已验证"}

# 标记格式：`<!-- acceptance: <id> status: <status> -->`。
# 这里刻意不用 `|` 分隔字段——功能索引是 Markdown 表格，裸竖线会被当成单元格分隔符
# 把表格行劈开。
MARKER_RE = re.compile(r"<!--\s*acceptance:\s*(?P<id>[\w.-]+)\s+status:\s*(?P<status>\w+)\s*-->")
EVIDENCE_SECTION_RE = re.compile(r"^##\s+(?P<id>[\w.-]+)(?:\s*·.*)?$")
EVIDENCE_FIELD_RE = re.compile(r"^-\s*(?P<key>[^：:]+)[：:]\s*(?P<value>.*)$")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


@dataclass(frozen=True)
class Pending:
    """一条验收项。"""

    id: str
    desc: str
    state: str


@dataclass(frozen=True)
class Capability:
    """一条登记在验收清单里的能力。"""

    id: str
    title: str
    status: str
    label: str
    docs: tuple[str, ...]
    evidence: str
    pending: tuple[Pending, ...]
    forbidden_phrases: tuple[str, ...]


def load_spec(path: Path = SPEC_PATH, root: Path = ROOT) -> tuple[list[Capability], list[str]]:
    """读 spec.json，返回（能力列表，结构性问题列表）。"""
    problems: list[str] = []
    if not path.is_file():
        return [], [f"缺少验收清单 {path.name}"]

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return [], [f"{path.name}: 不是合法 JSON → {exc}"]

    if raw.get("schema_version") != 1:
        problems.append(f"{path.name}: schema_version 必须是 1")

    entries = raw.get("capabilities")
    if not isinstance(entries, list):
        return [], problems + [f"{path.name}: capabilities 必须是数组"]

    capabilities: list[Capability] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        where = f"capabilities[{index}]"
        if not isinstance(entry, dict):
            problems.append(f"{where}: 必须是对象")
            continue
        cid = str(entry.get("id", "")).strip()
        if not cid:
            problems.append(f"{where}: 缺少 id")
            continue
        if cid in seen:
            problems.append(f"{where}: id 重复 → {cid}")
            continue
        seen.add(cid)

        status = str(entry.get("status", "")).strip()
        if status not in STATUSES:
            problems.append(f"{where} ({cid}): status 非法 → {status}；可选：{'、'.join(STATUSES)}")

        label = str(entry.get("status_label", "")).strip()
        if not label:
            problems.append(f"{where} ({cid}): 缺少 status_label（文档里必须原样出现的状态文案）")

        docs = entry.get("docs")
        if not isinstance(docs, list) or not docs:
            problems.append(f"{where} ({cid}): docs 必须是非空数组")
            docs = []
        else:
            for doc in docs:
                if not (root / str(doc)).is_file():
                    problems.append(f"{where} ({cid}): 登记的文档不存在 → {doc}")

        evidence = str(entry.get("evidence", "")).strip()
        if not evidence:
            problems.append(f"{where} ({cid}): 缺少 evidence")
        elif not (root / evidence).is_file():
            problems.append(f"{where} ({cid}): 证据文件不存在 → {evidence}")

        pending: list[Pending] = []
        raw_pending = entry.get("pending", [])
        if not isinstance(raw_pending, list):
            problems.append(f"{where} ({cid}): pending 必须是数组")
        else:
            for p_index, item in enumerate(raw_pending):
                p_where = f"{where}.pending[{p_index}]"
                if not isinstance(item, dict):
                    problems.append(f"{p_where}: 必须是对象")
                    continue
                pid = str(item.get("id", "")).strip()
                state = str(item.get("state", "")).strip()
                if not pid:
                    problems.append(f"{p_where}: 缺少 id")
                    continue
                if state not in PENDING_STATE_TEXT:
                    problems.append(f"{p_where} ({cid}): state 非法 → {state}；可选：pending / verified")
                    continue
                pending.append(
                    Pending(id=pid, desc=str(item.get("desc", "")).strip(), state=state),
                )

        capabilities.append(
            Capability(
                id=cid,
                title=str(entry.get("title", "")).strip(),
                status=status,
                label=label,
                docs=tuple(str(d) for d in docs),
                evidence=evidence,
                pending=tuple(pending),
                forbidden_phrases=tuple(str(p) for p in entry.get("forbidden_phrases", []) or []),
            ),
        )

    return capabilities, problems


def parse_evidence(path: Path) -> dict[str, dict[str, str]]:
    """解析证据文件：{验收项 id: {字段: 值}}。

    证据文件的格式::

        ## <验收项 id> · <标题>

        - 状态：待验证
        - 原因：……
        - 前置：……
    """
    if not path.is_file():
        return {}
    sections: dict[str, dict[str, str]] = {}
    current: str | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        heading = EVIDENCE_SECTION_RE.match(line.strip())
        if heading:
            current = heading.group("id")
            sections.setdefault(current, {})
            continue
        if current is None:
            continue
        field = EVIDENCE_FIELD_RE.match(line.strip())
        if field:
            sections[current][field.group("key").strip()] = field.group("value").strip()
    return sections


def check_status_against_pending(capability: Capability) -> list[str]:
    """状态与验收项必须自洽：说「已实现」就不许还挂着待验收项。"""
    problems: list[str] = []
    pending_states = {item.state for item in capability.pending}
    if capability.status == "implemented" and "pending" in pending_states:
        problems.append(
            f"{capability.id}: 状态是 implemented，但还有待验收项 "
            f"（{[i.id for i in capability.pending if i.state == 'pending']}）——"
            "要么把验收项验完，要么把状态改成 implemented_pending_env",
        )
    if capability.status == "implemented_pending_env" and "pending" not in pending_states:
        problems.append(
            f"{capability.id}: 状态是 implemented_pending_env，但没有任何待验收项——"
            "要么验完改成 implemented，要么把状态改回别的",
        )
    if capability.status == "deferred" and not capability.pending:
        problems.append(
            f"{capability.id}: 状态是 deferred，必须挂至少一条待验收项——暂缓也要写清欠的是哪一条",
        )
    if capability.status in {"planned", "not_started", "in_progress"}:
        # 没做完的东西不可能「已验收」：这类能力挂的验收项必须都还是待办。
        verified = [i.id for i in capability.pending if i.state == "verified"]
        if verified:
            problems.append(
                f"{capability.id}: 状态是 {capability.status}，验收项却标成了已验证 → {verified}",
            )
    return problems


def check_evidence_file(capability: Capability, root: Path = ROOT) -> list[str]:
    """证据文件里，每条验收项要写清状态、原因、前置；已验证的还要有日期。"""
    problems: list[str] = []
    evidence_path = root / capability.evidence
    sections = parse_evidence(evidence_path)
    if capability.status == "implemented":
        # 声称「已实现」的能力，证据文件必须给出结论与验收时间，
        # 否则「已实现」只是又一次没有依据的断言。
        if not evidence_path.is_file():
            problems.append(f"{capability.id}: 证据文件不存在 → {capability.evidence}")
            return problems
        text = evidence_path.read_text(encoding="utf-8")
        if "验收结论" not in text:
            problems.append(f"{capability.id}: 证据文件缺「验收结论」 → {capability.evidence}")
        if not DATE_RE.search(text):
            problems.append(
                f"{capability.id}: 状态是 implemented，但证据文件里没有验收时间 → {capability.evidence}",
            )
    for item in capability.pending:
        section = sections.get(item.id)
        if section is None:
            problems.append(f"{capability.id}: 证据文件缺验收项 → {item.id}（{capability.evidence}）")
            continue
        state_text = section.get("状态", "")
        expected_text = PENDING_STATE_TEXT[item.state]
        if state_text != expected_text:
            problems.append(
                f"{capability.id}/{item.id}: 证据文件写「状态：{state_text or '（空）'}」，"
                f"spec 里是 {item.state}（应为「{expected_text}」）",
            )
        for required in ("原因", "前置"):
            if not section.get(required):
                problems.append(f"{capability.id}/{item.id}: 证据文件缺「{required}」")
        verified_at = section.get("验证时间", "")
        if item.state == "verified" and not DATE_RE.search(verified_at):
            problems.append(
                f"{capability.id}/{item.id}: 标为已验证却没有验证日期"
                f"（「验证时间：{verified_at or '（空）'}」）——口头验收不算",
            )
        if item.state == "pending" and verified_at:
            problems.append(
                f"{capability.id}/{item.id}: 标为待验证却写了验证时间 → {verified_at}",
            )
    known = set(sections) - {item.id for item in capability.pending}
    for extra in sorted(known):
        problems.append(f"{capability.id}: 证据文件里有 spec 没登记的验收项 → {extra}")
    return problems


def check_doc_markers(capability: Capability, root: Path = ROOT) -> list[str]:
    """每份登记文档都要带机器标记，且标记里的状态与 spec 一致。"""
    problems: list[str] = []
    for doc in capability.docs:
        path = root / doc
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        markers = MARKER_RE.findall(text)
        # roadmap 与功能索引这类文档同时登记多条能力，只看**本能力**的标记。
        mine = [(cid, status) for cid, status in markers if cid == capability.id]
        if not mine:
            problems.append(
                f"{capability.id}: 文档缺少机器标记 → {doc}"
                f"（应有 <!-- acceptance: {capability.id} status: {capability.status} -->）",
            )
            continue
        wrong = sorted({status for _, status in mine if status != capability.status})
        if wrong:
            problems.append(
                f"{capability.id}: 文档写的状态与清单不一致 → {doc}（文档：{wrong}；清单：{capability.status}）",
            )
        if capability.label and capability.label not in text:
            problems.append(
                f"{capability.id}: 文档里没有状态文案「{capability.label}」 → {doc}",
            )
    return problems


def check_forbidden_phrases(capability: Capability, root: Path = ROOT) -> list[str]:
    """登记过的「禁止表述」不许再出现（能力早已落地，旧口径还在）。"""
    problems: list[str] = []
    for doc in capability.docs:
        path = root / doc
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        for phrase in capability.forbidden_phrases:
            if phrase and phrase in text:
                problems.append(
                    f"{capability.id}: 文档里还有过时的否定表述「{phrase}」 → {doc}",
                )
    return problems


def run(root: Path = ROOT, spec_path: Path | None = None) -> list[tuple[str, list[str]]]:
    capabilities, problems = load_spec(spec_path or (root / "docs" / "acceptance" / "spec.json"), root)
    results: list[tuple[str, list[str]]] = [("清单结构", problems)]
    for capability in capabilities:
        items: list[str] = []
        items += check_status_against_pending(capability)
        items += check_evidence_file(capability, root)
        items += check_doc_markers(capability, root)
        items += check_forbidden_phrases(capability, root)
        results.append((f"能力 · {capability.title or capability.id}", items))
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="校验文档里的验收口径与机器清单是否一致")
    parser.add_argument("--quiet", action="store_true", help="只在有问题时输出")
    args = parser.parse_args()

    results = run()
    total = sum(len(items) for _, items in results)
    if total == 0:
        if not args.quiet:
            print("验收口径一致：清单结构、状态自洽、证据与跨文档标记全部通过")
        return 0

    for name, items in results:
        if not items:
            continue
        print(f"\n[{name}] {len(items)} 个问题")
        for item in items:
            print(f"  - {item}")
    print(f"\n共 {total} 个问题")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
