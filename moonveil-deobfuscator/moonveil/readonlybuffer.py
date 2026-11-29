from dataclasses import dataclass
import math, struct
from .vendor.moonveil_vm.luai import luatable, luaerror

@dataclass(frozen=True, eq=False)
class buffer:
    data: bytes

def install(it, *, max_bytes=4000000):
    library = luatable()

    def integer(value):
        if type(value) not in (int, float) or (type(value) is float and (not math.isfinite(value))) or value != int(value) or (value < 0):
            raise luaerror(b'buffer expects nonnegative integral offsets and sizes')
        return int(value)

    def data(value):
        if not isinstance(value, buffer):
            raise luaerror(b'buffer expected')
        return value.data

    def take(value, offset, length):
        raw = data(value)
        offset = integer(offset)
        length = integer(length)
        if offset > len(raw) or length > len(raw) - offset:
            raise luaerror(b'buffer access out of bounds')
        return raw[offset:offset + length]

    def fromstring(value):
        if not isinstance(value, bytes) or len(value) > max_bytes:
            raise luaerror(b'buffer string size/type limit')
        return [buffer(value)]
    library.set(b'fromstring', fromstring)
    library.set(b'tostring', lambda value: [data(value)])
    library.set(b'len', lambda value: [len(data(value))])
    library.set(b'readstring', lambda value, offset, length: [take(value, offset, length)])
    for name, fmt in [('readi8', 'b'), ('readu8', 'B'), ('readi16', 'h'), ('readu16', 'H'), ('readi32', 'i'), ('readu32', 'I'), ('readf32', 'f'), ('readf64', 'd')]:

        def read(value, offset, fmt=fmt):
            return [struct.unpack('<' + fmt, take(value, offset, struct.calcsize('<' + fmt)))[0]]
        library.set(name.encode(), read)
    it.g_value.set(b'buffer', library)
    return library
