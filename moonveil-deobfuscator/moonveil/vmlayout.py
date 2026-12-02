from builtins import ValueError as valueerror
from collections import defaultdict
from .luaopt import tonum
from .luafront import unparen, parseerror
from .luair import parse
from .vmrecognize import nodes, bindings, find_deserializer
from .vmtrace import machine_type


def number_key(value):
    number = tonum(unparen(value))
    if number is None or int(number) != number:
        return None
    return str(int(number))


def deserializer_function(tree):
    name = find_deserializer(tree)
    candidates = [unparen(value) for _, bound, value in bindings(tree) if bound == name]
    if len(candidates) != 1 or candidates[0][0] != 'function':
        raise valueerror('deserializer binding missing or ambiguous')
    return candidates[0]


def record_shapes(function, width):
    shapes = []
    for node in nodes(function):
        if node[0] != 'table' or len(node[1]) != width:
            continue
        fields = {}
        for entry in node[1]:
            if entry[0] != 'kv':
                break
            key = number_key(entry[1])
            if key is None or key in fields:
                break
            fields[key] = entry[2]
        else:
            shapes.append(fields)
    if len(shapes) != 1:
        raise valueerror('prototype/row record shape missing or ambiguous')
    return shapes[0]


def expression_numbers(expression):
    return {number for node in nodes(expression) if (number := tonum(node)) is not None}


def shifted_byte(expression, offset):
    expression = unparen(expression)
    if expression[0] != 'call' or len(expression[2]) != 2:
        return False
    source, mask = map(unparen, expression[2])
    if tonum(mask) != 255 or source[0] != 'call' or len(source[2]) != 2:
        return False
    return tonum(unparen(source[2][1])) == offset


def unique_field(evidence, role):
    candidates = evidence.get(role, set())
    if len(candidates) != 1:
        raise valueerror('instruction field missing or ambiguous: ' + role)
    return next(iter(candidates))


def extract_fld(tree):
    function = deserializer_function(tree)
    shape = record_shapes(function, 15)
    evidence = defaultdict(set)
    assignments = defaultdict(list)
    definitions = {}
    for node in nodes(function):
        if node[0] not in ('local', 'assign'):
            continue
        targets = [('name', name) for name in node[1]] if node[0] == 'local' else node[1]
        updates = []
        for target, value in zip(targets, node[2]):
            value = unparen(value)
            if target[0] == 'name':
                signature = expression_numbers(value)
                category = None
                if 65535 in signature:
                    category = 'D'
                elif signature.intersection({32768, 65536}):
                    category = 'sD'
                elif signature.intersection({8388608, 16777216}):
                    category = 'sE'
                elif value[0] == 'name':
                    category = definitions.get(value[1])
                elif value[0] == 'call' and len(value[2]) == 2 and tonum(unparen(value[2][1])) == 30:
                    category = 'kind'
                updates.append((target[1], category))
                continue
            if target[0] != 'index':
                continue
            key = number_key(target[2])
            if key not in shape:
                continue
            assignments[key].append(value)
            for role, shift in (('A', 8), ('B', 16), ('C', 24)):
                if shifted_byte(value, shift):
                    evidence[role].add(key)
            if value[0] == 'name' and definitions.get(value[1]) is not None:
                evidence[definitions[value[1]]].add(key)
            for part in nodes(value):
                if part[0] == 'call' and len(part[2]) == 3 and [tonum(unparen(argument)) for argument in part[2][1:]] == [31, 1]:
                    evidence['f1'].add(key)
                    base = unparen(part[2][0])
                    if base[0] == 'index' and number_key(base[2]) in shape:
                        evidence['aux'].add(number_key(base[2]))
        definitions.update(updates)
    machine = machine_type(tree)
    for value in machine.fetch[1][2]:
        value = unparen(value)
        if value[0] == 'index' and unparen(value[1]) == ('name', machine.qvar):
            key = number_key(value[2])
            if key in shape:
                evidence['op'].add(key)
    for key, values in assignments.items():
        lookups = [value for value in values if value[0] == 'index' and unparen(value[2])[0] == 'bin' and unparen(value[2])[1] == '+' and tonum(unparen(unparen(value[2])[3])) == 1]
        if len(lookups) >= 5:
            evidence['k1'].add(key)
        elif len(lookups) == len(values) == 2:
            evidence['k2'].add(key)
        elif len(lookups) == len(values) == 1:
            evidence['k3'].add(key)
    roles = ('A', 'B', 'C', 'D', 'sD', 'sE', 'kind', 'f1', 'aux', 'op', 'k1', 'k2', 'k3')
    result = {role: unique_field(evidence, role) for role in roles}
    if len(set(result.values())) != len(result):
        raise valueerror('instruction fields overlap')
    return result


def upvalue_field(handler_text, candidates):
    witnesses = set()
    previous = None
    for line in handler_text.splitlines():
        try:
            statements = parse(line.strip())
        except (valueerror, parseerror):
            previous = None
            continue
        if len(statements) != 1 or statements[0][0] != 'assign' or len(statements[0][1]) != 1 or len(statements[0][2]) != 1:
            previous = None
            continue
        target, value = statements[0][1][0], unparen(statements[0][2][0])
        if value[0] == 'index' and previous is not None and unparen(value[1]) == previous:
            key = number_key(value[2])
            if key in candidates:
                witnesses.add(key)
        previous = None
        if target[0] == 'name' and value[0] == 'index':
            index = unparen(value[2])
            if index[0] == 'bin' and index[1] == '+' and tonum(unparen(index[3])) == 1:
                previous = target
    if len(witnesses) > 1:
        raise valueerror('upvalue field witnesses conflict')
    return next(iter(witnesses)) if witnesses else None


def extract_proto(tree, target, handler_text):
    shape = record_shapes(deserializer_function(tree), 6)
    numeric = [key for key in shape if type(target.get(key)) is int]
    names = [key for key in shape if isinstance(target.get(key), str)]
    tables = [key for key in shape if isinstance(target.get(key), dict)]
    if len(numeric) != 3 or len(names) != 1 or len(tables) != 2:
        raise valueerror('prototype record value types do not match supported layout')
    result = {'name': names[0]}
    for key in tables:
        value = target[key]
        if any(isinstance(row, dict) and any(isinstance(field, dict) for field in row.values()) for row in value.values()):
            result['children'] = key
        elif value:
            result['code'] = key
    if 'code' in result and 'children' not in result:
        result['children'] = next(key for key in tables if key != result['code'])
    if 'children' in result and 'code' not in result:
        result['code'] = next(key for key in tables if key != result['children'])
    if 'code' not in result or 'children' not in result:
        raise valueerror('code and child tables ambiguous')
    numeric.sort(key=lambda key: target[key])
    result['nslots'] = numeric[-1]
    result['nups'] = upvalue_field(handler_text, set(numeric)) or numeric[0]
    remaining = set(numeric) - {result['nslots'], result['nups']}
    if len(remaining) != 1:
        raise valueerror('prototype scalar fields ambiguous')
    result['nparams'] = remaining.pop()
    return result


def extract_layout(tree, target, handler_text):
    return extract_fld(tree), extract_proto(tree, target, handler_text)
