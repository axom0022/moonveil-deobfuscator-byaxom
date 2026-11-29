from builtins import Exception as exception, TypeError as typeerror, ValueError as valueerror
from collections import deque
from .vendor.moonveil_vm.lparse import parse
from .luatext import decode

def infer(instructions):
    rows = {r['pc']: r for r in instructions}
    incoming = {1: {}}
    pending = deque([1])
    iterations = 0

    def merge(target, facts):
        if target not in incoming:
            incoming[target] = dict(facts)
            pending.append(target)
            return
        combined = {k: v for k, v in incoming[target].items() if facts.get(k) == v}
        if combined != incoming[target]:
            incoming[target] = combined
            pending.append(target)

    def register(expr):
        if expr[0] == 'index' and expr[1] == ('name', 'R') and (expr[2][0] == 'num'):
            try:
                return int(expr[2][1])
            except (valueerror, typeerror):
                pass
        return None

    def walkflow(flow, facts, aliases):
        facts = dict(facts)
        aliases = dict(aliases)

        def evaluate(e):
            reg = register(e)
            if reg is not None:
                return ('reg', reg)
            if e[0] == 'name':
                return aliases.get(e[1])
            if e[0] == 'paren':
                return evaluate(e[1])
            if e[0] == 'str':
                return ('value', decode(e[1]))
            if e[0] == 'call' and e[1] == ('name', 'type') and (len(e[2]) == 1):
                arg = evaluate(e[2][0])
                if arg and arg[0] == 'reg':
                    return ('type', arg[1])
            return None
        for text in flow.get('statements', []):
            for s in parse(text):
                if s[0] in ('local', 'assign'):
                    lhs = [('name', v) for v in s[1]] if s[0] == 'local' else s[1]
                    values = [evaluate(v) for v in s[2]]
                    dynamic_write = any((v[0] == 'index' and v[1] == ('name', 'R') and (register(v) is None) for v in lhs))
                    changed = {register(v) for v in lhs} - {None}
                    if dynamic_write:
                        facts.clear()
                        aliases = {k: v for k, v in aliases.items() if not (v and v[0] in ('reg', 'type'))}
                    for reg in changed:
                        facts.pop(reg, None)
                    aliases = {k: v for k, v in aliases.items() if not (v and v[0] in ('reg', 'type') and (v[1] in changed))}
                    for i, target in enumerate(lhs):
                        value = values[i] if i < len(values) else None
                        if target[0] == 'name':
                            aliases[target[1]] = value
                        elif register(target) is not None and value and (value[0] == 'reg') and (value[1] not in changed) and (value[1] in facts):
                            facts[register(target)] = facts[value[1]]
                elif s[0] not in ('callstat', 'nop'):
                    facts.clear()
                    aliases.clear()
        if flow['kind'] == 'next':
            merge(flow['target'], facts)
        elif flow['kind'] == 'branch':
            cond = parse('return ' + flow['condition'])[0][1][0]
            negate = False
            while cond[0] in ('paren', 'un'):
                if cond[0] == 'paren':
                    cond = cond[1]
                elif cond[1] == 'not':
                    negate = not negate
                    cond = cond[2]
                else:
                    break
            test = None
            if cond[0] == 'bin' and cond[1] in ('==', '~='):
                a, b = (evaluate(cond[2]), evaluate(cond[3]))
                if b and b[0] == 'type':
                    a, b = (b, a)
                if a and b and (a[0] == 'type') and (b[0] == 'value') and (b[1] in (b'function', b'table', b'string', b'number', b'boolean', b'nil', b'thread', b'userdata')):
                    test = (a[1], b[1].decode())
                    negate ^= cond[1] == '~='
            for direction, name in [(True, 'yes'), (False, 'no')]:
                new = dict(facts)
                if test:
                    reg, kind = test
                    positive = direction != negate
                    known = facts.get(reg)
                    if known is not None and (known == kind) != positive:
                        continue
                    if positive:
                        new[reg] = kind
                walkflow(flow[name], new, aliases)
    while pending:
        pc = pending.popleft()
        iterations += 1
        if iterations > 100000:
            raise valueerror('type fact analysis iteration limit')
        row = rows.get(pc)
        if row and 'flow' in row:
            walkflow(row['flow'], incoming[pc], {})
    return incoming

def replay(it, snap, tables, instructions, overrides, entry_body):
    from .v2cfg import stepper_type, expr_type
    facts = infer(instructions)
    proposals = []
    for row in instructions:
        if 'flow' in row or not facts.get(row['pc']):
            continue
        proof = facts[row['pc']]
        proof = {reg: kind for reg, kind in proof.items() if kind == 'function'}
        if not proof:
            continue
        step = stepper_type(it, snap, tables, code_overrides=overrides)
        step.entry_body = entry_body
        initial = {reg: expr_type('R[' + str(reg) + ']', known_truth=True, known_type=kind) for reg, kind in proof.items()}
        from .vm import vmlimit
        try:
            flow = step.tree(row['pc'], initial_registers=initial)
        except vmlimit:
            raise
        except exception:
            continue
        if step.all_closures:
            continue
        proposals.append((row, flow, proof))
    original = {row['pc']: dict(row) for row, flow, proof in proposals}
    for row, flow, proof in proposals:
        row.update(flow=flow, contextual_types={str(k): v for k, v in proof.items()})
    while proposals:
        verified = infer(instructions)
        bad = [item for item in proposals if any((verified.get(item[0]['pc'], {}).get(reg) != kind for reg, kind in item[2].items()))]
        if not bad:
            break
        for row, flow, proof in bad:
            pc = row['pc']
            row.clear()
            row.update(original[pc])
        proposals = [item for item in proposals if item not in bad]
    for row, flow, proof in proposals:
        row.pop('blocked_by', None)
        row['contextual_types_verified'] = True
    return len(proposals)
