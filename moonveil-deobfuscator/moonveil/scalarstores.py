from builtins import ValueError as valueerror
from collections import Counter as counter_value
from .sourcecleanup import resolver_type, walk, names, scalar, cleanup
from .vendor.moonveil_vm.lparse import parse
from .vendor.moonveil_vm.lemit import b_fn

def clean(source):
    resolver = resolver_type(parse(source))
    tree = resolver.block(parse(source), {})
    local = set(resolver.bindings)
    protected = resolver.captured | {n for n, v in resolver.bindings.items() if v[2] == '_ENV'}
    reads = counter_value((n[1] for n in walk(tree) if n and n[0] == 'name'))
    for s in walk(tree):
        if s and s[0] == 'assign':
            for target in s[1]:
                if target[0] == 'name':
                    reads[target[1]] -= 1
    stats = {'scalar_stores_removed': 0}
    kinds = {'local', 'localfunc', 'assign', 'callstat', 'do', 'if', 'while', 'repeat', 'fornum', 'forin', 'return', 'break', 'continue', 'nop', 'funcstat'}

    def safe(e):
        return scalar(e)[0] or (e[0] == 'name' and e[1] in local) or e[0] == 'function'

    def visit(n):
        if isinstance(n, list):
            if n and isinstance(n[0], tuple) and n[0] and isinstance(n[0][0], str) and (n[0][0] in kinds):
                return block(n)
            return [visit(x) for x in n]
        if isinstance(n, tuple):
            return tuple((visit(x) if isinstance(x, (tuple, list)) else x for x in n))
        return n

    def block(body):
        pending = {}
        out = []

        def remove(index):
            old = out[index]
            if old[0] == 'nop':
                return
            out[index] = ('local', old[1], []) if old[0] == 'local' else ('nop',)
            stats['scalar_stores_removed'] += 1
        for raw in body:
            s = visit(raw)
            t = s[0]
            if t not in ('local', 'assign', 'callstat', 'nop'):
                pending.clear()
            targets = [('name', v) for v in s[1]] if t == 'local' else s[1] if t == 'assign' else []
            used = names(s[2]) | names([a for a in targets if a[0] != 'name']) if t in ('local', 'assign') else names(s)
            for name in used:
                pending.pop(name, None)
            for target in targets:
                if target[0] == 'name' and target[1] in pending:
                    remove(pending.pop(target[1]))
            if len(targets) == 1 and targets[0][0] == 'name' and (len(s[2]) == 1):
                name = targets[0][1]
                if name in local - protected and safe(s[2][0]):
                    out.append(s)
                    if not reads[name]:
                        remove(len(out) - 1)
                    else:
                        pending[name] = len(out) - 1
                    continue
            out.append(s)
        return [s for s in out if s[0] != 'nop']

    def trim(body, after, breaks=frozenset(), continues=frozenset(), count=True):
        live = set(after) | protected
        out = []
        for s in reversed(body):
            t = s[0]
            if t in ('local', 'assign'):
                lhs = [('name', v) for v in s[1]] if t == 'local' else s[1]
                targets = {v[1] for v in lhs if v[0] == 'name'}
                eligible = len(targets) == len(lhs) and targets <= local - protected
                if s[2] and eligible and (not targets & live) and all((safe(e) for e in s[2])):
                    if count:
                        stats['scalar_stores_removed'] += 1
                    if t == 'local':
                        out.append(('local', s[1], []))
                    continue
                live -= targets - protected
                live |= names(s[2]) | names([v for v in lhs if v[0] != 'name'])
            elif t == 'if':
                arms = []
                incoming = set()
                for cond, b in s[1]:
                    new, used = trim(b, live, breaks, continues, count)
                    arms.append((cond, new))
                    incoming |= used | names(cond)
                if s[2] is not None:
                    other, used = trim(s[2], live, breaks, continues, count)
                    incoming |= used
                else:
                    other = None
                    incoming |= live
                s = (t, arms, other)
                live = incoming
            elif t == 'do':
                b, live = trim(s[1], live, breaks, continues, count)
                s = (t, b)
            elif t in ('while', 'repeat', 'fornum', 'forin'):
                afterloop = set(live)
                if t == 'while':
                    b = s[2]
                    condition = names(s[1])
                    bound = set()
                elif t == 'repeat':
                    b = s[1]
                    condition = names(s[2])
                    bound = set()
                elif t == 'fornum':
                    b = s[5]
                    condition = set()
                    bound = {s[1]}
                else:
                    b = s[3]
                    condition = set()
                    bound = set(s[1])
                head = afterloop | condition | protected
                for _ in range(128):
                    _, used = trim(b, head, afterloop, head, False)
                    new = head | used - bound
                    if new == head:
                        break
                    head = new
                else:
                    raise valueerror('scalar store liveness iteration limit')
                b, used = trim(b, head, afterloop, head, count)
                if t == 'while':
                    s = (t, s[1], b)
                    live = head
                elif t == 'repeat':
                    s = (t, b, s[2])
                    live = used
                elif t == 'fornum':
                    s = (t, s[1], s[2], s[3], s[4], b)
                    live = head | names(s[2:5])
                else:
                    s = (t, s[1], s[2], b)
                    live = head | names(s[2])
            elif t == 'return':
                live = names(s[1]) | protected
            elif t == 'break':
                live = set(breaks) | protected
            elif t == 'continue':
                live = set(continues) | protected
            else:
                live |= names(s)
            out.append(s)
        return (list(reversed(out)), live)

    def functions(n):
        if isinstance(n, tuple):
            if n and n[0] == 'function':
                return (n[0], n[1], n[2], trim(functions(n[3]), protected)[0])
            return tuple((functions(x) for x in n))
        if isinstance(n, list):
            return [functions(x) for x in n]
        return n
    tree = functions(block(tree))
    tree, _ = trim(tree, protected)
    result, _ = cleanup(b_fn(tree))
    return (result, stats)
