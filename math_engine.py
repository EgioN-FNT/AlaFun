"""Безопасный вычислитель арифметических выражений."""
from __future__ import annotations

import ast
import math
import operator
import re

ALLOWED_OPERATORS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod, ast.Pow: operator.pow,
    ast.USub: operator.neg, ast.UAdd: operator.pos,
}

def safe_log(x: float, base: float) -> int:
    if base <= 0 or base == 1 or x <= 0:
        raise ValueError("Invalid log arguments")
    return round(math.log(x, base))

ALLOWED_FUNCTIONS = {
    "sqrt": math.sqrt,
    "factorial": math.factorial,
    "log": safe_log,
}

def evaluate_expression(expr: str) -> int | None:
    expr = expr.replace("²", "**2").replace("^", "**")
    expr = re.sub(r"(\d+)!", r"factorial(\1)", expr)

    if len(expr) > 100:
        return None

    try:
        node = ast.parse(expr, mode="eval")
    except SyntaxError:
        return None

    def _eval(n):
        if isinstance(n, ast.Expression):
            return _eval(n.body)
        if isinstance(n, ast.Constant):
            if isinstance(n.value, (int, float)):
                return n.value
            raise ValueError("Invalid constant")
        if isinstance(n, ast.BinOp):
            left, right = _eval(n.left), _eval(n.right)
            op_type = type(n.op)
            if op_type not in ALLOWED_OPERATORS:
                raise ValueError("Invalid operator")
            if op_type is ast.Pow and (abs(right) > 100 or abs(left) > 10000):
                raise ValueError("Number too large")
            return ALLOWED_OPERATORS[op_type](left, right)
        if isinstance(n, ast.UnaryOp):
            operand = _eval(n.operand)
            op_type = type(n.op)
            if op_type not in ALLOWED_OPERATORS:
                raise ValueError("Invalid unary operator")
            return ALLOWED_OPERATORS[op_type](operand)
        if isinstance(n, ast.Call):
            if not isinstance(n.func, ast.Name):
                raise ValueError("Invalid function call")
            name = n.func.id
            if name not in ALLOWED_FUNCTIONS:
                raise ValueError("Function not allowed")
            args = [_eval(a) for a in n.args]
            if name == "factorial" and (args[0] < 0 or args[0] > 50):
                raise ValueError("Invalid factorial argument")
            if name == "log" and len(args) != 2:
                raise ValueError("Log requires exactly 2 arguments")
            return ALLOWED_FUNCTIONS[name](*args)
        raise ValueError("Invalid node")

    try:
        result = _eval(node)
        if isinstance(result, float):
            return int(result) if result.is_integer() else None
        if isinstance(result, int):
            return result
        return None
    except Exception:
        return None