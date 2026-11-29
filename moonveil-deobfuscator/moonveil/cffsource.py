from builtins import ArithmeticError as arithmeticerror, TypeError as typeerror, UnicodeError as unicodeerror, ValueError as valueerror
from collections import Counter as counter_value
from .sourcecleanup import resolver_type, walk, names, scalar, cleanup
from .vendor.moonveil_vm.lparse import parse
from .vendor.moonveil_vm.lemit import b_fn, e_fn
from .v2structure import structure, structureerror

class refused(valueerror):
    pass

def recover(source):
    tree = parse(source)
    resolver = resolver_type(tree)
    tree = resolver.block(tree, {})
    local = set(resolver.bindings)
    stats = {'lookup_calls_folded': 0, 'dispatchers_structured': 0}
    writes = counter_value((t[1] for s in walk(tree) if s and s[0] == 'assign' for t in s[1] if t[0] == 'name'))
    indexed = {t[1][1] for s in walk(tree) if s and s[0] == 'assign' for t in s[1] if t[0] == 'index' and t[1][0] == 'name'}
    maps = {}
    helpers = {}

    def numeric(e):
        import math
        t = e[0]
        try:
            if t == 'num':
                from .vendor.moonveil_vm.lemit import pyval
                v = float(pyval(e[1]) if isinstance(e[1], str) else e[1])
            elif t == 'paren':
                return numeric(e[1])
            elif t == 'un' and e[1] == '-':
                a = numeric(e[2])
                if a is None:
                    return None
                v = -a
            elif t == 'bin':
                a, b = (numeric(e[2]), numeric(e[3]))
                if a is None or b is None:
                    return None
                if e[1] == '+':
                    v = a + b
                elif e[1] == '-':
                    v = a - b
                elif e[1] == '*':
                    v = a * b
                elif e[1] == '/':
                    v = a / b
                elif e[1] == '%':
                    v = a % b
                else:
                    return None
            else:
                return None
            return v if math.isfinite(v) else None
        except (valueerror, typeerror, arithmeticerror):
            return None
    for s in walk(tree):
        if not s or s[0] not in ('local', 'assign'):
            continue
        targets = [('name', v) for v in s[1]] if s[0] == 'local' else s[1]
        for target, rhs in zip(targets, s[2]):
            if target[0] != 'name' or target[1] not in local:
                continue
            n = target[1]
            if writes[n] > (0 if s[0] == 'local' else 1):
                continue
            if rhs[0] == 'table' and n not in indexed:
                data = {}
                valid = True
                for f in rhs[1]:
                    if f[0] != 'kv':
                        valid = False
                        break
                    key = numeric(f[1])
                    val = numeric(f[2])
                    if key is None or val is None or key in data:
                        valid = False
                        break
                    data[key] = val
                if valid:
                    maps[n] = data
            if rhs[0] == 'function' and len(rhs[1]) == 1 and (not rhs[2]) and (len(rhs[3]) == 1):
                ret = rhs[3][0]
                if ret[0] == 'return' and len(ret[1]) == 1:
                    value = ret[1][0]
                    if value[0] == 'index' and value[1][0] == 'name':
                        helpers[n] = (rhs[1][0], value[1][1], value[2])
    references = counter_value((n[1] for n in walk(tree) if n and n[0] == 'name'))
    for n in tuple(maps):
        if references[n] - writes[n] != sum((table == n for param, table, key in helpers.values())):
            maps.pop(n)
    state_references = counter_value((n[1] for n in walk(tree) if n and n[0] == 'name'))
    stats_value = {'local', 'localfunc', 'assign', 'callstat', 'do', 'while', 'repeat', 'if', 'fornum', 'forin', 'return', 'break', 'continue', 'nop', 'funcstat'}

    def fold(n, active=frozenset()):
        if isinstance(n, list):
            isblock = bool(n and isinstance(n[0], tuple) and n[0] and isinstance(n[0][0], str) and (n[0][0] in stats_value))
            current = set(active)
            out = []
            for x in n:
                out.append(fold(x, current))
                if isblock and x[0] in ('assign', 'local'):
                    targets = [('name', v) for v in x[1]] if x[0] == 'local' else x[1]
                    defined = {v[1] for v, rhs in zip(targets, x[2]) if v[0] == 'name' and rhs[0] in ('table', 'function')}
                    for name in defined & maps.keys():
                        current.add(('map', name))
                    for name in defined & helpers.keys():
                        if ('map', helpers[name][1]) in current:
                            current.add(name)
            return out
        if not isinstance(n, tuple):
            return n
        n = tuple((fold(x, active) if isinstance(x, (tuple, list)) else x for x in n))
        if n and n[0] == 'call' and (n[1][0] == 'name') and (n[1][1] in helpers) and (n[1][1] in active) and (len(n[2]) == 1):
            param, table, key = helpers[n[1][1]]
            v = numeric(n[2][0])
            if table in maps and v is not None:

                def substitute(x):
                    if x == ('name', param):
                        return ('num', v)
                    if isinstance(x, tuple):
                        return tuple((substitute(a) for a in x))
                    if isinstance(x, list):
                        return [substitute(a) for a in x]
                    return x
                value = fold(substitute(key))
                k = numeric(value)
                if k in maps[table]:
                    stats['lookup_calls_folded'] += 1
                    return ('num', maps[table][k])
        if n and n[0] == 'callstat' and (numeric(n[1]) is not None):
            return ('nop',)
        if n and n[0] in ('un', 'bin', 'paren'):
            from .sourcecleanup import literal, truth
            if n[0] == 'paren' and numeric(n[1]) is not None:
                return n[1]
            if n[0] == 'un' and n[1] == '-' and (numeric(n[2]) is not None) and (abs(numeric(n[2])) <= 2 ** 53):
                return literal(-numeric(n[2]))
            if n[0] == 'bin':
                a, b = (numeric(n[2]), numeric(n[3]))
                if a is not None and b is not None:
                    try:
                        op = n[1]
                        if op == '+':
                            v = a + b
                        elif op == '-':
                            v = a - b
                        elif op == '*':
                            v = a * b
                        elif op == '/':
                            v = a / b
                        elif op == '%':
                            v = a % b
                        else:
                            return n
                        return literal(v)
                    except (valueerror, arithmeticerror):
                        pass
        return n
    tree = fold(tree)
    from .handlerdispatch import expand
    tree, stats['handler_dispatch'] = expand(tree, resolver.bindings, resolver.captured)
    state_references = counter_value((n[1] for n in walk(tree) if n and n[0] == 'name'))

    def transform_node(n):
        if isinstance(n, list):
            return transform_block(n) if not n or (isinstance(n[0], tuple) and n[0] and isinstance(n[0][0], str) and (n[0][0] in stats_value)) else [transform_node(x) for x in n]
        if not isinstance(n, tuple):
            return n
        return tuple((transform_node(x) if isinstance(x, (list, tuple)) else x for x in n))

    def dispatch(loop, start):
        if loop[0] != 'repeat' or len(loop[1]) != 1 or loop[1][0][0] != 'while' or (loop[1][0][1] != ('true',)):
            raise refused('not scalar-state dispatcher')
        cond = loop[2]
        if cond[0] != 'bin' or cond[1] != '==' or cond[2][0] != 'name' or (numeric(cond[3]) is None):
            raise refused('nonliteral dispatcher exit')
        state = cond[2][1]
        end = numeric(cond[3])
        body = [s for s in loop[1][0][2] if s[0] != 'nop']
        if state not in local:
            raise refused('global dispatcher state is externally observable')
        inside = sum((n == ('name', state) for n in walk(loop)))
        if state_references[state] > inside + 1:
            raise refused('dispatcher state is referenced outside its initialization and loop')
        if len(body) != 1 or body[0][0] != 'if':
            raise refused('nonunique dispatch conditional')
        arms = {}
        for c, b in body[0][1]:
            if c[0] != 'bin' or c[1] != '==' or c[2] != ('name', state) or (numeric(c[3]) is None):
                raise refused('non-equality dispatch tree')
            key = numeric(c[3])
            if key in arms:
                raise refused('duplicate dispatcher state')
            arms[key] = b
        if body[0][2]:
            raise refused('nonempty dispatcher fallback')
        if end in arms or start not in arms:
            raise refused('exit has a dispatch arm or entry is not an executable state')
        graph = {}
        serial = [0]

        def label(key):
            return 'state' + repr(key)

        def build(seq, current, labelname):
            if len(graph) > 6000:
                raise refused('dispatcher graph size limit')
            statements = []
            i = 0
            while i < len(seq):
                s = seq[i]
                i += 1
                t = s[0]
                if t == 'nop':
                    continue
                if t == 'assign' and any((x == ('name', state) for x in s[1])):
                    if len(s[1]) != 1 or len(s[2]) != 1 or numeric(s[2][0]) is None:
                        raise refused('dynamic or parallel dispatcher state update')
                    current = numeric(s[2][0])
                    continue
                if t == 'if':
                    if not s[1]:
                        raise refused('empty nested dispatch arm')
                    c, yes = s[1][0]
                    no = [('if', s[1][1:], s[2])] if len(s[1]) > 1 else s[2] or []
                    serial[0] += 1
                    y = 'branch' + str(serial[0]) + 'y'
                    z = 'branch' + str(serial[0]) + 'n'
                    if state in names(c):
                        raise refused('state observed by application branch')
                    graph[labelname] = {'kind': 'branch', 'condition': e_fn(c), 'statements': statements, 'yes': y, 'no': z}
                    build(yes + seq[i:], current, y)
                    build(no + seq[i:], current, z)
                    return
                if t in ('break', 'continue'):
                    if current is None:
                        raise refused('missing dispatcher state')
                    if t == 'continue' and current == end:
                        raise refused('exit state continues the inner dispatcher rather than testing until')
                    graph[labelname] = {'kind': 'next', 'target': label(current), 'statements': statements}
                    return
                if t == 'return':
                    if state in names(s):
                        raise refused('state escapes dispatcher')
                    graph[labelname] = {'kind': 'return', 'terminal': b_fn([s]).strip(), 'statements': statements}
                    return
                if state in names(s):
                    raise refused('dispatcher state used outside control flow')
                statements.append(b_fn([s]).rstrip())
            if current is None:
                raise refused('missing next dispatcher state')
            if current == end:
                raise refused('exit state reached without leaving the inner dispatcher')
            graph[labelname] = {'kind': 'next', 'target': label(current), 'statements': statements}
        for key, b in arms.items():
            build(b, key, label(key))
        graph[label(end)] = {'kind': 'return', 'terminal': '', 'statements': []}
        if start not in arms and start != end:
            raise refused('entry state missing')

        def follow(name):
            seen = set()
            while name in graph and graph[name]['kind'] == 'next' and (not graph[name]['statements']) and (name not in seen):
                seen.add(name)
                name = graph[name]['target']
            return name
        for node in graph.values():
            if node['kind'] == 'next':
                node['target'] = follow(node['target'])
            elif node['kind'] == 'branch':
                node['yes'] = follow(node['yes'])
                node['no'] = follow(node['no'])
        text = structure(graph, follow(label(start)), terminal_exits=True)
        stats['dispatchers_structured'] += 1
        return parse(text)

    def transform_block(body):
        out = []
        for raw in body:
            s = transform_node(raw)
            if s[0] == 'repeat' and out and (out[-1][0] == 'assign') and (len(out[-1][1]) == len(out[-1][2]) == 1):
                previous = out[-1]
                start = numeric(previous[2][0])
                if start is not None and s[2][0] == 'bin' and (s[2][2] == previous[1][0]):
                    try:
                        new = dispatch(s, start)
                    except (refused, valueerror, structureerror) as error:
                        stats.setdefault('rejected_dispatchers', []).append(str(error)[:240])
                    else:
                        out.pop()
                        out.extend(new)
                        continue
            out.append(s)
        return out
    stats_value = {'local', 'localfunc', 'assign', 'callstat', 'do', 'while', 'repeat', 'if', 'fornum', 'forin', 'return', 'break', 'continue', 'nop', 'funcstat'}
    tree = transform_block(tree)
    removed = set()
    for _ in range(3):
        reads = counter_value((n[1] for n in walk(tree) if n and n[0] == 'name'))
        for s in walk(tree):
            if s and s[0] == 'assign':
                for target in s[1]:
                    if target[0] == 'name':
                        reads[target[1]] -= 1
        dead = {n for n in set(helpers) | set(maps) if not reads[n]}
        dead -= removed
        if not dead:
            break
        removed.update(dead)

        def prune(n):
            if isinstance(n, list):
                return [prune(x) for x in n]
            if not isinstance(n, tuple):
                return n
            if n and n[0] in ('local', 'assign'):
                targets = [('name', v) for v in n[1]] if n[0] == 'local' else n[1]
                if not n[2]:
                    if n[0] == 'local':
                        return ('local', [v for v in n[1] if v not in removed], []) if any((v not in removed for v in n[1])) else ('nop',)
                elif len(targets) == len(n[2]):
                    keep = [(a, b) for a, b in zip(targets, n[2]) if not (a[0] == 'name' and a[1] in removed and (a[1] in maps and b[0] == 'table' or (a[1] in helpers and b[0] == 'function')))]
                    if not keep:
                        return ('nop',)
                    return (n[0], [a[1] for a, b in keep] if n[0] == 'local' else [a for a, b in keep], [prune(b) for a, b in keep])
            return tuple((prune(x) if isinstance(x, (list, tuple)) else x for x in n))
        tree = prune(tree)
    stats['unused_lookup_bindings_removed'] = len(removed)
    text, clean = cleanup(b_fn(tree))
    stats['cleanup'] = clean
    return (text, stats)

def candidate(source):
    import unicodedata
    from .luatext import decode
    text, stats = recover(source)
    if not stats['dispatchers_structured']:
        raise refused('no supported scalar-state dispatcher was recovered')
    if stats.get('rejected_dispatchers'):
        raise refused('some flattened dispatchers remain: ' + stats['rejected_dispatchers'][0])
    from .legacy import recover as decode_legacy
    from .syntax import parse as parse_luau, to_source
    tree, strings, decoding = decode_legacy(parse_luau(text))
    stats['second_pass_decoding'] = decoding
    text = to_source(tree)
    from .scalarstores import clean as stores
    from .packreduce import clean as packs
    text, stats['scalar_stores'] = stores(text)
    text, stats['pack_projections'] = packs(text)
    text, stats['post_pack_scalar_stores'] = stores(text)
    tree = parse(text)
    control_data = set()
    escapes = {b'\x08': b'\\b', b'\x0c': b'\\f', b'\n': b'\\n', b'\r': b'\\r', b'\t': b'\\t'}
    for node in walk(tree):
        if not node:
            continue
        if node[0] == 'table':
            for field in node[1]:
                if field[0] == 'kv' and field[1][0] == field[2][0] == 'str':
                    a, b = (decode(field[1][1]), decode(field[2][1]))
                    if escapes.get(a) == b or escapes.get(b) == a or (len(a) == 1 and escapes.get(b) == b'\\' + a):
                        control_data.update((id(field[1]), id(field[2])))
        elif node[0] in ('call', 'mcall'):
            for arg in node[2] if node[0] == 'call' else node[3]:
                if arg[0] == 'str':
                    value = decode(arg[1])
                    if value.startswith(b'[') and value.endswith(b']') and (b'%z' in value) and (b'\x01-\x1f' in value):
                        control_data.add(id(arg))
    for n in walk(tree):
        if not n:
            continue
        if n[0] == 'repeat':
            raise refused('a remaining repeat/flattened control-flow region requires review')
        if n[0] == 'table' and len(n[1]) >= 64:
            raise refused('large table may still contain a VM image or dispatch handlers')
        if n[0] == 'str':
            data = decode(n[1])
            if len(data) >= 512:
                raise refused('large literal may still contain a protected stage')
            try:
                value = data.decode('utf-8')
            except unicodeerror:
                raise refused('binary/encoded string material remains') from None
            if id(n) not in control_data and any((unicodedata.category(c) in ('Cc', 'Cf') and c not in '\n\r\t' for c in value)):
                raise refused('binary/control string material remains')
    stats['recovery_complete'] = False
    stats['limitations'] = ['Static scalar-state structuring, not independent whole-input equivalence proof.', 'Pure decoder and generated pack-helper simplification assumes stable standard captured builtins and no debug/local-name reflection.', 'Global/API identifiers and observable global writes are preserved.', 'No emitted application code, callback, URL, or host API was executed.']
    return (text, stats)
