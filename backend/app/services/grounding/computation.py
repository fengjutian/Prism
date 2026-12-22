"""Bounded exact arithmetic; model text is never executed."""

import ast
import operator
import re
from fractions import Fraction

OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
DECIMAL = re.compile(r"\d+(?:\.\d+)?")
EQUATION = re.compile(r"(?<![A-Za-z0-9_.])([\d.()+*/^×÷−% \t-]+(?:[=＝][\d.()+*/^×÷−% \t-]+)+)")


def exact(expression: str) -> Fraction:
    expression = expression.strip().translate(str.maketrans("×÷−", "*/-")).replace("^", "**")
    expression = re.sub(r"(\d+(?:\.\d+)?)%", r"(\1/100)", expression)
    if len(expression) > 240 or not re.fullmatch(r"[0-9.()+*/ -]+", expression):
        raise ValueError("Unsupported arithmetic")
    root = ast.parse(expression, mode="eval")
    if sum(1 for _ in ast.walk(root)) > 100:
        raise ValueError("Expression too complex")

    def visit(node):
        if isinstance(node, ast.Constant):
            value = ast.get_source_segment(expression, node) or ""
            if not DECIMAL.fullmatch(value):
                raise ValueError("Decimal input required")
            return Fraction(value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub | ast.UAdd):
            return (-1 if isinstance(node.op, ast.USub) else 1) * visit(node.operand)
        if not isinstance(node, ast.BinOp):
            raise ValueError("Unsupported operand")
        left, right = visit(node.left), visit(node.right)
        if isinstance(node.op, ast.Pow):
            if right.denominator != 1 or abs(right) > 16:
                raise ValueError("Exponent outside bounds")
            result = left ** int(right)
        else:
            op = OPS.get(type(node.op))
            if not op:
                raise ValueError("Unsupported operator")
            result = op(left, right)
        if max(result.numerator.bit_length(), result.denominator.bit_length()) > 2048:
            raise ValueError("Result outside bounds")
        return result

    return visit(root.body)


PARITY = re.compile(
    r"(?:因为|已知|由于)([a-z])是([奇偶])数[,，且]([a-z])是([奇偶])数[,，]"
    r"(?:所以|因此|故)([a-z])([+加减乘×*-])([a-z])是([奇偶])数"
)
VALUE = r"-?\d+(?:\.\d+)?%?"
STEP = re.compile(rf"(?:再|然后|接着)?(加上?|减去?|乘以?|除以)({VALUE})(?:等于|得到|得|为)({VALUE})")


def verbal_proof(sentence: str, quote: str) -> str | None:
    """Verify complete derivations only. Never infer a missing premise."""
    text = re.sub(r"\s+", "", sentence).rstrip("。")
    if match := PARITY.fullmatch(text):
        a, p, b, q, x, op, y, conclusion = match.groups()
        premises = re.sub(r"\s+", "", quote)
        facts = re.findall(r"(?:^|[,，。；;且]|已知)([a-z])是([奇偶])数(?=$|[,，。；;且])", premises)
        if a == b or (x, y) != (a, b) or {(v, k) for v, k in facts if v in (a, b)} != {(a, p), (b, q)}:
            return None
        odd = (p == q == "奇") if op in "乘×*" else p != q
        return "" if odd == (conclusion == "奇") else None
    if ("是奇数" in text or "是偶数" in text) and re.search("所以|因此|故", text):
        return None
    start = re.match(rf"(?:因为|先|已知)?({VALUE})(?=(?:加上?|减去?|乘以?|除以)-?\d)", text)
    if not start:
        return sentence
    if len(text) > 512:
        return None
    value = exact(start[1])
    inputs = [start[1]]
    for part in re.split("[,，]", text[start.end() :]):
        step = STEP.fullmatch(part)
        if not step:
            return None
        op = {"加": operator.add, "减": operator.sub, "乘": operator.mul, "除": operator.truediv}[step[1][0]]
        value = op(value, exact(step[2]))
        if value != exact(step[3]):
            return None
        inputs.append(step[2])
    return "，".join(inputs)


def computation_check(sentence: str, quote: str) -> str | None:
    """Return the uncomputed text to check against the quote, or None for an invalid derivation."""
    if "=" not in sentence and "＝" not in sentence:
        try:
            return verbal_proof(sentence, quote)
        except (ArithmeticError, SyntaxError, ValueError, RecursionError):
            return None
    if len(sentence) > 1024:
        return None

    def verify(match):
        parts = re.split("[=＝]", match[1].rstrip(". "))
        value = exact(parts[0])
        if any(exact(part) != value for part in parts[1:]):
            raise ValueError("Calculation mismatch")
        return parts[0]

    try:
        rest = EQUATION.sub(verify, sentence)
        if re.search(r"[=＝]", rest):
            return None
        return rest
    except (ArithmeticError, SyntaxError, ValueError, RecursionError):
        return None
