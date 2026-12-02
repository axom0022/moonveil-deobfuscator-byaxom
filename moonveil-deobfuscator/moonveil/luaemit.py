from .pretty import block, expr
from .luanumber import prec, pyval, fmtnum
from .luafront import lex


def compact_commas(source):
    after = {item.end for item in lex(source) if item.kind == ','}
    return ''.join(char for position, char in enumerate(source) if not (position in after and char == ' '))


def normalize_numbers(value):
    if isinstance(value, tuple):
        if value and value[0] == 'num':
            return ('num', fmtnum(pyval(value[1])))
        return tuple(normalize_numbers(item) for item in value)
    if isinstance(value, list):
        return [normalize_numbers(item) for item in value]
    return value


def b_fn(statements, indent=0):
    return compact_commas(block(normalize_numbers(statements), indent))


def e_fn(expression):
    return compact_commas(expr(normalize_numbers(expression)))
