import sys, pickle, re
from .lemit import b_fn
from .passes import walk
esc = {'a': 7, 'b': 8, 'f': 12, 'n': 10, 'r': 13, 't': 9, 'v': 11, '\\': 92, '"': 34, "'": 39, '\n': 10}

def unlua(tok):
    if not tok or tok[0] not in ('"', "'", '['):
        return None
    from ...luatext import decode
    return decode(tok)

def lua(b):
    o = ["'"]
    for x in b:
        if x == 39:
            o.append("\\'")
        elif x == 92:
            o.append('\\\\')
        elif x == 10:
            o.append('\\n')
        elif x == 13:
            o.append('\\r')
        elif x == 0:
            o.append('\\000')
        elif 32 <= x < 127:
            o.append(chr(x))
        else:
            o.append('\\%03d' % x)
    o.append("'")
    return ''.join(o)

def xdec(a, k):
    return bytes((a[i] ^ k[i % len(k)] for i in range(len(a))))

def mk(name):

    def f(n):
        if n[0] == 'call' and n[1] == ('name', name) and (len(n[2]) == 2) and (n[2][0][0] == 'str') and (n[2][1][0] == 'str'):
            a = unlua(n[2][0][1])
            k = unlua(n[2][1][1])
            if a is not None and k:
                return ('str', lua(xdec(a, k)))
        return n
    return f
