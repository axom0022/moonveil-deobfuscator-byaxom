from builtins import Exception as exception, OverflowError as overflowerror, TypeError as typeerror, ValueError as valueerror, ZeroDivisionError as zerodivisionerror
from collections import deque
from .vendor.moonveil_vm.lparse import parse
from .vendor.moonveil_vm.strdec import unlua
from .vendor.moonveil_vm.luai import truthy

class unknown_type:
    pass
unknown_value = unknown_type()

def literal_returns(proto, *, max_states=12000, max_keys=128, max_bytes=4096):
    if any((not r.get('dominance_verified') for r in proto.get('normalization', []))):
        return {'keys': [], 'states': 0, 'incomplete': True, 'normalization_blocked': True, 'host_api_calls_executed': 0, 'external_conditions_assumed': False}
    instructions = {r['pc']: r for r in proto['instructions']}
    queue = deque([(1, {})])
    seen = set()
    keys = set()
    incomplete = False
    states = 0

    def value(e, env):
        t = e[0]
        if t == 'num':
            v = e[1]
            try:
                return int(v, 0) if isinstance(v, str) else v
            except valueerror:
                try:
                    return float(v)
                except (valueerror, typeerror):
                    return unknown_value
        if t == 'str':
            try:
                return unlua(e[1])
            except exception:
                return unknown_value
        if t == 'nil':
            return None
        if t in ('true', 'false'):
            return t == 'true'
        if t == 'paren':
            return value(e[1], env)
        if t == 'name':
            return env.get(e[1], unknown_value)
        if t == 'index':
            obj = value(e[1], env)
            key = value(e[2], env)
            if isinstance(obj, dict) and (not isinstance(key, unknown_type)):
                return obj.get(key, unknown_value)
            return unknown_value
        if t == 'bin':
            a = value(e[2], env)
            b = value(e[3], env)
            op = e[1]
            if isinstance(a, unknown_type) or isinstance(b, unknown_type):
                return unknown_value
            try:
                if op == 'and':
                    return b if truthy(a) else a
                if op == 'or':
                    return a if truthy(a) else b
                if op == '..':
                    if isinstance(a, bytes) and isinstance(b, bytes) and (len(a) + len(b) <= max_bytes):
                        return a + b
                    return unknown_value
                if op == '==':
                    return a == b
                if op == '~=':
                    return a != b
                if op == '<':
                    return a < b
                if op == '>':
                    return a > b
                if op == '<=':
                    return a <= b
                if op == '>=':
                    return a >= b
                if op == '+':
                    return a + b
                if op == '-':
                    return a - b
                if op == '*':
                    return a * b
                if op == '/':
                    return a / b
                if op == '%':
                    return a % b
            except (typeerror, valueerror, zerodivisionerror, overflowerror):
                return unknown_value
        if t == 'un':
            a = value(e[2], env)
            if isinstance(a, unknown_type):
                return unknown_value
            try:
                if e[1] == 'not':
                    return not truthy(a)
                if e[1] == '#':
                    return len(a)
                if e[1] == '-':
                    return -a
            except (typeerror, valueerror):
                return unknown_value
        return unknown_value
    parsed = {}

    def statement(text, env):
        if text.startswith('--'):
            return
        if text not in parsed:
            parsed[text] = parse(text)
        for st in parsed[text]:
            if st[0] not in ('local', 'assign'):
                continue
            targets = [('name', n) for n in st[1]] if st[0] == 'local' else st[1]
            vals = [value(e, env) for e in st[2]]
            for i, target in enumerate(targets):
                v = vals[i] if i < len(vals) else unknown_value
                if target[0] == 'name':
                    env[target[1]] = v
                elif target[0] == 'index' and target[1] == ('name', 'R'):
                    key = value(target[2], env)
                    if not isinstance(key, unknown_type):
                        env['R'][key] = v

    def descend(flow, env):
        nonlocal incomplete
        env = dict(env)
        env['R'] = dict(env['R'])
        for text in flow.get('statements', []):
            statement(text, env)
        if flow['kind'] == 'branch':
            cond = value(parse('return ' + flow['condition'])[0][1][0], env)
            if isinstance(cond, unknown_type):
                descend(flow['yes'], env)
                descend(flow['no'], env)
            else:
                descend(flow['yes'] if truthy(cond) else flow['no'], env)
        elif flow['kind'] == 'next':
            queue.append((flow['target'], env['R']))
        elif flow['kind'] == 'return':
            for expression in flow['values']:
                result = value(parse('return ' + expression)[0][1][0], env)
                if isinstance(result, bytes) and len(result) <= max_bytes:
                    keys.add(result)
                else:
                    incomplete = True
    while queue and states < max_states and (len(keys) < max_keys):
        pc, regs = queue.popleft()
        signature = (pc, tuple(sorted(((k, type(v).__name__, v) for k, v in regs.items() if isinstance(k, int) and (not isinstance(v, unknown_type)) and isinstance(v, (bytes, int, float, bool, type(None)))))))
        if signature in seen:
            continue
        seen.add(signature)
        states += 1
        row = instructions.get(pc)
        if row is None or 'flow' not in row:
            incomplete = True
            continue
        descend(row['flow'], {'R': regs})
    return {'keys': [k.hex() for k in sorted(keys, key=lambda v: (len(v), v))], 'states': states, 'incomplete': incomplete or bool(queue), 'host_api_calls_executed': 0, 'external_conditions_assumed': False}
