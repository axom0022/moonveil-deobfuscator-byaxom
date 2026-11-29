from builtins import OverflowError as overflowerror, ValueError as valueerror
from .childreadable import names, changed, walk
from .vendor.moonveil_vm.lemit import pyval

def un(e):
    while isinstance(e, tuple) and e and (e[0] == 'paren'):
        e = e[1]
    return e

def one(s, tag='assign'):
    return s[0] == tag and len(s[1]) == len(s[2]) == 1

def number(e):
    e = un(e)
    if e[0] != 'num':
        return None
    try:
        return pyval(e[1]) if isinstance(e[1], str) else e[1]
    except (valueerror, overflowerror):
        return None

def observed(suffix, name):
    for s in suffix:
        if s[0] == 'assign' and ('name', name) in s[1] and (name not in names(s[2])):
            return False
        if name in names(s):
            return True
    return False

def pack_next(s):
    if not one(s, 'local'):
        return None
    call = un(s[2][0])
    if call[0] != 'call' or call[1] != ('index', ('name', 'table'), ('str', "'pack'")) or len(call[2]) != 1:
        return None
    inner = un(call[2][0])
    if inner[0] != 'call' or inner[1] != ('name', 'next') or len(inner[2]) != 2:
        return None
    return (s[1][0], inner[2][0], inner[2][1])

def extraction(s, pack, index):
    return one(s) and s[1][0][0] == 'name' and (un(s[2][0]) == ('index', ('name', pack), ('num', str(index))))

def lift(body):
    stats = {'numeric_loops_lifted': 0, 'single_iteration_loops_lifted': 0, 'generic_loops_lifted': 0, 'table_constructors_folded': 0}

    def block(body, parent_after=()):
        out = []
        i = 0
        while i < len(body):
            s = body[i]
            suffix = body[i + 1:] + list(parent_after)
            if one(s) and s[1][0][0] == 'name' and (i + 1 < len(body)) and (body[i + 1][0] == 'while'):
                loop = body[i + 1]
                b = loop[2]
                counter = s[1][0]
                start = number(s[2][0])
                tail = b[-3:] if len(b) >= 3 else []
                if loop[1] == ('true',) and start is not None and (len(tail) == 3) and one(tail[0], 'local') and (tail[0][2] == [counter]) and one(tail[1]) and (tail[1][1] == [counter]):
                    old = ('name', tail[0][1][0])
                    inc = un(tail[1][2][0])
                    guard = tail[2]
                    if inc[0] == 'bin' and inc[1] == '+' and (un(inc[2]) == counter) and (guard[0] == 'if') and (len(guard[1]) == 1):
                        cond = un(guard[1][0][0])
                        test = ()
                        if guard[1][0][1] == [('break',)] and guard[2] == [('continue',)] and (cond[0] == 'un') and (cond[1] == 'not'):
                            test = un(cond[2])
                        elif guard[1][0][1] == [('continue',)] and guard[2] == [('break',)]:
                            test = cond
                        if test and test[0] == 'bin' and (test[1] == '<=') and (un(test[2]) == ('bin', '+', old, inc[3])):
                            step = number(inc[3])
                            limit = number(test[3])
                            prefix = b[:-3]
                            if step is not None and limit is not None and (0 < step) and (start <= limit) and (abs(limit) + abs(step) < 2 ** 53) and (counter[1] not in changed(prefix)) and (not any((n and n[0] in ('break', 'continue', 'return') for n in walk(prefix)))) and (not observed(body[i + 2:] + list(parent_after), counter[1])):
                                out.append(('fornum', counter[1], s[2][0], test[3], None if step == 1 else inc[3], block(prefix)))
                                stats['numeric_loops_lifted'] += 1
                                i += 2
                                continue
            if one(s) and s[2] == [('true',)] and (s[1][0][0] == 'name') and (i + 1 < len(body)):
                flag = s[1][0]
                loop = body[i + 1]
                if loop[0] == 'while' and loop[1] == ('true',) and (len(loop[2]) == 1) and (loop[2][0][0] == 'if'):
                    g = loop[2][0]
                    positive = len(g[1]) == 1 and un(g[1][0][0]) == flag and (g[2] == [('break',)])
                    negative = len(g[1]) == 1 and un(g[1][0][0]) == ('un', 'not', flag) and (g[1][0][1] == [('break',)])
                    if positive or negative:
                        b = g[1][0][1] if positive else g[2] or []
                        if len(b) >= 2 and b[-1] == ('continue',) and (b[-2] == ('assign', [flag], [('false',)])) and (flag[1] not in names(b[:-2])) and (not any((n and n[0] in ('break', 'continue') for n in walk(b[:-2])))):
                            out.append(('do', block(b[:-1])))
                            stats['single_iteration_loops_lifted'] += 1
                            i += 2
                            continue
            if s[0] == 'while' and s[1] == ('true',) and (len(s[2]) == 4):
                b = s[2]
                p = pack_next(b[0])
                guard = b[3]
                if p and extraction(b[1], p[0], 1) and extraction(b[2], p[0], 2) and (guard[0] == 'if') and (len(guard[1]) == 1):
                    key = b[1][1][0]
                    val = b[2][1][0]
                    cond = un(guard[1][0][0])
                    yes = guard[1][0][1]
                    if cond == ('bin', '~=', key, ('nil',)) and guard[2] == [('break',)] and (len(yes) >= 2) and (yes[0] == ('assign', [p[2]], [key])) and (yes[-1] == ('continue',)) and (p[2][0] == 'name'):
                        payload = yes[1:-1]
                        forbidden = {key[1], val[1], p[2][1], p[0]}
                        if not forbidden & changed(payload) and (not p[2][1] in names(payload)) and (not any((observed(suffix, n) for n in forbidden))) and (not any((n and n[0] in ('break', 'continue', 'return') for n in walk(payload)))):
                            out.append(('forin', [key[1], val[1]], [('name', 'next'), p[1], p[2]], block(payload)))
                            stats['generic_loops_lifted'] += 1
                            i += 1
                            continue
            if len(body) - i >= 5:
                p = pack_next(s)
                if p and extraction(body[i + 1], p[0], 1) and extraction(body[i + 2], p[0], 2):
                    key = body[i + 1][1][0]
                    val = body[i + 2][1][0]
                    ctl = body[i + 3]
                    guard = body[i + 4]
                    if one(ctl) and ctl[2] == [key] and (guard[0] == 'if') and (len(guard[1]) == 1) and (un(guard[1][0][0]) == ('bin', '==', key, ('nil',))) and (not guard[1][0][1]) and guard[2] and (len(guard[2]) == 1):
                        loop = guard[2][0]
                        b = loop[2] if loop[0] == 'while' and loop[1] == ('true',) else []
                        q = pack_next(b[-5]) if len(b) >= 5 else None
                        if q and q[1] == p[1] and (q[2] == ctl[1][0]) and extraction(b[-4], q[0], 1) and (b[-4][1] == [key]) and extraction(b[-3], q[0], 2) and (b[-3][1] == [val]) and (b[-2] == ctl) and (b[-1] == ('if', [(guard[1][0][0], [('break',)])], [('continue',)])):
                            written = changed(b[:-5])
                            forbidden = {key[1], val[1], ctl[1][0][1]}
                            if not forbidden & written and (not any((observed(body[i + 5:] + list(parent_after), n) for n in forbidden))) and (not any((n and n[0] in ('break', 'continue') for n in walk(b[:-5])))):
                                out.append(('forin', [key[1], val[1]], [('name', 'next'), p[1], p[2]], block(b[:-5])))
                                stats['generic_loops_lifted'] += 1
                                i += 5
                                continue
            if s[0] == 'do':
                s = ('do', block(s[1], suffix))
            elif s[0] == 'while':
                s = ('while', s[1], block(s[2], suffix))
            elif s[0] == 'if':
                s = ('if', [(c, block(b, suffix)) for c, b in s[1]], block(s[2], suffix) if s[2] is not None else None)
            out.append(s)
            i += 1
        return out

    def polish(body):
        result = []
        for position, s in enumerate(body):
            if s[0] == 'do':
                b = polish(s[1])
                forbidden = {'local', 'localfunc', 'break', 'continue'}
                if position != len(body) - 1:
                    forbidden.add('return')
                if all((x[0] not in forbidden for x in b)):
                    result.extend(b)
                else:
                    result.append(('do', b))
            elif s[0] == 'while':
                result.append(('while', s[1], polish(s[2])))
            elif s[0] == 'if':
                result.append(('if', [(c, polish(b)) for c, b in s[1]], polish(s[2]) if s[2] is not None else None))
            elif s[0] == 'forin':
                result.append(('forin', s[1], s[2], polish(s[3])))
            elif s[0] == 'fornum':
                result.append(('fornum', s[1], s[2], s[3], s[4], polish(s[5])))
            else:
                result.append(s)
        body = result
        out = []
        i = 0
        while i < len(body):
            s = body[i]
            if one(s, 'local') and i + 2 < len(body):
                call = un(s[2][0])
                a = body[i + 1]
                loop = body[i + 2]
                if call[0] == 'call' and call[1] == ('index', ('name', 'table'), ('str', "'pack'")) and (len(call[2]) == 1):
                    inner = un(call[2][0])
                    if inner[0] == 'call' and inner[1] == ('name', 'pairs') and (len(inner[2]) == 1) and extraction(a, s[1][0], 2) and (loop[0] == 'forin') and (loop[2] == [('name', 'next'), a[1][0], ('nil',)]) and (not {s[1][0], a[1][0][1]} & names(loop[3])) and (not any((observed(body[i + 3:], n) for n in (s[1][0], a[1][0][1])))):
                        out.append(('forin', loop[1], [inner], loop[3]))
                        i += 3
                        continue
            if one(s) and s[1][0][0] == 'name' and (s[2] == [('table', [])]):
                target = s[1][0]
                fields = []
                j = i + 1
                while j < len(body) and one(body[j]):
                    a = body[j]
                    left = a[1][0]
                    if left[0] != 'index' or left[1] != target or number(left[2]) != len(fields) + 1 or (a[2][0][0] not in ('str', 'num', 'true', 'false')):
                        break
                    fields.append(('v', a[2][0]))
                    j += 1
                if fields:
                    out.append(('assign', [target], [('table', fields)]))
                    stats['table_constructors_folded'] += 1
                    i = j
                    continue
            out.append(s)
            i += 1
        body = out
        out = []
        i = 0
        while i < len(body):
            s = body[i]
            if one(s) and s[1][0][0] == 'name' and (s[2][0][0] == 'table') and (i + 1 < len(body)):
                target = s[1][0]
                loop = body[i + 1]
                if loop[0] == 'forin' and loop[2] == [('call', ('name', 'pairs'), [target])] and (not (target[1] in names(loop[3]) and target[1] not in loop[1])) and (not observed(body[i + 2:], target[1])):
                    out.append(('forin', loop[1], [('call', ('name', 'pairs'), [s[2][0]])], loop[3]))
                    i += 2
                    continue
            out.append(s)
            i += 1
        return out
    return (polish(block(body)), stats)
