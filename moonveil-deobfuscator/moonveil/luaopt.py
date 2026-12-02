from builtins import ArithmeticError as arithmeticerror, ValueError as valueerror, TypeError as typeerror
import math
import operator
from .luanumber import pyval


arithmetic = {
    '+': operator.add,
    '-': operator.sub,
    '*': operator.mul,
    '/': operator.truediv,
    '%': operator.mod,
    '^': operator.pow,
}


def tonum(expression):
    if not isinstance(expression, tuple) or len(expression) != 2 or expression[0] != 'num':
        return None
    try:
        value = pyval(expression[1])
        return value if math.isfinite(value) else None
    except (valueerror, arithmeticerror, typeerror):
        return None


def walk(value, transform, max_nodes=2000000):
    work = [(False, value)]
    values = []
    visited = 0
    while work:
        rebuild, current = work.pop()
        if rebuild:
            size = len(current)
            children = values[-size:] if size else []
            if size:
                del values[-size:]
            if isinstance(current, list):
                values.append(children)
            else:
                node = tuple(children)
                values.append(transform(node) if node and isinstance(node[0], str) else node)
            continue
        visited += 1
        if visited > max_nodes:
            raise valueerror('AST transformation budget exceeded')
        if isinstance(current, (tuple, list)):
            work.append((True, current))
            work.extend((False, child) for child in reversed(current))
        else:
            values.append(current)
    return values[0]


def fold(expression):
    if expression[0] == 'paren' and tonum(expression[1]) is not None:
        return expression[1]
    if expression[0] == 'un' and expression[1] == '-':
        value = tonum(expression[2])
        return expression if value is None else ('num', -value)
    if expression[0] != 'bin' or expression[1] not in arithmetic:
        return expression
    left, right = tonum(expression[2]), tonum(expression[3])
    if left is None or right is None:
        return expression
    if expression[1] == '^':
        if abs(right) > 4096 or abs(left) > 1e100:
            return expression
        left = float(left)
    try:
        result = arithmetic[expression[1]](left, right)
        if type(result) not in (float, int) or not math.isfinite(result):
            return expression
        if isinstance(result, float) and result.is_integer() and abs(result) < 9007199254740992:
            result = int(result)
        return ('num', result)
    except (arithmeticerror, valueerror):
        return expression
