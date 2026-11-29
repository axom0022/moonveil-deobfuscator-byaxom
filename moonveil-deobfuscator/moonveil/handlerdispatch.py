from builtins import ValueError as valueerror
from collections import Counter as counter_value
from .sourcecleanup import walk, names

def expand(tree, bindings, captured):
    refs = counter_value((n[1] for n in walk(tree) if n and n[0] == 'name'))
    writes = counter_value((n[1] for s in walk(tree) if s and s[0] == 'assign' for n in s[1] if n[0] == 'name'))
    definitions = {}
    stats = {'handler_tables_expanded': 0, 'handler_functions_inlined': 0}
    for s in walk(tree):
        if not s or s[0] not in ('local', 'assign'):
            continue
        lhs = [('name', n) for n in s[1]] if s[0] == 'local' else s[1]
        if len(lhs) != len(s[2]):
            continue
        for a, b in zip(lhs, s[2]):
            if a[0] != 'name' or a[1] not in bindings or writes[a[1]] != (0 if s[0] == 'local' else 1):
                continue
            if b[0] != 'table' or not b[1]:
                continue
            arms = {}
            for f in b[1]:
                if f[0] != 'kv' or f[1][0] != 'num' or f[2][0] != 'function' or f[2][1] or f[2][2]:
                    break
                if f[1] in arms:
                    break
                arms[f[1]] = f[2][3]
            else:
                if len(arms) == len(b[1]) and refs[a[1]] == (1 if s[0] == 'local' else 2):
                    definitions[a[1]] = (b, arms)
    consumed = set()

    def sequence(body):
        result = []
        active = set()
        for original in body:
            s = visit(original)
            if s[0] in ('local', 'assign'):
                lhs = [('name', n) for n in s[1]] if s[0] == 'local' else s[1]
                for a, b in zip(lhs, s[2]):
                    if a[0] == 'name' and a[1] in definitions and (b[0] == 'table'):
                        definitions[a[1]] = (b, {f[1]: f[2][3] for f in b[1]})
                        active.add(a[1])
            if s[0] == 'repeat':
                new = trampoline(s, active)
                if new is not None:
                    s = new
            result.append(s)
        return result
    statement_types = {'local', 'assign', 'localfunc', 'callstat', 'return', 'if', 'while', 'repeat', 'fornum', 'forin', 'do', 'break', 'continue', 'nop', 'funcstat'}

    def visit(n):
        if isinstance(n, list):
            if not n or (isinstance(n[0], tuple) and n[0] and isinstance(n[0][0], str) and (n[0][0] in statement_types)):
                return sequence(n)
            return [visit(x) for x in n]
        if isinstance(n, tuple):
            return tuple((visit(x) if isinstance(x, (tuple, list)) else x for x in n))
        return n

    def scratch_private(slot, loop):
        if slot[0] == 'name':
            return slot[1] in bindings and slot[1] not in captured and (refs[slot[1]] == 3)
        if slot[0] != 'index' or slot[1][0] != 'name' or slot[2][0] != 'num':
            return False
        base = slot[1][1]
        if base not in bindings:
            return False
        if sum((n == slot for n in walk(tree))) != 3:
            return False
        init = []
        safe = [True]

        def uses(n, parent=None, pos=None):
            if not isinstance(n, (list, tuple)):
                return
            if n == ('name', base):
                if parent and parent[0] == 'index' and (pos == 1) and (parent[2][0] == 'num'):
                    return
                if parent and parent[0] == 'assign' and (pos == 1):
                    return
                safe[0] = False
            for i, x in enumerate(n):
                if isinstance(x, (list, tuple)):
                    uses(x, n, i)
        total = refs[base]
        indexed = sum((n[0] == 'index' and n[1] == ('name', base) and (n[2][0] == 'num') for n in walk(tree) if n))
        assigned = 0
        for s in walk(tree):
            if not s or s[0] not in ('local', 'assign'):
                continue
            lhs = [('name', v) for v in s[1]] if s[0] == 'local' else s[1]
            for a, b in zip(lhs, s[2]):
                if a == ('name', base):
                    if b != ('table', []):
                        return False
                    assigned += 1
        return assigned == 1 and total == indexed + writes[base]

    def returns(body):
        out = []
        for s in body:
            t = s[0]
            if t == 'return':
                if not s[1] or s[1] == [('nil',)] or s[1] == [('false',)]:
                    out.append(('continue',))
                elif s[1] == [('true',)]:
                    out.append(('break',))
                else:
                    raise valueerror('nonliteral dispatch helper return')
            elif t == 'if':
                out.append((t, [(c, returns(b)) for c, b in s[1]], None if s[2] is None else returns(s[2])))
            elif t == 'do':
                out.append((t, returns(s[1])))
            elif t in ('while', 'repeat', 'fornum', 'forin'):

                def direct(n):
                    if not isinstance(n, (tuple, list)):
                        return False
                    if isinstance(n, tuple) and n and (n[0] == 'function'):
                        return False
                    if isinstance(n, tuple) and n and (n[0] == 'return'):
                        return True
                    return any((direct(x) for x in n if isinstance(x, (tuple, list))))
                if direct(s):
                    raise valueerror('dispatch helper returns through nested loop')
                out.append(s)
            elif t in ('break', 'continue'):
                raise valueerror('unexpected dispatch helper control')
            else:
                out.append(s)
        return out

    def trampoline(loop, active):
        if len(loop[1]) != 1 or loop[1][0][0] != 'while' or loop[1][0][1] != ('true',):
            return None
        body = [s for s in loop[1][0][2] if s[0] != 'nop']
        if len(body) != 2:
            return None
        fetch, guard = body
        if fetch[0] != 'assign' or len(fetch[1]) != len(fetch[2]) or len(fetch[1]) != 1:
            return None
        slot = fetch[1][0]
        value = fetch[2][0]
        if value[0] != 'index' or value[1][0] != 'name' or value[2][0] != 'name':
            return None
        table = value[1][1]
        state = value[2]
        if table not in active or table in consumed or (not scratch_private(slot, loop)):
            return None
        if guard[0] != 'if' or not guard[1]:
            return None
        cond, yes = guard[1][0]
        if cond != ('bin', '~=', slot, ('nil',)):
            return None
        expected = ('if', [(('call', slot, []), [('break',)])], None)
        if yes != [expected]:
            return None
        arms = []
        try:
            for key, b in definitions[table][1].items():
                arms.append((('bin', '==', state, key), returns(b) + [('continue',)]))
        except valueerror:
            return None
        arms += guard[1][1:]
        consumed.add(table)
        stats['handler_tables_expanded'] += 1
        stats['handler_functions_inlined'] += len(arms)
        return ('repeat', [('while', ('true',), [('if', arms, guard[2])])], loop[2])
    tree = sequence(tree)

    def prune(n):
        if not isinstance(n, (tuple, list)):
            return n
        if isinstance(n, list):
            return [prune(x) for x in n]
        if n and n[0] in ('local', 'assign'):
            lhs = [('name', v) for v in n[1]] if n[0] == 'local' else n[1]
            if len(lhs) == len(n[2]):
                kept = [(a, b) for a, b in zip(lhs, n[2]) if not (a[0] == 'name' and a[1] in consumed)]
                if not kept:
                    return ('nop',)
                return (n[0], [a[1] for a, b in kept] if n[0] == 'local' else [a for a, b in kept], [prune(b) for a, b in kept])
        return tuple((prune(x) for x in n))
    return (prune(tree), stats)
