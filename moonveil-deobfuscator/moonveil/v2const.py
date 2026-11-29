from builtins import Exception as exception, OverflowError as overflowerror, TypeError as typeerror, ValueError as valueerror
from collections import deque
from .vendor.moonveil_vm.lparse import parse
from .vendor.moonveil_vm.strdec import unlua, lua
from .vendor.moonveil_vm.lemit import b_fn, e_fn
from .vendor.moonveil_vm.luai import truthy

class unknown_type:
    pass
unknown_value = unknown_type()

def evaluate(e, env):
    t = e[0]
    if t == 'name':
        return env.get(e[1], unknown_value)
    if t == 'nil':
        return None
    if t in ('true', 'false'):
        return t == 'true'
    if t == 'num':
        try:
            return int(e[1], 0) if isinstance(e[1], str) else e[1]
        except valueerror:
            try:
                return float(e[1])
            except (valueerror, typeerror):
                return unknown_value
    if t == 'str':
        try:
            return unlua(e[1])
        except exception:
            return unknown_value
    if t == 'paren':
        return evaluate(e[1], env)
    if t == 'un':
        v = evaluate(e[2], env)
        if isinstance(v, unknown_type):
            return unknown_value
        try:
            if e[1] == 'not':
                return not truthy(v)
            if e[1] == '#' and isinstance(v, bytes):
                return len(v)
            if e[1] == '-' and type(v) in (int, float):
                return -v
        except (typeerror, valueerror, overflowerror):
            return unknown_value
    if t == 'bin':
        a = evaluate(e[2], env)
        b = evaluate(e[3], env)
        op = e[1]
        if isinstance(a, unknown_type):
            return unknown_value
        if op == 'and':
            return b if truthy(a) else a
        if op == 'or':
            return a if truthy(a) else b
        if isinstance(b, unknown_type):
            return unknown_value
        try:
            if op == '==':
                return type(a) == type(b) and a == b if isinstance(a, bool) or isinstance(b, bool) else a == b
            if op == '~=':
                return not evaluate(('bin', '==', e[2], e[3]), env)
            if op == '..' and isinstance(a, bytes) and isinstance(b, bytes) and (len(a) + len(b) <= 100000):
                return a + b
            if type(a) not in (int, float) or type(b) not in (int, float):
                return unknown_value
            if op == '+':
                return a + b
            if op == '-':
                return a - b
            if op == '*':
                return a * b
            if op == '/' and b != 0:
                return a / b
            if op == '%' and b != 0:
                return a % b
            if op == '<':
                return a < b
            if op == '>':
                return a > b
            if op == '<=':
                return a <= b
            if op == '>=':
                return a >= b
        except (typeerror, valueerror, overflowerror):
            return unknown_value
    if t == 'call' and e[1][0] == 'name' and (len(e[2]) == 1):
        name = e[1][1]
        v = evaluate(e[2][0], env)
        if isinstance(v, unknown_type):
            return unknown_value
        if name == 'type':
            if v is None:
                return b'nil'
            if isinstance(v, bool):
                return b'boolean'
            if isinstance(v, bytes):
                return b'string'
            if type(v) in (int, float):
                return b'number'
        if name == 'tonumber':
            if type(v) in (int, float):
                return v
            if isinstance(v, bytes):
                try:
                    return float(v)
                except (valueerror, overflowerror):
                    return None
    return unknown_value

def transfer(statements, initial):
    env = dict(initial)
    for text in statements:
        if text.startswith('--'):
            continue
        for st in parse(text):
            if st[0] not in ('local', 'assign'):
                continue
            targets = [('name', v) for v in st[1]] if st[0] == 'local' else st[1]
            values = [evaluate(e, env) for e in st[2]]
            for i, t in enumerate(targets):
                if t[0] != 'name':
                    continue
                value = values[i] if i < len(values) else unknown_value
                if isinstance(value, unknown_type):
                    env.pop(t[1], None)
                else:
                    env[t[1]] = value
    return env

def optimize(graph, entry):
    inputs = {entry: {}}
    todo = deque([entry])
    steps = 0
    while todo:
        name = todo.popleft()
        steps += 1
        if steps > 50000:
            raise valueerror('scalar propagation iteration limit')
        node = graph[name]
        env = transfer(node.get('statements', []), inputs[name])
        if node['kind'] == 'next':
            succ = [node['target']]
        elif node['kind'] == 'branch':
            value = evaluate(parse('return ' + node['condition'])[0][1][0], env)
            succ = [node['yes'], node['no']] if isinstance(value, unknown_type) else [node['yes'] if truthy(value) else node['no']]
        else:
            succ = []
        for target in succ:
            if target not in graph:
                raise valueerror('edge outside CFG')
            if target not in inputs:
                inputs[target] = dict(env)
                todo.append(target)
                continue
            old = inputs[target]
            new = {k: v for k, v in old.items() if k in env and type(v) == type(env[k]) and (v == env[k])}
            if new != old:
                inputs[target] = new
                todo.append(target)
    changed = 0
    for name, node in graph.items():
        if name not in inputs:
            continue
        if node['kind'] == 'branch':
            env = transfer(node.get('statements', []), inputs[name])
            value = evaluate(parse('return ' + node['condition'])[0][1][0], env)
            if not isinstance(value, unknown_type):
                target = node['yes'] if truthy(value) else node['no']
                statements = node.get('statements', [])
                node.clear()
                node.update(kind='next', target=target, statements=statements)
                changed += 1
    return {'pruned_branches': changed, 'iterations': steps}
