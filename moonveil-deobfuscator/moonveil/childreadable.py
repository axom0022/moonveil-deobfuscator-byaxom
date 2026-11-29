from builtins import ArithmeticError as arithmeticerror, OverflowError as overflowerror, UnicodeError as unicodeerror, ValueError as valueerror
from dataclasses import dataclass
import keyword, re
from .vendor.moonveil_vm.lemit import b_fn
from .vendor.moonveil_vm.strdec import lua
from .luatext import decode
missing = object()

@dataclass(frozen=True)
class value_type:
    kind: str = 'unknown'
    data: object = missing
u_value = value_type()
functions_value = {'print', 'pairs', 'ipairs', 'next', 'type', 'getmetatable', 'tonumber', 'tostring', 'select', 'error'}

def walk(n):
    if isinstance(n, (tuple, list)):
        yield n
        for x in n:
            yield from walk(x)

def names(n):
    return {x[1] for x in walk(n) if isinstance(x, tuple) and x and (x[0] == 'name')}

def changed(body):
    return {a[1] for n in walk(body) if n and n[0] == 'assign' for a in n[1] if a[0] == 'name'} | {a for n in walk(body) if n and n[0] == 'local' for a in n[1]}

def const(v):
    if v.data is missing or v.kind not in ('nil', 'boolean', 'number', 'string'):
        return None
    if v.kind == 'nil':
        return ('nil',)
    if v.kind == 'boolean':
        return ('true',) if v.data else ('false',)
    if v.kind == 'number':
        import math
        if not math.isfinite(v.data) or abs(v.data) > 2 ** 53:
            return None
        return ('num', repr(v.data))
    return ('str', lua(v.data))

def primitive(x):
    if x is None:
        return value_type('nil', None)
    if type(x) is bool:
        return value_type('boolean', x)
    if type(x) in (float, int):
        return value_type('number', x)
    if isinstance(x, bytes):
        return value_type('string', x)
    return u_value

def specialize(tree):
    stats = {'environment_reads_removed': 0, 'known_function_reads': 0, 'standard_branches_pruned': 0}
    if not tree or tree[0][0] != 'local' or tree[0][1] != ['_ENV']:
        return (tree, stats)
    from .vendor.moonveil_vm.lparse import parse
    expected = parse('local _ENV = getfenv and getfenv() or _ENV')[0]
    if tree[0] != expected:
        return (tree, stats)
    rest = tree[1:]
    if any((n and n[0] in ('function', 'localfunc', 'funcstat', 'forin', 'fornum', 'repeat', 'mcall') for n in walk(rest))):
        return (tree, stats)
    if any((n and n[0] == 'index' and (n[1] == ('name', 'table')) and (n[2][0] != 'str' or decode(n[2][1]) not in (b'pack', b'unpack')) for n in walk(rest))):
        return (tree, stats)
    declarations = [a for n in walk(rest) if n and n[0] == 'local' for a in n[1]]
    declared = set(declarations)
    if len(declarations) != len(declared):
        return (tree, stats)
    if declared & (functions_value | {'table', '_ENV'}):
        return (tree, stats)
    if any((a[0] == 'name' and a[1] not in declared for n in walk(rest) if n and n[0] == 'assign' for a in n[1])):
        return (tree, stats)

    def environment(n):
        if isinstance(n, tuple):
            if n and n[0] == 'index' and (n[1] == ('name', '_ENV')) and (n[2][0] == 'str'):
                key = decode(n[2][1]).decode('ascii')
                if not re.fullmatch('[A-Za-z_][A-Za-z_0-9]*', key) or key in declared:
                    raise valueerror('unsafe environment projection')
                stats['environment_reads_removed'] += 1
                return ('name', key)
            if n == ('name', '_ENV'):
                raise valueerror('environment table escapes')
            return tuple((environment(x) for x in n))
        if isinstance(n, list):
            return [environment(x) for x in n]
        return n
    try:
        rest = environment(rest)
        if names(rest) - declared - (functions_value | {'table'}):
            raise valueerror('unknown application globals')
    except (valueerror, unicodeerror):
        return (tree, {'environment_reads_removed': 0, 'known_function_reads': 0, 'standard_branches_pruned': 0})

    def value(e, env):
        t = e[0]
        if t == 'name':
            if e[1] in env:
                return env[e[1]]
            if e[1] in functions_value:
                return value_type('function', e[1])
            if e[1] == 'table':
                return value_type('library', 'table')
            return u_value
        if t == 'num':
            from .vendor.moonveil_vm.lemit import pyval
            try:
                return primitive(pyval(e[1]) if isinstance(e[1], str) else e[1])
            except (valueerror, overflowerror):
                return u_value
        if t == 'str':
            return primitive(decode(e[1]))
        if t in ('nil', 'true', 'false'):
            return primitive({'nil': None, 'true': True, 'false': False}[t])
        if t == 'paren':
            return value(e[1], env)
        if t == 'table':
            return value_type('table')
        if t == 'index':
            obj = value(e[1], env)
            key = value(e[2], env)
            if obj.kind == 'library' and key.kind == 'string' and (key.data in (b'pack', b'unpack')):
                return value_type('function', 'table.' + key.data.decode())
            if obj.kind == 'pack' and key.kind == 'number' and (type(key.data) is int):
                return obj.data[key.data - 1] if 1 <= key.data <= len(obj.data) else primitive(None)
            return u_value
        if t == 'call':
            return results(e, env)[0]
        if t == 'un':
            v = value(e[2], env)
            if e[1] == 'not' and v.kind != 'unknown':
                return primitive(v.kind == 'nil' or (v.kind == 'boolean' and v.data is False))
            if e[1] == '-' and v.kind == 'number':
                return primitive(-v.data) if v.data is not missing else v
            return u_value
        if t == 'bin':
            a = value(e[2], env)
            op = e[1]
            if op in ('and', 'or'):
                if a.kind == 'unknown' or (a.kind == 'boolean' and a.data is missing):
                    return u_value
                yes = not (a.kind == 'nil' or (a.kind == 'boolean' and a.data is False))
                return value(e[3], env) if (yes if op == 'and' else not yes) else a
            b = value(e[3], env)
            if a.data is not missing and b.data is not missing and (a.kind in ('number', 'string', 'boolean', 'nil')) and (b.kind in ('number', 'string', 'boolean', 'nil')):
                try:
                    if op == '==':
                        return primitive(a.kind == b.kind and a.data == b.data)
                    if op == '~=':
                        return primitive(not (a.kind == b.kind and a.data == b.data))
                    if a.kind == b.kind == 'number':
                        if op == '+':
                            return primitive(a.data + b.data)
                        if op == '-':
                            return primitive(a.data - b.data)
                        if op == '<=':
                            return primitive(a.data <= b.data)
                        if op == '<':
                            return primitive(a.data < b.data)
                        if op == '>':
                            return primitive(a.data > b.data)
                        if op == '>=':
                            return primitive(a.data >= b.data)
                except (valueerror, arithmeticerror):
                    return u_value
            if op in ('+', '-', '*', '/') and a.kind == b.kind == 'number':
                return value_type('number')
            if op in ('==', '~=') and a.kind != 'unknown' and (b.kind != 'unknown') and (a.kind != b.kind):
                return primitive(op == '~=')
            return u_value
        return u_value

    def results(e, env):
        if e[0] != 'call':
            return [value(e, env)]
        fn = value(e[1], env)
        if fn.kind != 'function':
            raise valueerror('opaque call blocks standard-library specialization')
        args = []
        for i, a in enumerate(e[2]):
            args.extend(results(a, env) if i == len(e[2]) - 1 and a[0] == 'call' else [value(a, env)])
        if fn.data == 'table.pack':
            return [value_type('pack', tuple(args))] if all((a.kind != 'unknown' for a in args)) else [value_type('table')]
        if fn.data in ('pairs', 'ipairs') and len(args) == 1 and (args[0].kind == 'table'):
            return [value_type('function', 'next' if fn.data == 'pairs' else 'ipairs-iterator'), args[0], primitive(None if fn.data == 'pairs' else 0)]
        if fn.data == 'type' and len(args) == 1 and (args[0].kind != 'unknown'):
            return [primitive(('table' if args[0].kind in ('pack', 'library') else args[0].kind).encode())]
        if fn.data == 'getmetatable' and len(args) == 1 and (args[0].kind == 'function'):
            return [primitive(None)]
        return [u_value]

    def fnexpr(name):
        if name == 'ipairs-iterator':
            return None
        parts = name.split('.')
        e = ('name', parts[0])
        for part in parts[1:]:
            e = ('index', e, ('str', lua(part.encode())))
        return e

    def rewrite(e, env):
        known = value(e, env)
        if (e[0] in ('name', 'index') or (e[0] == 'bin' and e[1] in ('and', 'or'))) and known.kind == 'function':
            replacement = fnexpr(known.data)
            if replacement is not None and replacement != e:
                stats['known_function_reads'] += 1
                return replacement
        folded = const(known)
        if folded is not None and (e[0] not in ('call', 'index') or (e[0] == 'call' and value(e[1], env).data in ('type', 'getmetatable')) or (e[0] == 'index' and value(e[1], env).kind == 'pack')):
            return folded
        if e[0] == 'bin':
            return (e[0], e[1], rewrite(e[2], env), rewrite(e[3], env))
        if e[0] == 'un':
            return (e[0], e[1], rewrite(e[2], env))
        if e[0] == 'paren':
            inner = rewrite(e[1], env)
            return inner if inner[0] in ('name', 'nil', 'true', 'false', 'num', 'str') else (e[0], inner)
        if e[0] == 'call':
            return (e[0], rewrite(e[1], env), [rewrite(x, env) for x in e[2]])
        if e[0] == 'index':
            return (e[0], rewrite(e[1], env), rewrite(e[2], env))
        if e[0] == 'table':
            return (e[0], [(x[0], rewrite(x[1], env)) if x[0] == 'v' else (x[0], rewrite(x[1], env), rewrite(x[2], env)) for x in e[1]])
        return e

    def block(body, initial):
        env = dict(initial)
        out = []
        for s in body:
            t = s[0]
            if t in ('local', 'assign'):
                vals = []
                for i, e in enumerate(s[2]):
                    vals.extend(results(e, env) if e[0] == 'call' and i == len(s[2]) - 1 else [value(e, env)])
                rhs = [rewrite(e, env) for e in s[2]]
                if t == 'assign' and any((a[0] == 'index' and value(a[1], env).kind == 'library' for a in s[1])):
                    raise valueerror('library mutation blocks specialization')
                lhs = s[1] if t == 'local' else [a if a[0] == 'name' else ('index', rewrite(a[1], env), rewrite(a[2], env)) for a in s[1]]
                if t == 'assign' and any((a[0] == 'index' for a in s[1])):
                    env = {k: value_type('table') if v.kind == 'pack' else v for k, v in env.items()}
                for i, a in enumerate(lhs):
                    key = a if t == 'local' else a[1] if a[0] == 'name' else None
                    if key is not None:
                        env[key] = vals[i] if i < len(vals) else u_value if s[2] and s[2][-1][0] == 'call' else primitive(None)
                out.append((t, lhs, rhs))
            elif t == 'if':
                clauses = []
                other = s[2]
                selected = False
                for c, b in s[1]:
                    v = value(c, env)
                    if v.kind not in ('unknown', 'boolean') or (v.kind == 'boolean' and v.data is not missing):
                        stats['standard_branches_pruned'] += 1
                        taken = v.kind != 'nil' and (not (v.kind == 'boolean' and v.data is False))
                        if taken:
                            other = b
                            selected = True
                            break
                    else:
                        clauses.append((rewrite(c, env), block(b, env)[0]))
                if clauses:
                    out.append(('if', clauses, block(other, env)[0] if other is not None else None))
                elif other is not None:
                    piece, after = block(other, env)
                    out.append(('do', piece))
                    branchlocals = {a for n in walk(other) if n and n[0] == 'local' for a in n[1]}
                    env = {k: v for k, v in after.items() if k in declared - branchlocals}
                if clauses:
                    for key in changed(s):
                        env.pop(key, None)
            elif t == 'while':
                written = changed(s[2])
                inside = {k: v for k, v in env.items() if k not in written}
                out.append((t, rewrite(s[1], inside), block(s[2], inside)[0]))
                for key in written:
                    env.pop(key, None)
            elif t == 'do':
                piece, after = block(s[1], env)
                out.append((t, piece))
                for key in changed(s[1]):
                    env.pop(key, None)
            elif t == 'callstat':
                out.append((t, rewrite(s[1], env)))
            elif t == 'return':
                out.append((t, [rewrite(x, env) for x in s[1]]))
            else:
                out.append(s)
        return (out, env)
    out, _ = block(rest, {})
    stats['standard_environment_specialized'] = True
    return (out, stats)
