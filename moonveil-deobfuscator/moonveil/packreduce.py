from builtins import UnicodeError as unicodeerror
from collections import Counter as counter_value
from .sourcecleanup import resolver_type, walk, names, scalar, cleanup
from .vendor.moonveil_vm.lparse import parse
from .vendor.moonveil_vm.lemit import b_fn
from .luatext import decode

def clean(source):
    resolver = resolver_type(parse(source))
    tree = resolver.block(parse(source), {})
    writes = counter_value((a[1] for n in walk(tree) if n and n[0] == 'assign' for a in n[1] if a[0] == 'name'))
    aliases = {}
    helpers = set()
    local = set(resolver.bindings)

    def unparen(e):
        while e[0] == 'paren':
            e = e[1]
        return e

    def path(e):
        e = unparen(e)
        if e[0] == 'name':
            return aliases.get(e[1], e[1] if e[1] not in local else '')
        if e[0] == 'index' and e[2][0] == 'str':
            p = path(e[1])
            try:
                return p + '.' + decode(e[2][1]).decode('ascii') if p else ''
            except unicodeerror:
                return ''
        return ''

    def helper(fn):
        fn = unparen(fn)
        if fn[0] != 'function' or fn[1] or (not fn[2]):
            return False
        b = [s for s in fn[3] if s[0] != 'nop']
        if len(b) != 4 or any((s[0] != 'local' or len(s[1]) != len(s[2]) or len(s[1]) != 1 for s in b[:2])):
            return False
        n, t = (b[0][1][0], b[1][1][0])
        a, c = map(unparen, [b[0][2][0], b[1][2][0]])
        if a[0] != 'call' or path(a[1]) != 'select' or len(a[2]) != 2 or (a[2][0][0] != 'str') or (decode(a[2][0][1]) != b'#') or (a[2][1] != ('vararg',)):
            return False
        if c[0] != 'call' or path(c[1]) != 'table.create' or c[2] not in [[('name', n)], [('name', n), ('nil',)]]:
            return False
        if b[2][0] != 'callstat':
            return False
        move = b[2][1]
        if move[0] != 'call' or path(move[1]) != 'table.move' or move[2] != [('table', [('v', ('vararg',))]), ('num', '1'), ('name', n), ('num', '1'), ('name', t)]:
            return False
        if b[3][0] != 'return' or len(b[3][1]) != 1:
            return False
        table = b[3][1][0]
        if table[0] != 'table' or len(table[1]) != 2:
            return False
        return {tuple(f) for f in table[1]} == {('kv', ('num', '1'), ('name', t)), ('kv', ('num', '2'), ('name', n))}
    for s in tree:
        if s[0] not in ('local', 'assign'):
            continue
        targets = [('name', v) for v in s[1]] if s[0] == 'local' else s[1]
        new_aliases = {}
        new_helpers = set()
        for a, b in zip(targets, s[2]):
            if a[0] != 'name' or a[1] not in local or writes[a[1]] > (0 if s[0] == 'local' else 1):
                continue
            p = path(b)
            if p in ('select', 'table.create', 'table.move', 'table.unpack', 'unpack'):
                new_aliases[a[1]] = p
            if helper(b):
                new_helpers.add(a[1])
        aliases.update(new_aliases)
        helpers.update(new_helpers)
    stats = {'pack_projections_removed': 0, 'standard_builtin_assumption': bool(helpers)}
    kinds = {'local', 'localfunc', 'assign', 'callstat', 'do', 'if', 'while', 'repeat', 'fornum', 'forin', 'return', 'break', 'continue', 'nop'}

    def visit(n):
        if isinstance(n, list):
            if n and isinstance(n[0], tuple) and n[0] and isinstance(n[0][0], str) and (n[0][0] in kinds):
                return block(n)
            return [visit(x) for x in n]
        if isinstance(n, tuple):
            return tuple((visit(x) if isinstance(x, (tuple, list)) else x for x in n))
        return n

    def block(body):
        out = [visit(s) for s in body if s != ('nop',)]
        for i in range(len(out) - 1):
            a, b = out[i:i + 2]
            if a[0] not in ('assign', 'local') or len(a[1]) != len(a[2]) or len(a[1]) != 1:
                continue
            lhs = ('name', a[1][0]) if a[0] == 'local' else a[1][0]
            if lhs[0] != 'name' or lhs[1] in resolver.captured or lhs[1] not in local:
                continue
            value = unparen(a[2][0])
            name = lhs[1]
            if value[0] != 'call' or value[1][0] != 'name' or value[1][1] not in helpers or (len(value[2]) != 1):
                continue

            def projection(n):
                return isinstance(n, tuple) and n and (n[0] == 'call') and (path(n[1]) in ('unpack', 'table.unpack')) and (n[2] == [('index', lhs, ('num', '1')), ('num', '1'), ('index', lhs, ('num', '2'))])
            matches = [n for n in walk(b) if projection(n)]
            if len(matches) != 1:
                continue
            p = matches[0]
            target = [('name', v) for v in b[1]] if b[0] == 'local' else b[1] if b[0] == 'assign' else []
            count = sum((n == lhs for n in walk(b))) - sum((n == lhs for n in target))
            if count != 2:
                continue
            if any((n and n[0] == 'function' and (name in names(n)) for n in walk(b))):
                continue
            if lhs not in target and name in names(out[i + 2:]):
                continue
            constant = scalar(value[2][0])[0]
            if not constant and (not (b[0] in ('assign', 'local', 'return') and b[2 if b[0] != 'return' else 1] == [p] and all((t[0] == 'name' for t in target)))):
                continue

            def replace(n):
                if n == p:
                    return value[2][0]
                if isinstance(n, tuple):
                    return tuple((replace(x) for x in n))
                if isinstance(n, list):
                    return [replace(x) for x in n]
                return n
            out[i] = ('local', a[1], []) if a[0] == 'local' else ('nop',)
            out[i + 1] = replace(b)
            stats['pack_projections_removed'] += 1
        return [s for s in out if s[0] != 'nop']
    tree = block(tree)
    result, _ = cleanup(b_fn(tree))
    return (result, stats)
