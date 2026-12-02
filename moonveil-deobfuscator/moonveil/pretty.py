from builtins import UnicodeError as unicodeerror, ValueError as valueerror
import re
from .luanumber import prec, fmtnum, pyval, unary_precedence
from .luatext import decode
keywords = {'and', 'break', 'do', 'else', 'elseif', 'end', 'false', 'for', 'function', 'if', 'in', 'local', 'nil', 'not', 'or', 'repeat', 'return', 'then', 'true', 'until', 'while', 'continue'}

def expr(e, level=0, parent=0):
    t = e[0]
    pad = '  ' * level
    if t == 'num':
        return e[1] if isinstance(e[1], str) else fmtnum(e[1])
    if t == 'str':
        return e[1]
    if t in ('nil', 'true', 'false'):
        return t
    if t == 'vararg':
        return '...'
    if t == 'name':
        return e[1]
    if t == 'paren':
        if e[1][0] == 'ifexp':
            return expr(e[1], level)
        return '(' + expr(e[1], level) + ')'
    if t == 'bin':
        op = e[1]
        q = prec[op]
        right = op in ('..', '^')
        text = expr(e[2], level, q + 1 if right else q) + ' ' + op + ' ' + expr(e[3], level, q if right else q + 1)
        return '(' + text + ')' if parent > q else text
    if t == 'un':
        operand = expr(e[2], level, unary_precedence)
        text = e[1] + (' ' if e[1] == 'not' or (e[1] == '-' and operand.startswith('-')) else '') + operand
        return '(' + text + ')' if parent > unary_precedence else text
    if t == 'function':
        return 'function(' + ', '.join(e[1] + (['...'] if e[2] else [])) + ')\n' + block(e[3], level + 1) + pad + 'end'
    if t == 'table':

        def field(f, ind):
            if f[0] == 'v':
                return expr(f[1], ind)
            return '[' + expr(f[1], ind) + '] = ' + expr(f[2], ind)
        fields = [field(f, level + 1) for f in e[1]]
        if not fields:
            return '{}'
        if all(('\n' not in f for f in fields)) and sum(map(len, fields)) + 2 * len(fields) < 96:
            return '{' + ', '.join((field(f, level) for f in e[1])) + '}'
        return '{\n' + ',\n'.join(('  ' * (level + 1) + f for f in fields)) + '\n' + pad + '}'
    if t == 'index':
        base = postfix(e[1], level)
        if e[2][0] == 'str':
            try:
                key = decode(e[2][1]).decode('ascii')
            except (valueerror, unicodeerror):
                key = ''
            if re.fullmatch('[A-Za-z_][A-Za-z_0-9]*', key) and key not in keywords:
                return base + '.' + key
        return base + '[' + expr(e[2], level) + ']'
    if t == 'call':
        return postfix(e[1], level) + '(' + ', '.join((expr(x, level) for x in e[2])) + ')'
    if t == 'mcall':
        return postfix(e[1], level) + ':' + e[2] + '(' + ', '.join((expr(x, level) for x in e[3])) + ')'
    if t == 'ifexp':
        text = 'if ' + expr(e[1][0][0], level) + ' then ' + expr(e[1][0][1], level)
        for c, a in e[1][1:]:
            text += ' elseif ' + expr(c, level) + ' then ' + expr(a, level)
        return '(' + text + ' else ' + expr(e[2], level) + ')'
    raise valueerror('unsupported export expression: ' + t)

def postfix(e, level):
    text = expr(e, level, 20)
    if e[0] in ('num', 'str', 'function', 'table', 'nil', 'true', 'false'):
        return '(' + text + ')'
    return text

def block(body, level=0):
    out = []
    pad = '  ' * level
    for s in body:
        t = s[0]
        if t == 'nop':
            continue
        if t == 'local':
            text = 'local ' + ', '.join(s[1])
            if s[2]:
                text += ' = ' + ', '.join((expr(e, level) for e in s[2]))
        elif t == 'assign':
            text = ', '.join((expr(e, level) for e in s[1])) + ' = ' + ', '.join((expr(e, level) for e in s[2]))
        elif t == 'update':
            text = expr(s[1], level) + ' ' + s[2] + '= ' + expr(s[3], level)
        elif t == 'label':
            text = '::' + s[1] + '::'
        elif t == 'goto':
            text = 'goto ' + s[1]
        elif t == 'callstat':
            text = expr(s[1], level)
        elif t == 'localfunc':
            fn = s[2]
            text = 'local function ' + s[1] + '(' + ', '.join(fn[1] + (['...'] if fn[2] else [])) + ')\n' + block(fn[3], level + 1) + pad + 'end'
        elif t == 'do':
            text = 'do\n' + block(s[1], level + 1) + pad + 'end'
        elif t == 'while':
            text = 'while ' + expr(s[1], level) + ' do\n' + block(s[2], level + 1) + pad + 'end'
        elif t == 'repeat':
            text = 'repeat\n' + block(s[1], level + 1) + pad + 'until ' + expr(s[2], level)
        elif t == 'if':
            text = 'if ' + expr(s[1][0][0], level) + ' then\n' + block(s[1][0][1], level + 1)
            for c, b in s[1][1:]:
                text += pad + 'elseif ' + expr(c, level) + ' then\n' + block(b, level + 1)
            if s[2] is not None:
                text += pad + 'else\n' + block(s[2], level + 1)
            text += pad + 'end'
        elif t == 'fornum':
            text = 'for ' + s[1] + ' = ' + expr(s[2], level) + ', ' + expr(s[3], level) + (', ' + expr(s[4], level) if s[4] is not None else '') + ' do\n' + block(s[5], level + 1) + pad + 'end'
        elif t == 'forin':
            text = 'for ' + ', '.join(s[1]) + ' in ' + ', '.join((expr(e, level) for e in s[2])) + ' do\n' + block(s[3], level + 1) + pad + 'end'
        elif t == 'return':
            text = 'return' + (' ' + ', '.join((expr(e, level) for e in s[1])) if s[1] else '')
        elif t in ('break', 'continue'):
            text = t
        else:
            raise valueerror('unstructured or unsupported export statement: ' + t)
        if out and text.startswith(('(', '[')):
            text = ';' + text
        out.append(pad + text)
    return '\n'.join(out) + ('\n' if out else '')
