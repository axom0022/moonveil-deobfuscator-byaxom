from builtins import ArithmeticError as arithmeticerror, Exception as exception, OverflowError as overflowerror, SystemExit as systemexit, ValueError as valueerror
import math, re
from .vendor.moonveil_vm.lparse import parse
from .vendor.moonveil_vm.lemit import b_fn, pyval
from .vendor.moonveil_vm.strdec import lua
from .luatext import decode as unlua

def walk(n):
    if isinstance(n, (tuple, list)):
        yield n
        for x in n:
            yield from walk(x)

def names(n):
    return {x[1] for x in walk(n) if isinstance(x, tuple) and x and (x[0] == 'name')}

def calls(n):
    return any((x and x[0] in ('call', 'mcall') for x in walk(n)))

class resolver_type:

    def __init__(self, tree):
        self.bindings = {}
        self.captured = set()
        self.depth = 0
        self.serial = 0
        self.reserved = names(tree) | {x for n in walk(tree) if n and n[0] in ('local', 'forin') for x in n[1]}

    def bind(self, name, scope, kind='v'):
        self.serial += 1
        key = '__mv_binding_' + str(self.serial)
        while key in self.reserved:
            key += '_'
        scope[name] = key
        self.bindings[key] = [kind, self.depth, name]
        return key

    def ref(self, name, scope):
        key = scope.get(name, name)
        if key in self.bindings and self.bindings[key][1] < self.depth:
            self.captured.add(key)
        return ('name', key)

    def expr(self, e, scope):
        t = e[0]
        if t == 'name':
            return self.ref(e[1], scope)
        if t == 'function':
            self.depth += 1
            inner = dict(scope)
            params = [self.bind(n, inner, 'p') for n in e[1]]
            body = self.block(e[3], inner)
            self.depth -= 1
            return ('function', params, e[2], body)
        if t in ('num', 'str', 'nil', 'true', 'false', 'vararg'):
            return e
        if t == 'table':
            return ('table', [(f[0], self.expr(f[1], scope)) if f[0] == 'v' else (f[0], self.expr(f[1], scope), self.expr(f[2], scope)) for f in e[1]])
        if t == 'index':
            return (t, self.expr(e[1], scope), self.expr(e[2], scope))
        if t == 'call':
            return (t, self.expr(e[1], scope), [self.expr(x, scope) for x in e[2]])
        if t == 'mcall':
            return (t, self.expr(e[1], scope), e[2], [self.expr(x, scope) for x in e[3]])
        if t == 'bin':
            return (t, e[1], self.expr(e[2], scope), self.expr(e[3], scope))
        if t == 'un':
            return (t, e[1], self.expr(e[2], scope))
        if t == 'paren':
            return (t, self.expr(e[1], scope))
        if t == 'ifexp':
            return (t, [(self.expr(c, scope), self.expr(v, scope)) for c, v in e[1]], self.expr(e[2], scope))
        raise valueerror('unsupported cleanup expression: ' + t)

    def block(self, body, scope):
        out = []
        for s in body:
            t = s[0]
            if t == 'local':
                rhs = [self.expr(e, scope) for e in s[2]]
                ids = [self.bind(n, scope, 'f' if i < len(rhs) and rhs[i][0] == 'function' else 'v') for i, n in enumerate(s[1])]
                out.append((t, ids, rhs))
            elif t == 'localfunc':
                key = self.bind(s[1], scope, 'f')
                out.append((t, key, self.expr(s[2], scope)))
            elif t == 'assign':
                lhs = [self.expr(x, scope) for x in s[1]]
                rhs = [self.expr(x, scope) for x in s[2]]
                for a, b in zip(lhs, rhs):
                    if a[0] == 'name' and a[1] in self.bindings and (b[0] == 'function') and (self.bindings[a[1]][0] != 'p'):
                        self.bindings[a[1]][0] = 'f'
                out.append((t, lhs, rhs))
            elif t == 'funcstat':
                target = self.ref(s[1][0], scope)
                for field in s[1][1:]:
                    target = ('index', target, ('str', lua(field.encode())))
                fn = self.expr(s[3], scope)
                if target[0] == 'name' and target[1] in self.bindings and (self.bindings[target[1]][0] != 'p'):
                    self.bindings[target[1]][0] = 'f'
                out.append(('assign', [target], [fn]))
            elif t in ('do', 'repeat'):
                inner = dict(scope)
                b = self.block(s[1], inner)
                out.append((t, b, self.expr(s[2], inner)) if t == 'repeat' else (t, b))
            elif t == 'if':
                out.append((t, [(self.expr(c, scope), self.block(b, dict(scope))) for c, b in s[1]], self.block(s[2], dict(scope)) if s[2] is not None else None))
            elif t == 'while':
                out.append((t, self.expr(s[1], scope), self.block(s[2], dict(scope))))
            elif t == 'fornum':
                bounds = [self.expr(e, scope) if e is not None else None for e in s[2:5]]
                inner = dict(scope)
                key = self.bind(s[1], inner)
                out.append((t, key, *bounds, self.block(s[5], inner)))
            elif t == 'forin':
                values = [self.expr(e, scope) for e in s[2]]
                inner = dict(scope)
                ids = [self.bind(n, inner) for n in s[1]]
                out.append((t, ids, values, self.block(s[3], inner)))
            elif t == 'return':
                out.append((t, [self.expr(e, scope) for e in s[1]]))
            elif t == 'callstat':
                out.append((t, self.expr(s[1], scope)))
            elif t in ('nop', 'break', 'continue'):
                out.append(s)
            else:
                raise valueerror('unsupported cleanup statement: ' + t)
        return out

def scalar(e):
    t = e[0]
    if t == 'num':
        value = pyval(e[1]) if isinstance(e[1], str) else e[1]
        return (True, value) if math.isfinite(value) and abs(value) <= 2 ** 53 else (False, None)
    if t == 'str':
        return (True, unlua(e[1]))
    if t in ('nil', 'true', 'false'):
        return (True, {'nil': None, 'true': True, 'false': False}[t])
    return (False, None)

def literal(v):
    if v is None:
        return ('nil',)
    if type(v) is bool:
        return ('true',) if v else ('false',)
    if isinstance(v, bytes):
        return ('str', lua(v))
    if type(v) in (int, float) and math.isfinite(v) and (abs(v) <= 2 ** 53):
        return ('num', repr(v))
    raise valueerror('unsafe folded constant')

def truth(v):
    return v is not None and v is not False

def cleanup(source, *, standard_globals=None):
    tree = parse(source)
    automatic = standard_globals is None and source.startswith('-- KEY-HYPOTHESIS SOURCE CANDIDATE;')
    if standard_globals is None:
        standard_globals = automatic
    specialization = {}
    if standard_globals:
        from .childreadable import specialize
        try:
            tree, specialization = specialize(tree)
        except valueerror as error:
            specialization = {'readability_blocked_by': str(error)}
        if specialization.get('standard_environment_specialized'):
            from .childcompact import compact
            tree, extra = compact(tree)
            specialization.update(extra)
    resolver = resolver_type(tree)
    tree = resolver.block(tree, {})
    local = set(resolver.bindings)
    captured = resolver.captured | {k for k, v in resolver.bindings.items() if v[2] == '_ENV'}
    assigned = {x[1] for s in walk(tree) if s and s[0] == 'assign' for x in s[1] if x[0] == 'name'}
    stats = {'constant_folds': 0, 'propagated_reads': 0, 'alias_reads': 0, 'constant_reads': 0, 'dead_bindings': 0, 'dead_statements': 0, 'renamed_functions': 0, 'renamed_variables': 0, 'renamed_parameters': 0, **specialization}

    def pure(e):
        return scalar(e)[0] or (e[0] == 'name' and e[1] in local) or e[0] == 'function'

    def expr(e, env):
        t = e[0]
        if t == 'name' and e[1] in env:
            stats['propagated_reads'] += 1
            stats['constant_reads' if scalar(env[e[1]])[0] else 'alias_reads'] += 1
            return env[e[1]]
        if t == 'function':
            return (t, e[1], e[2], block(e[3]))
        if t == 'bin':
            a = expr(e[2], env)
            ka, va = scalar(a)
            if ka and e[1] in ('and', 'or'):
                stats['constant_folds'] += 1
                if e[1] == 'and' and (not truth(va)) or (e[1] == 'or' and truth(va)):
                    return a
                b = expr(e[3], env)
                return ('paren', b) if b[0] in ('call', 'mcall', 'vararg') else b
            b = expr(e[3], env)
            node = (t, e[1], a, b)
            kb, vb = scalar(b)
            if ka and kb:
                op = e[1]
                try:
                    if op in ('and', 'or'):
                        v = (vb if truth(va) else va) if op == 'and' else va if truth(va) else vb
                    elif op == '..' and isinstance(va, bytes) and isinstance(vb, bytes) and (len(va) + len(vb) <= 4000000):
                        v = va + vb
                    elif op in ('==', '~='):
                        equal = (type(va) == type(vb) or (type(va) in (int, float) and type(vb) in (int, float))) and va == vb
                        v = equal if op == '==' else not equal
                    elif type(va) in (int, float) and type(vb) in (int, float):
                        if op == '+':
                            v = va + vb
                        elif op == '-':
                            v = va - vb
                        elif op == '*':
                            v = va * vb
                        elif op == '/' and vb != 0:
                            v = va / vb
                        elif op == '//' and vb != 0:
                            v = math.floor(float(va) / float(vb))
                        elif op == '%' and vb != 0:
                            if va != int(va) or vb != int(vb) or max(abs(va), abs(vb)) > 2 ** 26:
                                return node
                            q = math.floor(float(va) / float(vb))
                            if abs(q * vb) > 2 ** 53:
                                return node
                            v = va - q * vb
                        elif op == '^' and abs(va) <= 2 ** 26 and (abs(vb) <= 1024):
                            v = math.pow(va, vb)
                        elif op in ('<', '>', '<=', '>='):
                            v = {'<': va < vb, '>': va > vb, '<=': va <= vb, '>=': va >= vb}[op]
                        else:
                            return node
                    else:
                        return node
                    result = literal(v)
                    stats['constant_folds'] += 1
                    return result
                except (valueerror, arithmeticerror, overflowerror):
                    pass
            return node
        if t == 'un':
            a = expr(e[2], env)
            known, v = scalar(a)
            if known:
                try:
                    if e[1] == 'not':
                        r = not truth(v)
                    elif e[1] == '-' and type(v) in (int, float):
                        r = -v
                    elif e[1] == '#' and isinstance(v, bytes):
                        r = len(v)
                    else:
                        return (t, e[1], a)
                    stats['constant_folds'] += 1
                    return literal(r)
                except (valueerror, arithmeticerror):
                    pass
            return (t, e[1], a)
        if t == 'paren':
            a = expr(e[1], env)
            return a if scalar(a)[0] or a[0] == 'name' else (t, a)
        if t == 'index':
            return (t, expr(e[1], env), expr(e[2], env))
        if t == 'call':
            return (t, expr(e[1], env), [expr(x, env) for x in e[2]])
        if t == 'mcall':
            return (t, expr(e[1], env), e[2], [expr(x, env) for x in e[3]])
        if t == 'table':
            return (t, [(f[0], expr(f[1], env)) if f[0] == 'v' else (f[0], expr(f[1], env), expr(f[2], env)) for f in e[1]])
        if t == 'ifexp':
            return (t, [(expr(c, env), expr(v, env)) for c, v in e[1]], expr(e[2], env))
        return e

    def block(body, extra_live=(), incoming=None):
        written = set()
        for node in walk(body):
            if not node:
                continue
            if node[0] == 'assign':
                written.update((x[1] for x in node[1] if x[0] == 'name'))
            elif node[0] == 'local':
                written.update(node[1])
            elif node[0] == 'localfunc':
                written.add(node[1])
            elif node[0] == 'fornum':
                written.add(node[1])
            elif node[0] == 'forin':
                written.update(node[1])
        env = {k: v for k, v in (incoming or {}).items() if k not in written and (not names(v) & written)}
        out = []
        owned = {n for s in body if s[0] == 'local' for n in s[1]}
        for s in body:
            t = s[0]
            if calls(s):
                env = {k: v for k, v in env.items() if scalar(v)[0]}
            if t in ('local', 'assign'):
                rhs = [expr(e, env) for e in s[2]]
                lhs = s[1] if t == 'local' else [e if e[0] == 'name' else expr(e, {}) for e in s[1]]
                written = set(lhs) if t == 'local' else {e[1] for e in lhs if e[0] == 'name'}
                env = {k: v for k, v in env.items() if k not in written and (not names(v) & written)}
                plain = len(lhs) == len(rhs) and (t == 'local' or all((e[0] == 'name' for e in lhs)))
                if plain:
                    for a, b in zip(lhs, rhs):
                        key = a if t == 'local' else a[1]
                        if key in local and key not in captured and (scalar(b)[0] or (b[0] == 'name' and b[1] in local and (b[1] not in captured))) and (not names(b) & written):
                            env[key] = b
                out.append((t, lhs, rhs))
            elif t == 'localfunc':
                env.clear()
                out.append((t, s[1], expr(s[2], {})))
            elif t == 'if':
                branches = [(expr(c, env if i == 0 else {}), block(b, incoming=env)) for i, (c, b) in enumerate(s[1])]
                other = block(s[2], incoming=env) if s[2] is not None else None
                kept = []
                selected = None
                for c, b in branches:
                    known, v = scalar(c)
                    if known:
                        stats['dead_statements'] += 1
                        if truth(v):
                            selected = b
                            break
                    else:
                        kept.append((c, b))
                if kept:
                    out.append(('if', kept, selected if selected is not None else other))
                elif selected is not None or other is not None:
                    out.append(('do', selected if selected is not None else other))
                env.clear()
            elif t == 'while':
                cond = expr(s[1], {})
                known, v = scalar(cond)
                if known and (not truth(v)):
                    stats['dead_statements'] += 1
                else:
                    out.append((t, cond, block(s[2], incoming={k: v for k, v in env.items() if scalar(v)[0]})))
                env.clear()
            elif t == 'repeat':
                out.append((t, block(s[1], names(s[2]), incoming={k: v for k, v in env.items() if scalar(v)[0]}), expr(s[2], {})))
                env.clear()
            elif t == 'do':
                out.append((t, block(s[1], incoming=env)))
                env.clear()
            elif t == 'fornum':
                out.append((t, s[1], *[expr(e, env) if e is not None else None for e in s[2:5]], block(s[5], incoming={k: v for k, v in env.items() if scalar(v)[0]})))
                env.clear()
            elif t == 'forin':
                out.append((t, s[1], [expr(e, env) for e in s[2]], block(s[3], incoming={k: v for k, v in env.items() if scalar(v)[0]})))
                env.clear()
            elif t == 'callstat':
                out.append((t, expr(s[1], env)))
                env.clear()
            elif t == 'return':
                out.append((t, [expr(e, env) for e in s[1]]))
            else:
                out.append(s)
            if t in ('return', 'break', 'continue'):
                stats['dead_statements'] += len(body) - len(out)
                break
        live = set(captured) | set(extra_live)
        result = []
        for s in reversed(out):
            t = s[0]
            if t in ('local', 'assign'):
                lhs = s[1]
                rhs = s[2]
                ids = lhs if t == 'local' else [a[1] for a in lhs if a[0] == 'name']
                if len(ids) == len(lhs) == len(rhs) and len(set(ids)) == len(ids) and (t == 'local' or set(ids) <= owned):
                    keep = [i for i, k in enumerate(ids) if k in live or (t == 'local' and k in assigned) or (not pure(rhs[i]))]
                    stats['dead_bindings'] += len(ids) - len(keep)
                    if not keep:
                        stats['dead_statements'] += 1
                        continue
                    lhs = [lhs[i] for i in keep]
                    rhs = [rhs[i] for i in keep]
                    s = (t, lhs, rhs)
                targets = set(lhs) if t == 'local' else {e[1] for e in lhs if e[0] == 'name'}
                onlylocals = t == 'local' or (len(targets) == len(lhs) and targets <= owned)
                if onlylocals and (not targets & live) and (not (t == 'local' and targets & assigned)) and all((pure(e) for e in rhs)):
                    stats['dead_statements'] += 1
                    continue
                if onlylocals:
                    live -= targets - captured
                live |= names(rhs)
                if t == 'assign':
                    live |= names([e for e in lhs if e[0] != 'name'])
                if t == 'local':
                    live |= set(lhs)
            elif t == 'localfunc':
                if s[1] not in live:
                    stats['dead_statements'] += 1
                    continue
                live.discard(s[1])
                live |= names(s[2])
            else:
                live |= names(s)
            result.append(s)
        return list(reversed(result))
    for _ in range(4):
        tree = block(tree)
    if tree and tree[-1] == ('return', []):
        tree.pop()
        stats['dead_statements'] += 1
    referenced = names(tree) | captured

    def prune_declarations(n):
        if isinstance(n, tuple):
            if n and n[0] == 'local' and (not n[2]):
                kept = [x for x in n[1] if x in referenced]
                return ('local', kept, []) if kept else None
            return tuple((prune_declarations(x) for x in n))
        if isinstance(n, list):
            return [y for x in n if (y := prune_declarations(x)) is not None]
        return n
    tree = prune_declarations(tree)
    used = names(tree) - local
    mapping = {}
    counters = {'v': 0, 'f': 0, 'p': 0}

    def allocate(key):
        if key not in resolver.bindings:
            return key
        if resolver.bindings[key][2] == '_ENV':
            return '_ENV'
        if key not in mapping:
            kind = resolver.bindings[key][0]
            while True:
                counters[kind] += 1
                new = kind + str(counters[kind])
                if new not in used:
                    break
            used.add(new)
            mapping[key] = new
            stats[{'v': 'renamed_variables', 'f': 'renamed_functions', 'p': 'renamed_parameters'}[kind]] += 1
        return mapping[key]

    def rename(n):
        if isinstance(n, str):
            return allocate(n)
        if isinstance(n, tuple):
            if n and n[0] == 'str':
                return n
            if n and n[0] == 'mcall':
                return (n[0], rename(n[1]), n[2], rename(n[3]))
            return tuple((rename(x) for x in n))
        if isinstance(n, list):
            return [rename(x) for x in n]
        return n
    from .luatext import readable
    tree, stats['readable_string_literals'] = readable(rename(tree))
    text = b_fn(tree)
    from tree_sitter import Language as language, Parser as parser_value
    import tree_sitter_luau
    if parser_value(language(tree_sitter_luau.language())).parse(text.encode()).root_node.has_error:
        raise valueerror('cleaned Lua failed independent syntax check')
    header = []
    for line in source.splitlines():
        if line.startswith('--') and (not re.match('--\\[=*\\[', line)):
            header.append(line + '\n')
        elif line.strip():
            break
    if specialization.get('standard_environment_specialized'):
        header.append('-- Readability specialization assumes standard, stable Lua globals; no debug/environment mutation.\n')
    result = ''.join(header) + text
    if automatic and (not specialization.get('standard_environment_specialized')):
        retried, details = cleanup(result, standard_globals=True)
        if details.get('standard_environment_specialized'):
            details['preliminary_cleanup'] = stats
            return (retried, details)
    return (result, stats)

def clean_directory(directory):
    from pathlib import Path as path_value
    reports = {}
    for path in sorted(path_value(directory).glob('*candidate.lua')):
        original = path.read_text()
        try:
            text, stats = cleanup(original)
            path.write_text(text)
            reports[path.name] = {'status': 'cleaned', 'syntax_valid': True, **stats}
        except exception as error:
            reports[path.name] = {'status': 'unchanged', 'blocked_by': type(error).__name__ + ': ' + str(error)[:250]}
    return reports

def main():
    import argparse, json, hashlib
    from pathlib import Path as path_value
    p = argparse.ArgumentParser(description='Conservative cleanup and lexical renaming of recovered Lua candidates. Does not execute Lua.')
    p.add_argument('input', help='Lua file or directory of *candidate.lua files')
    p.add_argument('-o', '--output', required=True, help='new output directory, outside the input tree')
    p.add_argument('--preserve-environment', action='store_true', help='disable the generated-child standard-global readability specialization')
    args = p.parse_args()
    root = path_value(args.input).resolve()
    dest = path_value(args.output).resolve()
    if not root.exists():
        p.error('input does not exist')
    if dest.exists():
        p.error('output must be a new directory; originals are never overwritten')
    if root.is_dir() and (dest == root or root in dest.parents):
        p.error('output must be outside the input tree')
    files = sorted(root.rglob('*candidate.lua')) if root.is_dir() else [root]
    if not files:
        p.error('no candidate Lua files found')
    dest.mkdir(parents=True)
    reports = []
    for file in files:
        rel = file.relative_to(root) if root.is_dir() else path_value(file.name)
        original = file.read_text()
        row = {'file': str(rel), 'input_sha256': hashlib.sha256(original.encode()).hexdigest(), 'recovery_complete': False}
        try:
            text, stats = cleanup(original, standard_globals=False if args.preserve_environment else None)
            row.update(status='cleaned', syntax_valid=True, **stats)
        except exception as error:
            text = original
            row.update(status='unchanged', blocked_by=type(error).__name__ + ': ' + str(error)[:250])
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        row['output_sha256'] = hashlib.sha256(text.encode()).hexdigest()
        row['input_bytes'] = len(original.encode())
        row['output_bytes'] = len(text.encode())
        reports.append(row)
    (dest / 'cleanup-report.json').write_text(json.dumps({'files': reports, 'recovery_complete': False, 'note': 'Cleanup does not establish equivalence or full recovery. Recognized generated-child environment wrappers may be specialized under explicit standard-global assumptions. UTF-8 rendering preserves literal bytes; binary values stay escaped.'}, indent=2) + '\n')
    print(str(dest))
    print('Cleaned ' + str(sum((r['status'] == 'cleaned' for r in reports))) + ' / ' + str(len(reports)) + ' candidate files')
    return 0 if all((r['status'] == 'cleaned' for r in reports)) else 2
if __name__ == '__main__':
    raise systemexit(main())
