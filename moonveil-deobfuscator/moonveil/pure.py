from builtins import Exception as exception, TypeError as typeerror, ValueError as valueerror
from dataclasses import dataclass
import math
from . import luaast as n_value

class unsupported(exception):
    pass

class limit_type(unsupported):
    pass

class return_type(exception):

    def __init__(self, values):
        self.values = values

class break_type(exception):
    pass

class continue_type(exception):
    pass

class stopcall(unsupported):
    pass

@dataclass
class multi_type:
    values: list

class table_type(dict):

    def length(self):
        i = 0
        while i + 1 in self:
            i += 1
        return i

class env_type:

    def __init__(self, parent=None):
        self.data = {}
        self.parent = parent

    def get(self, key):
        if key in self.data:
            return self.data[key]
        if self.parent:
            return self.parent.get(key)
        raise unsupported('unknown global: ' + key)

    def put(self, key, value, local=False):
        if local or key in self.data or (not self.parent):
            self.data[key] = value
        else:
            self.parent.put(key, value)

@dataclass
class closure_type:
    node: object
    env: env_type

@dataclass
class builtin_type:
    name: str

def first(x):
    return x.values[0] if isinstance(x, multi_type) and x.values else None if isinstance(x, multi_type) else x

def truth(x):
    return x is not None and x is not False

def string(x):
    if isinstance(x, bytes):
        return x
    if isinstance(x, str):
        return x.encode()
    if isinstance(x, (int, float)):
        return str(int(x) if int(x) == x else x).encode()
    raise unsupported('not a constant string')

def key(x):
    return x.decode('ascii') if isinstance(x, bytes) and x.isascii() else x

def constant_bytes(node):
    raw = node.raw
    if node.delimiter == n_value.stringdelimiter.double_square:
        raw = raw.replace('\r\n', '\n').replace('\r', '\n')
        if raw.startswith('\n'):
            raw = raw[1:]
        return raw.encode('utf-8')
    out = bytearray()
    i = 0
    escapes = {'a': 7, 'b': 8, 'f': 12, 'n': 10, 'r': 13, 't': 9, 'v': 11, '\\': 92, '"': 34, "'": 39}
    while i < len(raw):
        c = raw[i]
        i += 1
        if c != '\\':
            out.extend(c.encode('utf-8'))
            continue
        if i >= len(raw):
            raise unsupported('unterminated string escape')
        c = raw[i]
        i += 1
        if c in escapes:
            out.append(escapes[c])
        elif c.isdigit() and c.isascii():
            digits = c
            while i < len(raw) and len(digits) < 3 and (raw[i] in '0123456789'):
                digits += raw[i]
                i += 1
            out.append(int(digits))
        elif c == 'x':
            out.append(int(raw[i:i + 2], 16))
            i += 2
        elif c == 'z':
            while i < len(raw) and raw[i].isspace():
                i += 1
        elif c == 'u' and i < len(raw) and (raw[i] == '{'):
            end = raw.index('}', i)
            out.extend(chr(int(raw[i + 1:end], 16)).encode('utf-8'))
            i = end + 1
        elif c in '\r\n':
            if c == '\r' and i < len(raw) and (raw[i] == '\n'):
                i += 1
            out.append(10)
        else:
            raise unsupported('unsupported string escape')
    return bytes(out)

class evaluator:

    def __init__(self, budget=200000):
        self.remaining = budget
        self.depth = 0
        self.no_calls = False
        self.root = env_type()
        self.root.data['...'] = []
        self.root.data.update({'string': table_type({k: builtin_type('string.' + k) for k in ['byte', 'char', 'sub', 'rep', 'reverse', 'len', 'find', 'gsub', 'unpack']}), 'bit32': table_type({k: builtin_type('bit32.' + k) for k in ['band', 'bor', 'bxor', 'bnot', 'btest', 'lshift', 'rshift', 'arshift', 'lrotate', 'rrotate', 'extract']}), 'table': table_type({'concat': builtin_type('table.concat'), 'unpack': builtin_type('unpack'), 'create': builtin_type('table.create'), 'pack': builtin_type('table.pack')}), 'math': table_type({'floor': builtin_type('math.floor'), 'abs': builtin_type('math.abs')}), 'select': builtin_type('select'), 'unpack': builtin_type('unpack'), 'tonumber': builtin_type('tonumber'), 'tostring': builtin_type('tostring'), 'type': builtin_type('type'), 'getfenv': builtin_type('getfenv')})
        globals_table = table_type(self.root.data)
        globals_table['_G'] = globals_table
        globals_table['_ENV'] = globals_table
        self.root.data['_G'] = globals_table
        self.root.data['_ENV'] = globals_table

    def tick(self):
        self.remaining -= 1
        if self.remaining < 0:
            raise limit_type('decoder instruction budget exceeded')

    def index(self, obj, idx):
        idx = key(idx)
        if isinstance(obj, table_type):
            return obj.get(idx)
        if isinstance(obj, bytes) and isinstance(idx, str):
            return self.root.get('string').get(idx)
        raise unsupported('index on unsupported value')

    def exprs(self, nodes, env):
        out = []
        for i, n in enumerate(nodes):
            v = self.expr(n, env)
            if i == len(nodes) - 1 and isinstance(v, multi_type):
                out.extend(v.values)
            else:
                out.append(first(v))
        return out

    def expr(self, n, env):
        self.tick()
        if getattr(n, '_luau_ifexpr', False):
            branch = n.args[1] if truth(first(self.expr(n.args[0], env))) else n.args[2]
            return first(self.expr(branch, env))
        t = type(n).__name__
        if t == 'number':
            return n.n
        if t == 'string':
            return constant_bytes(n)
        if t == 'trueexpr':
            return True
        if t == 'falseexpr':
            return False
        if t == 'nil':
            return None
        if t == 'name':
            return env.get(n.id)
        if t in ('dots', 'varargs'):
            return multi_type(env.get('...'))
        if t == 'index':
            idx = n.idx.id if n.notation == n_value.indexnotation.dot else first(self.expr(n.idx, env))
            return self.index(first(self.expr(n.value, env)), idx)
        if t in ('anonymousfunction', 'function', 'localfunction'):
            return closure_type(n, env)
        if t == 'table':
            tab = table_type()
            i = 1
            for f in n.fields:
                if f.key is None:
                    k = i
                    i += 1
                elif isinstance(f.key, n_value.name) and (not f.between_brackets):
                    k = f.key.id
                else:
                    k = key(first(self.expr(f.key, env)))
                tab[k] = first(self.expr(f.value, env))
            return tab
        if t == 'andloop':
            a = first(self.expr(n.left, env))
            return first(self.expr(n.right, env)) if truth(a) else a
        if t == 'orloop':
            a = first(self.expr(n.left, env))
            return a if truth(a) else first(self.expr(n.right, env))
        if t in ('uminusop', 'ulnotop', 'ulengthop', 'ubnotop'):
            a = first(self.expr(n.operand, env))
            if t == 'uminusop':
                return -a
            if t == 'ulnotop':
                return not truth(a)
            if t == 'ubnotop':
                return ~int(a)
            return a.length() if isinstance(a, table_type) else len(a)
        if hasattr(n, 'left') and hasattr(n, 'right'):
            a, b = (first(self.expr(n.left, env)), first(self.expr(n.right, env)))
            if t == 'addop':
                return a + b
            if t == 'subop':
                return a - b
            if t == 'multop':
                return a * b
            if t == 'floatdivop':
                return a / b
            if t == 'floordivop':
                return a // b
            if t == 'modop':
                return a % b
            if t == 'expoop':
                if abs(b) > 1024:
                    raise limit_type('exponent too large')
                return a ** b
            if t == 'eqtoop':
                return a == b
            if t == 'noteqtoop':
                return a != b
            if t == 'lessthanop':
                return a < b
            if t == 'lessoreqthanop':
                return a <= b
            if t == 'greaterthanop':
                return a > b
            if t == 'greateroreqthanop':
                return a >= b
            if t == 'concat':
                v = string(a) + string(b)
                if len(v) > 4000000:
                    raise limit_type('string limit')
                return v
            if t == 'bandop':
                return int(a) & int(b)
            if t == 'borop':
                return int(a) | int(b)
            if t == 'bxorop':
                return int(a) ^ int(b)
        if t == 'call':
            if self.no_calls:
                raise stopcall('stopped before helper invocation')
            return self.call(first(self.expr(n.func, env)), self.exprs(n.args, env))
        if t == 'invoke':
            if self.no_calls:
                raise stopcall('stopped before helper invocation')
            obj = first(self.expr(n.source, env))
            fn = self.index(obj, n.func.id)
            return self.call(fn, [obj] + self.exprs(n.args, env))
        raise unsupported('unsupported expression ' + t)

    def assign(self, n, v, env, local=False):
        if isinstance(n, n_value.name):
            env.put(n.id, v, local)
        elif isinstance(n, n_value.index):
            obj = first(self.expr(n.value, env))
            idx = n.idx.id if n.notation == n_value.indexnotation.dot else key(first(self.expr(n.idx, env)))
            if not isinstance(obj, table_type):
                raise unsupported('write outside constant table')
            obj[idx] = v
        else:
            raise unsupported('unsupported assignment')

    def block(self, block, env):
        for n in block.body:
            self.stmt(n, env)

    def stmt(self, n, env):
        self.tick()
        if getattr(n, '_luau_continue', False):
            raise continue_type()
        t = type(n).__name__
        if getattr(n, '_compound_op', None):
            target = n.targets[0]
            op = n._compound_op
            if isinstance(target, n_value.name):
                old = env.get(target.id)
                obj = None
                idx = target.id
            elif isinstance(target, n_value.index):
                obj = first(self.expr(target.value, env))
                idx = target.idx.id if target.notation == n_value.indexnotation.dot else key(first(self.expr(target.idx, env)))
                if not isinstance(obj, table_type):
                    raise unsupported('compound write outside constant table')
                old = obj.get(idx)
            else:
                raise unsupported('invalid compound target')
            right = first(self.expr(n.values[0], env))
            if op == '+':
                value = old + right
            elif op == '-':
                value = old - right
            elif op == '*':
                value = old * right
            elif op == '/':
                value = old / right
            elif op == '//':
                value = old // right
            elif op == '%':
                value = old % right
            elif op == '^':
                if abs(right) > 1024:
                    raise limit_type('exponent too large')
                value = old ** right
            elif op == '..':
                value = string(old) + string(right)
                if len(value) > 4000000:
                    raise limit_type('string limit')
            else:
                raise unsupported('unknown compound operator')
            if obj is None:
                env.put(idx, value)
            else:
                obj[idx] = value
        elif t in ('assign', 'localassign'):
            vals = self.exprs(n.values, env)
            for i, k in enumerate(n.targets):
                self.assign(k, vals[i] if i < len(vals) else None, env, t == 'localassign')
        elif t in ('ifnode', 'elseif'):
            if truth(first(self.expr(n.test, env))):
                self.block(n.body, env)
            elif n.orelse:
                if isinstance(n.orelse, n_value.block):
                    self.block(n.orelse, env)
                else:
                    self.stmt(n.orelse, env)
        elif t == 'whileloop':
            while truth(first(self.expr(n.test, env))):
                self.tick()
                try:
                    self.block(n.body, env)
                except break_type:
                    break
                except continue_type:
                    pass
        elif t == 'repeatloop':
            while True:
                self.tick()
                try:
                    self.block(n.body, env)
                except break_type:
                    break
                except continue_type:
                    pass
                if truth(first(self.expr(n.test, env))):
                    break
        elif t == 'fornum':
            a, b = (first(self.expr(n.start, env)), first(self.expr(n.stop, env)))
            step = n.step if isinstance(n.step, (int, float)) else first(self.expr(n.step, env)) if n.step else 1
            if step == 0:
                raise unsupported('zero step')
            i = a
            while i <= b if step > 0 else i >= b:
                self.tick()
                env.put(n.target.id, i, True)
                try:
                    self.block(n.body, env)
                except break_type:
                    break
                except continue_type:
                    pass
                i += step
        elif t == 'returnnode':
            raise return_type(self.exprs(n.values, env))
        elif t == 'breaknode':
            raise break_type()
        elif t in ('call', 'invoke'):
            self.expr(n, env)
        elif t in ('localfunction', 'function'):
            if not isinstance(n.name, n_value.name):
                raise unsupported('complex function definition')
            env.put(n.name.id, closure_type(n, env), t == 'localfunction')
        elif t == 'donode':
            self.block(n.body, env)
        elif t == 'semicolon':
            pass
        else:
            raise unsupported('unsupported statement ' + t)

    def call(self, fn, args):
        self.tick()
        if isinstance(fn, builtin_type):
            return self.builtin(fn.name, args)
        if not isinstance(fn, closure_type):
            raise unsupported('not a pure helper function')
        self.depth += 1
        if self.depth > 80:
            self.depth -= 1
            raise limit_type('helper recursion limit')
        env = env_type(fn.env)
        i = 0
        for arg in fn.node.args:
            if isinstance(arg, (n_value.varargs, n_value.dots)):
                env.data['...'] = args[i:]
                break
            env.data[arg.id] = args[i] if i < len(args) else None
            i += 1
        env.data.setdefault('...', [])
        try:
            self.block(fn.node.body, env)
            return multi_type([])
        except return_type as r:
            return multi_type(r.values)
        finally:
            self.depth -= 1

    def builtin(self, name, a):
        self.tick()
        if name.startswith('bit32.'):
            op = name.split('.')[1]
            xs = [int(v) & 4294967295 for v in a]
            if op == 'bnot':
                return ~xs[0] & 4294967295
            if op in ('band', 'bor', 'bxor', 'btest'):
                v = 4294967295 if op in ('band', 'btest') else 0
                for x in xs:
                    v = v & x if op in ('band', 'btest') else v | x if op == 'bor' else v ^ x
                return v != 0 if op == 'btest' else v
            if op == 'extract':
                return xs[0] >> xs[1] & (1 << (xs[2] if len(xs) > 2 else 1)) - 1
            shift = int(a[1])
            x = xs[0]
            if op in ('lrotate', 'rrotate'):
                shift %= 32
                return (x << shift | x >> 32 - shift) & 4294967295 if op == 'lrotate' else (x >> shift | x << 32 - shift) & 4294967295
            if op == 'arshift' and shift >= 0:
                signed = x if x < 2147483648 else x - 4294967296
                return signed >> min(shift, 32) & 4294967295
            if op == 'arshift':
                return x << min(-shift, 32) & 4294967295
            if abs(shift) >= 32:
                return 0
            if op == 'lshift':
                return x << shift & 4294967295 if shift >= 0 else x >> -shift
            if op == 'rshift':
                return x >> shift if shift >= 0 else x << -shift & 4294967295
        if name == 'getfenv':
            return self.root.data['_ENV']
        if name == 'string.unpack':
            from .packing import unpack
            return multi_type(unpack(*a))
        if name == 'table.create':
            n = int(a[0])
            value = a[1] if len(a) > 1 else None
            if n < 0 or n > 100000:
                raise limit_type('table.create size limit')
            return table_type({i: value for i in range(1, n + 1)}) if value is not None else table_type()
        if name == 'table.pack':
            out = table_type({i + 1: v for i, v in enumerate(a)})
            out['n'] = len(a)
            return out
        if name == 'select':
            if a[0] == b'#':
                return len(a) - 1
            i = int(a[0])
            return multi_type(a[i:] if i > 0 else a[len(a) + i:])
        if name == 'unpack':
            t = a[0]
            start = int(a[1]) if len(a) > 1 else 1
            end = int(a[2]) if len(a) > 2 else t.length()
            if end - start > 10000:
                raise limit_type('unpack limit')
            return multi_type([t.get(i) for i in range(start, end + 1)])
        if name == 'table.concat':
            t = a[0]
            sep = a[1] if len(a) > 1 else b''
            return sep.join((string(t[i]) for i in range(1, t.length() + 1)))
        if name == 'math.floor':
            return math.floor(a[0])
        if name == 'math.abs':
            return abs(a[0])
        if name == 'tonumber':
            try:
                return int(a[0], int(a[1])) if len(a) > 1 else float(a[0])
            except (valueerror, typeerror):
                return None
        if name == 'tostring':
            return string(a[0])
        if name == 'type':
            v = a[0]
            return b'nil' if v is None else b'string' if isinstance(v, bytes) else b'table' if isinstance(v, table_type) else b'number' if isinstance(v, (float, int)) else b'function'
        if name == 'string.char':
            return bytes((int(v) for v in a))
        if name.startswith('string.'):
            s = string(a[0])
            op = name.split('.')[1]
            if op == 'len':
                return len(s)
            if op == 'reverse':
                return s[::-1]
            if op == 'rep':
                n = int(a[1])
                if n < 0 or len(s) * n > 4000000:
                    raise limit_type('repeat size limit')
                return s * n

            def pos(i):
                return int(i) if int(i) >= 0 else len(s) + int(i) + 1
            if op in ('sub', 'byte'):
                i = pos(a[1]) if len(a) > 1 else 1
                j = pos(a[2]) if len(a) > 2 else i if op == 'byte' else len(s)
                part = s[max(i, 1) - 1:max(j, 0)]
                return part if op == 'sub' else multi_type(list(part))
            if op == 'find':
                pat = string(a[1])
                plain = len(a) > 3 and truth(a[3])
                if not plain and any((c in b'^$()%.[]*?-' for c in pat)):
                    raise unsupported('unsupported string.find pattern')
                start = int(a[2]) if len(a) > 2 else 1
                if start < 0:
                    start = len(s) + start + 1
                at = s.find(pat, max(start - 1, 0))
                return multi_type([at + 1, at + len(pat)]) if at >= 0 else None
            if op == 'gsub':
                import re
                pat = string(a[1])
                repl = a[2]
                if not pat:
                    raise unsupported('empty gsub pattern unsupported')
                if all((c == 46 for c in pat)):
                    pattern = b'.' * len(pat)
                elif pat == b'[^ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=]':
                    pattern = b'[^ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=]'
                elif pat == b'%d%d%d?%d?%d?%d?%d?%d?':
                    pattern = b'[0-9][0-9][0-9]?[0-9]?[0-9]?[0-9]?[0-9]?[0-9]?'
                elif pat == b'%x%x':
                    pattern = b'[0-9A-Fa-f]{2}'
                else:
                    raise unsupported('unsupported gsub pattern')
                max_count = int(a[3]) if len(a) > 3 else len(s) + 1
                if max_count < 0:
                    max_count = 0
                from .fastdecode import gsub as fast_gsub
                fast = fast_gsub(pat, repl, s, max_count)
                if fast is not None:
                    return multi_type(list(fast))
                out = []
                end = 0
                count = 0
                size = 0
                for match in re.finditer(pattern, s, re.DOTALL):
                    if count >= max_count:
                        break
                    self.tick()
                    part = match.group()
                    if isinstance(repl, bytes):
                        if b'%' in repl:
                            raise unsupported('gsub replacement escapes unsupported')
                        value = repl
                    elif isinstance(repl, table_type):
                        value = repl.get(key(part))
                    else:
                        value = first(self.call(repl, [part]))
                    if value is None or value is False:
                        value = part
                    value = string(value)
                    prefix = s[end:match.start()]
                    size += len(prefix) + len(value)
                    if size > 4000000:
                        raise limit_type('gsub string size limit')
                    out.extend((prefix, value))
                    end = match.end()
                    count += 1
                out.append(s[end:])
                return multi_type([b''.join(out), count])
        raise unsupported('builtin not allowed: ' + name)
