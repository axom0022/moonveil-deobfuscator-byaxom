from builtins import OverflowError as overflowerror, TypeError as typeerror, UnicodeDecodeError as unicodedecodeerror
import struct
from .pure import unsupported

def unpack(fmt, data, position=1):
    if not isinstance(fmt, bytes) or not isinstance(data, bytes):
        raise unsupported('unpack expects byte strings')
    try:
        fmt = fmt.decode('ascii')
    except unicodedecodeerror:
        raise unsupported('non-ASCII unpack format')
    if len(fmt) > 256:
        raise unsupported('unpack format too long')
    pos = int(position)
    if pos < 0:
        pos = len(data) + pos + 1
    if not 1 <= pos <= len(data) + 1:
        raise unsupported('unpack position outside data')
    pos -= 1
    out = []
    endian = '<'
    i = 0

    def take(n):
        nonlocal pos
        if n < 0 or pos + n > len(data):
            raise unsupported('unpack data too short')
        b = data[pos:pos + n]
        pos += n
        return b
    while i < len(fmt):
        c = fmt[i]
        i += 1
        if c.isspace():
            continue
        if c in '<>=':
            endian = '<' if c in '<=' else '>'
            continue
        if c in '!X':
            raise unsupported('unpack alignment directives unsupported')
        start = i
        while i < len(fmt) and fmt[i].isdigit():
            i += 1
        digits = fmt[start:i]
        if c in 'iIs':
            width = int(digits) if digits else 4 if c in 'iI' else 8
            if not 1 <= width <= 16:
                raise unsupported('unpack integer width outside supported range')
            n = int.from_bytes(take(width), 'little' if endian == '<' else 'big', signed=c == 'i')
            if c == 's':
                out.append(take(n))
            else:
                out.append(n)
        elif c == 'c':
            if not digits:
                raise unsupported('unpack c requires a width')
            out.append(take(int(digits)))
        elif digits:
            raise unsupported('unexpected size modifier in unpack format')
        elif c == 'z':
            end = data.find(b'\x00', pos)
            if end < 0:
                raise unsupported('unterminated unpack z string')
            out.append(take(end - pos))
            take(1)
        elif c == 'x':
            take(1)
        elif c in 'bBhHlLjJf d n'.replace(' ', ''):
            mapping = {'b': 'b', 'B': 'B', 'h': 'h', 'H': 'H', 'l': 'q', 'L': 'Q', 'j': 'q', 'J': 'Q', 'f': 'f', 'd': 'd', 'n': 'd'}
            code = mapping[c]
            size = struct.calcsize(endian + code)
            out.append(struct.unpack(endian + code, take(size))[0])
        else:
            raise unsupported('unsupported unpack format ' + c)
    return out + [pos + 1]

def pack(fmt, *values, max_bytes=4000000):
    if not isinstance(fmt, bytes):
        raise unsupported('pack expects byte-string format')
    try:
        fmt = fmt.decode('ascii')
    except unicodedecodeerror:
        raise unsupported('non-ASCII pack format')
    if len(fmt) > 256:
        raise unsupported('pack format too long')
    out = bytearray()
    endian = '<'
    i = 0
    arg = 0

    def append(data):
        if len(out) + len(data) > max_bytes:
            raise unsupported('pack output limit')
        out.extend(data)

    def take():
        nonlocal arg
        if arg >= len(values):
            raise unsupported('pack missing value')
        v = values[arg]
        arg += 1
        return v
    while i < len(fmt):
        c = fmt[i]
        i += 1
        if c.isspace():
            continue
        if c in '<>=':
            endian = '<' if c in '<=' else '>'
            continue
        if c in '!X':
            raise unsupported('pack alignment directives unsupported')
        start = i
        while i < len(fmt) and fmt[i].isdigit():
            i += 1
        digits = fmt[start:i]
        if c in 'iIs':
            width = int(digits) if digits else 4 if c in 'iI' else 8
            if not 1 <= width <= 16:
                raise unsupported('pack integer width outside supported range')
            v = take()
            if c == 's':
                if not isinstance(v, bytes):
                    raise unsupported('pack s requires bytes')
                append(len(v).to_bytes(width, 'little' if endian == '<' else 'big'))
                append(v)
            else:
                if isinstance(v, bool) or not isinstance(v, (int, float)) or int(v) != v:
                    raise unsupported('pack expects integer')
                try:
                    append(int(v).to_bytes(width, 'little' if endian == '<' else 'big', signed=c == 'i'))
                except overflowerror:
                    raise unsupported('pack integer overflow')
        elif c == 'c':
            if not digits:
                raise unsupported('pack c requires a width')
            n = int(digits)
            v = take()
            if not isinstance(v, bytes) or len(v) > n:
                raise unsupported('invalid pack c value')
            if n > max_bytes - len(out):
                raise unsupported('pack output limit')
            append(v + b'\x00' * (n - len(v)))
        elif digits:
            raise unsupported('unexpected size modifier in pack format')
        elif c == 'z':
            v = take()
            if not isinstance(v, bytes) or b'\x00' in v:
                raise unsupported('invalid pack z value')
            append(v)
            append(b'\x00')
        elif c == 'x':
            append(b'\x00')
        elif c in 'bBhHlLjJfdn':
            codes = {'b': 'b', 'B': 'B', 'h': 'h', 'H': 'H', 'l': 'q', 'L': 'Q', 'j': 'q', 'J': 'Q', 'f': 'f', 'd': 'd', 'n': 'd'}
            try:
                append(struct.pack(endian + codes[c], take()))
            except (struct.error, overflowerror, typeerror):
                raise unsupported('invalid pack number')
        else:
            raise unsupported('unsupported pack format ' + c)
    return bytes(out)
