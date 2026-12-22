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


def computation_check(sentence: str, quote: str) -> str | None:
    """Return the uncomputed text to check against the quote, or None for an invalid derivation."""
    if "=" not in sentence and "＝" not in sentence:
        return sentence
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
