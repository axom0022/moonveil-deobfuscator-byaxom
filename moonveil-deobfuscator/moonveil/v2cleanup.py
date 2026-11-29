from .vendor.moonveil_vm.lparse import parse
from .vendor.moonveil_vm.lemit import b_fn
from .vendor.moonveil_vm.strdec import unlua

def walk(n):
    if isinstance(n, (list, tuple)):
        yield n
        for v in n:
            yield from walk(v)

def count(n, name):
    return sum((v == ('name', name) for v in walk(n) if isinstance(v, tuple)))

def substitute(n, name, value):
    if n == ('name', name):
        return value
    if isinstance(n, tuple):
        return tuple((substitute(v, name, value) for v in n))
    if isinstance(n, list):
        return [substitute(v, name, value) for v in n]
    return n

def writes(st, name):
    for node in walk(st):
        if not node:
            continue
        if node[0] == 'assign' and ('name', name) in node[1]:
            return True
        if node[0] == 'local' and name in node[1]:
            return True
    return False

def clean(source):
    changes = [0]

    def block(body):
        body = list(body)
        for i, st in enumerate(body):
            if st[0] == 'if':
                body[i] = ('if', [(c, block(b)) for c, b in st[1]], block(st[2]) if st[2] is not None else None)
            elif st[0] == 'while':
                body[i] = ('while', st[1], block(st[2]))
            elif st[0] == 'repeat':
                body[i] = ('repeat', block(st[1]), st[2])
            elif st[0] == 'do':
                body[i] = ('do', block(st[1]))
        for _ in range(200):
            changed = False
            for i, st in enumerate(body):
                if st[0] != 'local' or len(st[1]) != 1 or len(st[2]) != 1:
                    continue
                name = st[1][0]
                value = st[2][0]
                if not name.startswith('p'):
                    continue
                remaining = body[i + 1:]
                uses = count(remaining, name)
                if uses == 0:
                    if value[0] in ('name', 'nil', 'num', 'str', 'true', 'false'):
                        del body[i]
                        changed = True
                        break
                    if value[0] == 'call' and value[1][0] == 'index' and (value[1][1] == ('name', 'table')) and (value[1][2][0] == 'str') and (unlua(value[1][2][1]) == b'pack') and (len(value[2]) == 1) and (value[2][0][0] in ('call', 'mcall')):
                        body[i] = ('callstat', value[2][0])
                        changed = True
                        break
                    if value[0] == 'call' and value[1] == ('name', 'type') and (len(value[2]) == 1) and (value[2][0][0] == 'name'):
                        del body[i]
                        changed = True
                        break
                if i + 1 < len(body):
                    following = body[i + 1]
                    if following[0] == 'assign' and len(following[1]) == len(following[2]) == 1 and (following[1][0][0] == 'name') and (following[2][0] == ('name', name)) and (uses == 1):
                        body[i:i + 2] = [('assign', following[1], [value])]
                        changed = True
                        break
                if uses != 1 or value[0] not in ('name', 'nil', 'num', 'str', 'true', 'false'):
                    continue
                dependency = value[1] if value[0] == 'name' else None
                for j in range(i + 1, len(body)):
                    target = body[j]
                    if count(target, name):
                        if target[0] in ('assign', 'local', 'callstat', 'return'):
                            body[j] = substitute(target, name, value)
                            del body[i]
                            changed = True
                        break
                    if dependency is not None and writes(target, dependency):
                        break
            if not changed:
                break
            changes[0] += 1
        return body
    result = block(parse(source))
    return (b_fn(result), changes[0])
