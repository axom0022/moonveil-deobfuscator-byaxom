from builtins import Exception as exception
import re
tok_value = re.compile('\n (?P<ws>\\s+)\n|(?P<comment>--\\[(?P<eq>=*)\\[.*?\\](?P=eq)\\]|--[^\\n]*)\n|(?P<str>\'(?:[^\'\\\\]|\\\\.)*\'|"(?:[^"\\\\]|\\\\.)*")\n|(?P<lstr>\\[(?P<eq2>=*)\\[.*?\\](?P=eq2)\\])\n|(?P<num>0[bB][01]+|0[xX][0-9a-fA-F]+|\\d+\\.?\\d*(?:[eE][+-]?\\d+)?|\\.\\d+(?:[eE][+-]?\\d+)?)\n|(?P<id>[A-Za-z_]\\w*)\n|(?P<op>\\.\\.\\.|\\.\\.|==|~=|<=|>=|//|::|[-+*/%^#<>=(){}\\[\\];:,.])\n', re.X | re.S)

def lex(s):
    out = []
    p = 0
    while p < len(s):
        m = tok_value.match(s, p)
        if not m:
            raise exception('lex fail at %d: %r' % (p, s[p:p + 40]))
        p = m.end()
        k = m.lastgroup
        if k in ('eq', 'eq2'):
            k = 'comment' if m.group('comment') else 'lstr'
        if k == 'ws' or k == 'comment':
            continue
        out.append((k, m.group(0)))
    return out
