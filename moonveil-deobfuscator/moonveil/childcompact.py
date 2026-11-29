from builtins import ValueError as valueerror
from .childreadable import walk, names, changed

def compact(tree):
    stats = {'child_dead_stores': 0, 'child_alias_reads': 0, 'numeric_loops_lifted': 0, 'single_iteration_loops_lifted': 0}

    def remove_nops(n):
        if isinstance(n, list):
            return [remove_nops(x) for x in n if x != ('nop',)]
        if isinstance(n, tuple):
            return tuple((remove_nops(x) for x in n))
        return n
    tree = remove_nops(tree)
    locals_ = {a for n in walk(tree) if n and n[0] == 'local' for a in n[1]}

    def pure(e):
        if e[0] == 'table':
            return all((all((pure(x) for x in f[1:])) for f in e[1]))
        return e[0] in ('nil', 'true', 'false', 'num', 'str', 'name')

    def aliasexpr(n, env):
        if isinstance(n, tuple):
            if n and n[0] == 'name' and (n[1] in env):
                stats['child_alias_reads'] += 1
                return env[n[1]]
            return tuple((aliasexpr(x, env) for x in n))
        if isinstance(n, list):
            return [aliasexpr(x, env) for x in n]
        return n

    def aliases(body, initial):
        env = dict(initial)
        out = []
        for s in body:
            t = s[0]
            if t in ('local', 'assign'):
                rhs = aliasexpr(s[2], env)
                lhs = s[1] if t == 'local' else [x if x[0] == 'name' else aliasexpr(x, env) for x in s[1]]
                written = set(lhs) if t == 'local' else {x[1] for x in lhs if x[0] == 'name'}
                env = {k: v for k, v in env.items() if k not in written and (not names(v) & written)}
                if len(lhs) == len(rhs):
                    for a, b in zip(lhs, rhs):
                        key = a if t == 'local' else a[1] if a[0] == 'name' else None
                        if key in locals_ and b[0] in ('nil', 'true', 'false', 'num', 'str', 'name') and (not names(b) & written):
                            env[key] = b
                if t == 'assign' and len(lhs) == len(rhs) == 1 and (lhs[0][0] == 'name') and (lhs == rhs):
                    continue
                out.append((t, lhs, rhs))
            elif t in ('fornum', 'forin'):
                bound = {s[1]} if t == 'fornum' else set(s[1])
                b = s[5] if t == 'fornum' else s[3]
                written = changed(b) | bound
                inside = {k: v for k, v in env.items() if k not in written and (not names(v) & written)}
                if t == 'fornum':
                    out.append((t, s[1], *[aliasexpr(e, env) if e is not None else None for e in s[2:5]], aliases(b, inside)))
                else:
                    out.append((t, s[1], aliasexpr(s[2], env), aliases(b, inside)))
                env = {k: v for k, v in env.items() if k not in written and (not names(v) & written)}
            elif t == 'while':
                written = changed(s[2])
                inside = {k: v for k, v in env.items() if k not in written and (not names(v) & written)}
                out.append((t, aliasexpr(s[1], inside), aliases(s[2], inside)))
                env = {k: v for k, v in env.items() if k not in written and (not names(v) & written)}
            elif t == 'if':
                out.append((t, [(aliasexpr(c, env), aliases(b, env)) for c, b in s[1]], aliases(s[2], env) if s[2] is not None else None))
                written = changed(s)
                env = {k: v for k, v in env.items() if k not in written and (not names(v) & written)}
            elif t == 'do':
                out.append((t, aliases(s[1], env)))
                written = changed(s[1])
                env = {k: v for k, v in env.items() if k not in written and (not names(v) & written)}
            else:
                out.append(aliasexpr(s, env))
        return out

    def liveness(body, after, breaks=frozenset(), continues=frozenset(), count=True):
        live = set(after)
        out = []
        for s in reversed(body):
            t = s[0]
            if t in ('local', 'assign'):
                lhs = s[1]
                rhs = s[2]
                targets = set(lhs) if t == 'local' else {a[1] for a in lhs if a[0] == 'name'}
                eligible = t == 'local' or (len(targets) == len(lhs) and targets <= locals_)
                if eligible and (not targets & live) and all((pure(x) for x in rhs)):
                    if count:
                        stats['child_dead_stores'] += 1
                    if t == 'local':
                        out.append(('local', lhs, []))
                    continue
                if eligible:
                    live -= targets
                live |= names(rhs)
                if t == 'assign':
                    live |= names([a for a in lhs if a[0] != 'name'])
            elif t == 'if':
                branches = []
                incoming = set()
                for c, b in s[1]:
                    new, used = liveness(b, live, breaks, continues, count)
                    branches.append((c, new))
                    incoming |= used | names(c)
                if s[2] is not None:
                    other, used = liveness(s[2], live, breaks, continues, count)
                    incoming |= used
                else:
                    other = None
                    incoming |= live
                s = ('if', branches, other)
                live = incoming
            elif t == 'do':
                b, live = liveness(s[1], live, breaks, continues, count)
                s = ('do', b)
            elif t == 'while':
                afterloop = set(live)
                head = afterloop | names(s[1])
                for _ in range(128):
                    _, used = liveness(s[2], head, afterloop, head, False)
                    new = head | used
                    if new == head:
                        break
                    head = new
                else:
                    raise valueerror('child liveness iteration limit')
                b, _ = liveness(s[2], head, afterloop, head, count)
                s = (t, s[1], b)
                live = head
            elif t in ('fornum', 'forin'):
                bound = {s[1]} if t == 'fornum' else set(s[1])
                b = s[5] if t == 'fornum' else s[3]
                afterloop = set(live)
                head = set(live)
                for _ in range(128):
                    _, used = liveness(b, head, afterloop, head, False)
                    new = head | used - bound
                    if new == head:
                        break
                    head = new
                else:
                    raise valueerror('for-loop liveness iteration limit')
                b, _ = liveness(b, head, afterloop, head, count)
                if t == 'fornum':
                    s = (t, s[1], s[2], s[3], s[4], b)
                    live = head | names(s[2:5])
                else:
                    s = (t, s[1], s[2], b)
                    live = head | names(s[2])
            elif t == 'break':
                live = set(breaks)
            elif t == 'continue':
                live = set(continues)
            elif t == 'return':
                live = names(s[1])
            else:
                live |= names(s)
            out.append(s)
        return (list(reversed(out)), live)

    def declarations(body):
        used = names(body)

        def visit(n):
            if isinstance(n, tuple):
                if n and n[0] == 'local' and (not n[2]):
                    return ('local', [a for a in n[1] if a in used], [])
                return tuple((visit(x) for x in n))
            if isinstance(n, list):
                return [visit(x) for x in n if not (isinstance(x, tuple) and x and (x[0] == 'local') and (not x[1]))]
            return n
        result = visit(body)
        return [s for s in result if not (s[0] == 'local' and (not s[1]))]
    for _ in range(3):
        tree = aliases(tree, {})
        tree, _ = liveness(tree, set())
        tree = declarations(tree)
    from .childloops import lift
    tree, loop_stats = lift(tree)
    stats.update(loop_stats)
    for _ in range(2):
        tree = aliases(tree, {})
        tree, _ = liveness(tree, set())
        tree = declarations(tree)
    tree, extra = lift(tree)
    for key, value in extra.items():
        stats[key] = stats.get(key, 0) + value
    return (tree, stats)
