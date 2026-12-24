"""Deterministic checks over authorized snippets and moderated tool results."""

import hashlib
import json
import re
from collections import Counter

from app.core.config import settings
from app.core.tenancy import current_tenant
from app.services.grounding.computation import computation_check

LABEL = re.compile(r"\[([A-Za-z]*\d+)\]")
NUMBER = re.compile(r"[-+]?\d+(?:,\d{3})*(?:\.\d+)?(?:%|％|万元|元|美元|天|小时|公斤|万|亿)?")
ACTION = re.compile(
    r"已(?:经)?(?:成功)?(?:发送|提交|受理|送达|到账|删除|付款|支付|转账|审批|批准|完成|执行|修改)|"
    r"(?:发送|删除|付款|支付|转账|审批|执行)成功|\b(?:sent|delivered|deleted|paid|approved|transferred)\b",
    re.I,
)
LIVE = re.compile(r"实时|当前库存|余额|订单状态|交易金额|\b(?:balance|inventory|order status)\b", re.I)
OPERATE = re.compile(r"发送邮件|删除|付款|转账|审批|\b(?:send|delete|pay|approve)\b", re.I)
POLICY = re.compile(r"制度|规定|政策|年假|\bpolicy\b", re.I)


def risk_level(question: str, draft: str, minimum: int) -> int:
    if ACTION.search(draft) or OPERATE.search(question):
        return 4
    if LIVE.search(question + " " + draft):
        return max(3, minimum)
    if POLICY.search(question):
        return max(2, minimum)
    return max(minimum, 0 if re.search("创作|写诗|头脑风暴", question) else 1)


def split_claims(answer: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[。！？!?；;])|(?<=\.)\s+|\n+", answer) if s.strip()]


def numbers(text: str):
    return Counter(n.replace(",", "").replace("％", "%") for n in NUMBER.findall(LABEL.sub("", text)))


def numeric_error(sentence, quote):
    inputs = computation_check(LABEL.sub("", sentence), quote)
    if inputs is None:
        return "calculation"
    if inputs != LABEL.sub("", sentence):
        inputs = re.sub(r"(?<=[0-9)])\s*[+-]", " ", inputs)
    return "number" if numbers(inputs) - numbers(quote) else ""


def collect_receipt(state, outcome, content: str):
    if not outcome.invocation_id:
        return
    receipt = {"name": outcome.tool_name, "id": outcome.invocation_id, "status": outcome.status}
    state.tool_receipts.append(receipt)
    allowed = settings.grounding_tools.get(current_tenant(), {}).get(state.agent.id, [])
    if outcome.tool_name not in allowed or not outcome.allowed or outcome.status != "succeeded":
        return
    try:
        payload = json.loads(content)
    except ValueError:
        return
    if not isinstance(payload, dict) or payload.get("status") != "succeeded":
        return
    result = payload.get("result")
    if not isinstance(result, dict) or not result:
        return
    label = f"T{len(state.tool_receipts)}"
    receipt["label"] = label
    # Only explicit business confirmations can support claims about completed actions.
    if all(isinstance(result.get(k), str) and result[k].strip() for k in ("receipt_id", "target", "operation")):
        receipt["confirmation"] = str(result.get("delivery_status", ""))
    state.review_evidence[label] = json.dumps(result, ensure_ascii=False, sort_keys=True)


def validate_claims(answer, verdicts, evidence, receipts, risk):
    labels = list(evidence)
    claims = split_claims(answer)
    checks = []
    rendered = []
    for sentence, v in zip(claims, verdicts, strict=True):
        idx = v["source"]
        label = labels[idx] if isinstance(idx, int) and 0 <= idx < len(labels) else ""
        cited = LABEL.findall(sentence)
        reason = ""
        receipt = next((r for r in receipts if label and r.get("label") == label), None)
        if v["verdict"] == "supported":
            if not label or not v["quote"].strip() or v["quote"] not in evidence[label]:
                reason = "quote"
            elif any(x != label for x in cited):
                reason = "citation"
            elif mismatch := numeric_error(sentence, v["quote"]):
                reason = mismatch
            elif risk >= 3 and not receipt:
                reason = "live_data"
            elif ACTION.search(sentence) or risk >= 4:
                status = receipt.get("confirmation") if receipt else None
                required = "completed"
                if re.search(r"送达|delivered", sentence, re.I):
                    required = "delivered"
                elif re.search(r"受理|提交", sentence):
                    required = "accepted"
                elif re.search(r"发送|sent\b", sentence, re.I):
                    required = "sent"
                result = json.loads(evidence[label]) if receipt else {}
                operation = result.get("operation", "")
                expected = {
                    "send": r"发送|送达|\b(?:sent|delivered)\b",
                    "delete": r"删除|\bdeleted\b",
                    "pay": r"付款|支付|\bpaid\b",
                    "transfer": r"转账|\btransferred\b",
                    "approve": r"审批|批准|\bapproved\b",
                }
                if status != required or any(
                    re.search(pattern, sentence, re.I) and operation != action
                    for action, pattern in expected.items()
                ):
                    reason = "receipt"
                elif required != "accepted" and result.get("target", "") not in sentence:
                    reason = "target"
            if reason:
                v["verdict"] = "unsupported"
        checks.append(
            {
                "sentence": v["sentence"],
                "verdict": v["verdict"],
                "label": label,
                "reason": reason,
                "numeric": bool(numbers(sentence)),
                "cited": bool(cited),
                "sha256": hashlib.sha256(evidence[label].encode()).hexdigest() if label else "",
            }
        )
        if risk >= 2 and not cited and label and not label.startswith("T"):
            pos = len(sentence.rstrip("。！？.!?；;"))
            sentence = sentence[:pos] + f" [{label}]" + sentence[pos:]
        rendered.append(sentence)
    return checks, answer if rendered == claims else "\n".join(rendered)
