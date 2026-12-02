from builtins import UnicodeDecodeError as unicodedecodeerror, UnicodeError as unicodeerror, ValueError as valueerror
import re, unicodedata
def escaped(data):
    if not isinstance(data, bytes):
        raise valueerror('Lua byte literal requires bytes')
    pieces = ["'"]
    named = {10: '\\n', 13: '\\r', 9: '\\t', 39: "\\'", 92: '\\\\'}
    for byte in data:
        if byte in named:
            pieces.append(named[byte])
        elif 32 <= byte <= 126:
            pieces.append(chr(byte))
        else:
            pieces.append('\\' + str(byte).zfill(3))
    pieces.append("'")
    return ''.join(pieces)


def decode(token):
    if token.startswith('['):
        m = re.match('\\[(=*)\\[', token)
        if not m:
            raise valueerror('unsupported long string')
        text = token[m.end():-(len(m[1]) + 2)]
        if text.startswith('\r\n'):
            text = text[2:]
        elif text.startswith(('\n', '\r')):
            text = text[1:]
        return text.replace('\r\n', '\n').replace('\r', '\n').encode('utf-8')
    if not token or token[0] not in '"\'' or token[-1] != token[0]:
        raise valueerror('unsupported Lua string')
    text = token[1:-1]
    out = bytearray()
    i = 0
    escapes = {'a': 7, 'b': 8, 'f': 12, 'n': 10, 'r': 13, 't': 9, 'v': 11, '\\': 92, '"': 34, "'": 39}
    while i < len(text):
        c = text[i]
        i += 1
        if c != '\\':
            out.extend(c.encode('utf-8'))
            continue
        if i == len(text):
            raise valueerror('truncated escape')
        c = text[i]
        i += 1
        if c in escapes:
            out.append(escapes[c])
        elif c.isascii() and c.isdigit():
            digits = c
            while i < len(text) and len(digits) < 3 and text[i].isascii() and text[i].isdigit():
                digits += text[i]
                i += 1
            n = int(digits)
            if n > 255:
                raise valueerror('decimal escape outside byte range')
            out.append(n)
        elif c == 'x':
            raw = text[i:i + 2]
            if len(raw) != 2 or not re.fullmatch('[0-9a-fA-F]{2}', raw):
                raise valueerror('bad hex escape')
            out.append(int(raw, 16))
            i += 2
        elif c == 'z':
            while i < len(text) and text[i] in ' \t\r\n\x0b\x0c':
                i += 1
        elif c == 'u' and i < len(text) and (text[i] == '{'):
            end = text.find('}', i + 1)
            if end < 0:
                raise valueerror('bad unicode escape')
            out.extend(chr(int(text[i + 1:end], 16)).encode('utf-8'))
            i = end + 1
        elif c in '\r\n':
            if c == '\r' and i < len(text) and (text[i] == '\n'):
                i += 1
            out.append(10)
        else:
            raise valueerror('unknown string escape')
    return bytes(out)

def quote(data):
    try:
        text = data.decode('utf-8', 'strict')
    except unicodedecodeerror:
        return escaped(data)
    out = ["'"]
    for c in text:
        n = ord(c)
        if c == "'":
            out.append("\\'")
        elif c == '\\':
            out.append('\\\\')
        elif c == '\n':
            out.append('\\n')
        elif c == '\r':
            out.append('\\r')
        elif c == '\t':
            out.append('\\t')
        elif unicodedata.category(c).startswith('C') or c in '\u2028\u2029':
            out.extend(('\\%03d' % b for b in c.encode('utf-8')))
        else:
            out.append(c)
    out.append("'")
    return ''.join(out)

def readable(tree):
    changed = [0]

    def visit(n):
        if isinstance(n, tuple):
            if n and n[0] == 'index' and (n[2][0] == 'str'):
                try:
                    key = decode(n[2][1])
                    if any((b >= 128 for b in key)):
                        return ('index', visit(n[1]), ('str', escaped(key)))
                except (valueerror, unicodeerror):
                    pass
            if n and n[0] == 'str':
                try:
                    original = decode(n[1])
                    token = quote(original)
                    if decode(token) != original:
                        raise valueerror('literal roundtrip failed')
                    if token != n[1]:
                        changed[0] += 1
                    return ('str', token)
                except (valueerror, unicodeerror):
                    return n
            return tuple((visit(x) for x in n))
        if isinstance(n, list):
            return [visit(x) for x in n]
        return n
    return (visit(tree), changed[0])
