from builtins import Exception as exception

def fmtnum(x):
    if isinstance(x, float):
        if x.is_integer() and abs(x) < 1000000000000000.0:
            return str(int(x))
        return repr(x)
    return str(x)
prec = {'or': 1, 'and': 2, '<': 3, '>': 3, '<=': 3, '>=': 3, '~=': 3, '==': 3, '..': 4, '+': 6, '-': 6, '*': 7, '/': 7, '//': 7, '%': 7, '^': 9}

def pyval(s):
    if s.lower().startswith('0x'):
        return int(s, 16)
    if s.lower().startswith('0b'):
        return int(s, 2)
    f = float(s)
    return int(f) if f.is_integer() and 'e' not in s.lower() and ('.' not in s) else f

def e_fn(e, p=0):
    t = e[0]
    if t == 'num':
        v = e[1]
        if isinstance(v, str):
            v = pyval(v)
        return fmtnum(v)
    if t == 'str':
        return e[1]
    if t in ('nil', 'true', 'false'):
        return t
    if t == 'vararg':
        return '...'
    if t == 'name':
        return e[1]
    if t == 'paren':
        return '(' + e_fn(e[1]) + ')'
    if t == 'index':
        b = e_fn(e[1], 20)
        if e[1][0] in ('num', 'str', 'function', 'table', 'nil', 'true', 'false'):
            b = '(' + b + ')'
        if e[2][0] == 'str' and e[2][1][1:-1].isascii() and e[2][1][1:-1].isidentifier() and (e[2][1][1:-1] not in {'and', 'break', 'do', 'else', 'elseif', 'end', 'false', 'for', 'function', 'if', 'in', 'local', 'nil', 'not', 'or', 'repeat', 'return', 'then', 'true', 'until', 'while', 'continue'}):
            return b + '.' + e[2][1][1:-1]
        return b + '[' + e_fn(e[2]) + ']'
    if t in ('call', 'mcall'):
        base = e_fn(e[1], 20)
        if e[1][0] in ('num', 'str', 'function', 'table', 'nil', 'true', 'false'):
            base = '(' + base + ')'
        if t == 'call':
            return base + '(' + ','.join((e_fn(a) for a in e[2])) + ')'
        return base + ':' + e[2] + '(' + ','.join((e_fn(a) for a in e[3])) + ')'
    if t == 'un':
        operand = e_fn(e[2], 8)
        s = e[1] + (' ' if e[1] == 'not' or (e[1] == '-' and operand.startswith('-')) else '') + operand
        return '(' + s + ')' if p > 8 else s
    if t == 'bin':
        q = prec[e[1]]
        right = e[1] in ('..', '^')
        s = e_fn(e[2], q + 1 if right else q) + ' ' + e[1] + ' ' + e_fn(e[3], q if right else q + 1)
        return '(' + s + ')' if q < p else s
    if t == 'table':
        it = []
        for x in e[1]:
            if x[0] == 'v':
                it.append(e_fn(x[1]))
            else:
                it.append('[' + e_fn(x[1]) + ']=' + e_fn(x[2]))
        return '{' + ','.join(it) + '}'
    if t == 'function':
        return 'function(' + ','.join(e[1] + (['...'] if e[2] else [])) + ')\n' + b_fn(e[3], 1) + 'end'
    if t == 'ifexp':
        s = 'if ' + e_fn(e[1][0][0]) + ' then ' + e_fn(e[1][0][1])
        for c, a in e[1][1:]:
            s += ' elseif ' + e_fn(c) + ' then ' + e_fn(a)
        return '(' + s + ' else ' + e_fn(e[2]) + ')'
    raise exception('emit ' + t)

def b_fn(b, ind=0):
    out = []
    pad = '  ' * ind
    for s in b:
        t = s[0]
        if t == 'nop':
            continue
        if t == 'local':
            l = pad + 'local ' + ','.join(s[1])
            if s[2]:
                l += ' = ' + ','.join((e_fn(x) for x in s[2]))
            out.append(l)
        elif t == 'assign':
            out.append(pad + ','.join((e_fn(x) for x in s[1])) + ' = ' + ','.join((e_fn(x) for x in s[2])))
        elif t == 'callstat':
            out.append(pad + e_fn(s[1]))
        elif t == 'do':
            out.append(pad + 'do\n' + b_fn(s[1], ind + 1) + pad + 'end')
        elif t == 'while':
            out.append(pad + 'while ' + e_fn(s[1]) + ' do\n' + b_fn(s[2], ind + 1) + pad + 'end')
        elif t == 'repeat':
            out.append(pad + 'repeat\n' + b_fn(s[1], ind + 1) + pad + 'until ' + e_fn(s[2]))
        elif t == 'if':
            l = pad + 'if ' + e_fn(s[1][0][0]) + ' then\n' + b_fn(s[1][0][1], ind + 1)
            for c, b2 in s[1][1:]:
                l += pad + 'elseif ' + e_fn(c) + ' then\n' + b_fn(b2, ind + 1)
            if s[2] is not None:
                l += pad + 'else\n' + b_fn(s[2], ind + 1)
            out.append(l + pad + 'end')
        elif t == 'fornum':
            out.append(pad + 'for ' + s[1] + ' = ' + e_fn(s[2]) + ', ' + e_fn(s[3]) + (', ' + e_fn(s[4]) if s[4] else '') + ' do\n' + b_fn(s[5], ind + 1) + pad + 'end')
        elif t == 'forin':
            out.append(pad + 'for ' + ','.join(s[1]) + ' in ' + ','.join((e_fn(x) for x in s[2])) + ' do\n' + b_fn(s[3], ind + 1) + pad + 'end')
        elif t == 'funcstat':
            f = s[3]
            nm = '.'.join(s[1][:-1]) + (':' if s[2] else '.') + s[1][-1] if len(s[1]) > 1 else s[1][0]
            ps = f[1][1:] if s[2] else f[1]
            out.append(pad + 'function ' + nm + '(' + ','.join(ps + (['...'] if f[2] else [])) + ')\n' + b_fn(f[3], ind + 1) + pad + 'end')
        elif t == 'localfunc':
            f = s[2]
            out.append(pad + 'local function ' + s[1] + '(' + ','.join(f[1] + (['...'] if f[2] else [])) + ')\n' + b_fn(f[3], ind + 1) + pad + 'end')
        elif t == 'return':
            out.append(pad + 'return' + (' ' + ','.join((e_fn(x) for x in s[1])) if s[1] else ''))
        elif t == 'break':
            out.append(pad + 'break')
        elif t == 'continue':
            out.append(pad + 'continue')
        else:
            raise exception('stmt ' + t)
    for i, line in enumerate(out):
        if i and line.lstrip().startswith(('(', '[')):
            out[i] = pad + ';' + line[len(pad):]
    return '\n'.join(out) + ('\n' if out else '')
