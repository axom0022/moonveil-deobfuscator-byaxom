from builtins import ValueError as valueerror
import math
from .luafront import binding


prec = dict(binding)
unary_precedence = 11


def pyval(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    if not isinstance(value, str):
        raise valueerror('numeric spelling must be text')
    spelling = value.replace('_', '')
    if spelling.lower().startswith('0x'):
        return float.fromhex(spelling) if any(mark in spelling.lower() for mark in ('.', 'p')) else int(spelling, 16)
    if spelling.lower().startswith('0b'):
        return int(spelling, 2)
    return float(spelling) if any(mark in spelling.lower() for mark in ('.', 'e')) else int(spelling, 10)


def fmtnum(value):
    if type(value) is int:
        return str(value)
    if type(value) is not float or math.isnan(value):
        raise valueerror('unsupported numeric value')
    if math.isinf(value):
        return '(1/0)' if value > 0 else '(-1/0)'
    if value == 0 and math.copysign(1, value) < 0:
        return '-0.0'
    if value.is_integer() and abs(value) < 9007199254740992:
        return str(int(value))
    return repr(value)
