from builtins import AttributeError as attributeerror, TypeError as typeerror, ValueError as valueerror
import re
from .vm import vmlimit

def install(it):
    from .vendor.moonveil_vm.luai import luafunction, luatable
    from .vendor.moonveil_vm.lemit import e_fn
    from .pure import env_type, table_type, builtin_type, closure_type, unsupported
    from .fastdecode import gsub as fast_gsub
    from .syntax import parse
    string = it.g_value.get(b'string')
    cache = {}
    identities = {}
    for library in ('string', 'table', 'bit32', 'math'):
        value = it.g_value.get(library.encode())
        if isinstance(value, luatable):
            for name, fn in value.h.items():
                if callable(fn):
                    identities[id(fn)] = library + '.' + name.decode()

    class lazytable(table_type):

        def __init__(self, t):
            super().__init__()
            self.t = t

        def get(self, k, default=None):
            if self.t.mt is not None:
                raise unsupported('metatable capture is not a constant reference')
            return convert(self.t.get(k.encode() if isinstance(k, str) else k))
    memo = {}

    def convert(v):
        if isinstance(v, luatable):
            if id(v) not in memo:
                memo[id(v)] = lazytable(v)
            return memo[id(v)]
        if callable(v) and id(v) in identities:
            return builtin_type(identities[id(v)])
        if v is None or isinstance(v, (bytes, int, float, bool)):
            return v
        raise unsupported('nonconstant callback capture')

    def specialize(fn, pattern, data, count):
        if not isinstance(fn, luafunction):
            return None
        if id(fn) not in cache:
            try:
                expression = ('function', fn.ps, fn.va, fn.body)
                node = parse('return ' + e_fn(expression)).body.body[0].values[0]
                scopes = []
                scope = fn.sc
                while scope is not None:
                    scopes.append(scope)
                    scope = scope.p
                env = env_type()

                class captures_type(env_type):

                    def get(self, key):
                        for sc in scopes:
                            if key in sc.v:
                                return convert(sc.v[key])
                        return convert(it.g_value.get(key.encode()))
                cache[id(fn)] = (fn, closure_type(node, captures_type(env)))
            except (unsupported, valueerror, typeerror, attributeerror):
                cache[id(fn)] = (fn, None)
        callback = cache[id(fn)][1]
        return fast_gsub(pattern, callback, data, count) if callback is not None else None

    def find(s, pattern, start=1, plain=False):
        if not isinstance(s, bytes) or not isinstance(pattern, bytes):
            raise unsupported('find expects bytes')
        if not plain and pattern != b'+' and any((c in b'^$()%.[]*?+-' for c in pattern)):
            raise unsupported('unsupported find pattern')
        start = int(start)
        if start < 0:
            start = len(s) + start + 1
        at = s.find(pattern, max(0, start - 1))
        return [at + 1, at + len(pattern)] if at >= 0 else [None]
    string.set(b'find', find)
    identities[id(find)] = 'string.find'

    def gmatch(s, pattern):
        if not isinstance(s, bytes) or pattern != b'.':
            raise unsupported('unsupported gmatch pattern')
        position = 0

        def advance(*args):
            nonlocal position
            if position >= len(s):
                return [None]
            value = s[position:position + 1]
            position += 1
            return [value]
        return [advance]
    string.set(b'gmatch', gmatch)
    identities[id(gmatch)] = 'string.gmatch'

    def gsub(s, pattern, repl, limit=None):
        if not isinstance(s, bytes) or not isinstance(pattern, bytes):
            raise unsupported('gsub expects bytes')
        maximum = len(s) + 1 if limit is None else max(0, int(limit))
        fast = specialize(repl, pattern, s, maximum)
        if fast is not None:
            return list(fast)
        if pattern == b'[^ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=]':
            regex = pattern
        elif pattern == b'%d%d%d?%d?%d?%d?%d?%d?':
            regex = b'[0-9][0-9][0-9]?[0-9]?[0-9]?[0-9]?[0-9]?[0-9]?'
        elif pattern and len(pattern) <= 16 and all((c == 46 for c in pattern)):
            regex = pattern
        else:
            raise unsupported('unsupported gsub pattern')
        chunks = []
        end = 0
        n = 0
        size = 0
        for match in re.finditer(regex, s, re.DOTALL):
            if n >= maximum:
                break
            if isinstance(repl, bytes):
                if b'%' in repl:
                    raise unsupported('replacement escapes unsupported')
                replacement = repl
            else:
                values = it.call(repl, [match.group()])
                replacement = values[0] if values else None
                if replacement is None or replacement is False:
                    replacement = match.group()
            if not isinstance(replacement, bytes):
                raise unsupported('non-byte gsub result')
            prefix = s[end:match.start()]
            size += len(prefix) + len(replacement)
            if size > 4000000:
                raise vmlimit('gsub output limit')
            chunks.extend((prefix, replacement))
            end = match.end()
            n += 1
        if size + len(s) - end > 4000000:
            raise vmlimit('gsub output limit')
        chunks.append(s[end:])
        return [b''.join(chunks), n]
    string.set(b'gsub', gsub)
