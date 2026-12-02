from builtins import ValueError as valueerror, ArithmeticError as arithmeticerror, RecursionError as recursionerror
from .luafront import unparen
from .luaopt import fold, tonum, walk
from .vmrecognize import nodes


class refused(valueerror):
    pass


def evaluate(function, arguments, cache_name, aliases):
    if function[2] or len(function[1]) != len(arguments) or len(function[3]) > 32:
        raise refused('unsupported memo helper signature')
    local = dict(zip(function[1], arguments))
    memory = {}
    touched = set()
    def expression(value):
        value = unparen(value)
        number = tonum(value)
        if number is not None:
            return number
        if value[0] == 'name' and value[1] in local:
            return local[value[1]]
        if value[0] == 'index' and unparen(value[1]) == ('name', cache_name):
            key = expression(value[2])
            touched.add(key)
            if key not in memory:
                raise refused('memo read before write')
            return memory[key]
        if value[0] == 'bin':
            result = fold(('bin', value[1], ('num', expression(value[2])), ('num', expression(value[3]))))
            number = tonum(result)
            if number is not None:
                return number
        if value[0] == 'un' and value[1] == '-':
            return -expression(value[2])
        if value[0] == 'call' and unparen(value[1])[0] == 'name' and unparen(value[1])[1] in aliases:
            result = 0
            for argument in value[2]:
                number = expression(argument)
                if int(number) != number:
                    raise refused('nonintegral memo bit operation')
                result ^= int(number) & 4294967295
            return result
        raise refused('nonconstant memo helper expression')
    for position, statement in enumerate(function[3]):
        if statement[0] in ('assign', 'local'):
            if len(statement[1]) != 1 or len(statement[2]) != 1:
                raise refused('non-scalar memo assignment')
            values = [expression(value) for value in statement[2]]
            for target, value in zip(statement[1], values):
                if statement[0] == 'local':
                    local[target] = value
                elif target[0] == 'name' and target[1] in local:
                    local[target[1]] = value
                elif target[0] == 'index' and unparen(target[1]) == ('name', cache_name):
                    key = expression(target[2])
                    touched.add(key)
                    memory[key] = value
                else:
                    raise refused('external memo helper mutation')
        elif statement[0] == 'return' and position == len(function[3]) - 1 and len(statement[1]) == 1:
            return expression(statement[1][0]), memory, touched
        else:
            raise refused('unsupported memo helper statement')
    raise refused('memo helper has no scalar return')


def candidate_pairs(tree):
    for node in nodes(tree):
        if node[0] != 'assign' or len(node[1]) != 2 or len(node[2]) != 2 or any(target[0] != 'name' for target in node[1]):
            continue
        values = [unparen(value) for value in node[2]]
        for table_index, function_index in ((0, 1), (1, 0)):
            if values[table_index] == ('table', []) and values[function_index][0] == 'function':
                yield node, node[1][table_index][1], node[1][function_index][1], values[function_index]


def callsite(node, cache, helper):
    if node[0] != 'bin' or node[1] != 'or':
        return None
    cached, call = unparen(node[2]), unparen(node[3])
    if cached[0] != 'index' or unparen(cached[1]) != ('name', cache):
        return None
    if call[0] != 'call' or unparen(call[1]) != ('name', helper):
        return None
    key = tonum(unparen(cached[2]))
    arguments = tuple(tonum(unparen(argument)) for argument in call[2])
    if key is None or any(argument is None for argument in arguments):
        return None
    return key, arguments


def specialized(tree, aliases):
    all_nodes = list(nodes(tree))
    writes = {}
    declarations = {}
    parameters = set()
    for node in all_nodes:
        if node[0] == 'assign':
            for target in node[1]:
                if target[0] == 'name':
                    writes[target[1]] = writes.get(target[1], 0) + 1
        elif node[0] == 'local':
            for name in node[1]:
                declarations[name] = declarations.get(name, 0) + 1
            for name in node[1][:len(node[2])]:
                writes[name] = writes.get(name, 0) + 1
        elif node[0] == 'function':
            parameters.update(node[1])
        elif node[0] in ('fornum', 'forin'):
            names = [node[1]] if node[0] == 'fornum' else node[1]
            parameters.update(names)
        elif node[0] == 'funcstat' and node[1][0] == 'name':
            name = node[1][1]
            writes[name] = writes.get(name, 0) + 1
        elif node[0] == 'localfunc':
            declarations[node[1]] = declarations.get(node[1], 0) + 1
            writes[node[1]] = writes.get(node[1], 0) + 1
    stable_aliases = {name for name in aliases if writes.get(name) == 1 and declarations.get(name, 0) <= 1 and name not in parameters}
    replacements = {}
    for definition, cache, helper, function in candidate_pairs(tree):
        if any(writes.get(name) != 1 or declarations.get(name, 0) > 1 or name in parameters for name in (cache, helper)):
            continue
        allowed = {id(target) for target in definition[1]}
        for node in nodes(function):
            if node[0] == 'index' and unparen(node[1]) == ('name', cache):
                allowed.add(id(unparen(node[1])))
        sites = []
        for node in all_nodes:
            signature = callsite(node, cache, helper)
            if signature is not None:
                sites.append((node, signature))
                allowed.add(id(unparen(unparen(node[2])[1])))
                allowed.add(id(unparen(unparen(node[3])[1])))
        if not sites or any(node[0] == 'name' and node[1] in (cache, helper) and id(node) not in allowed for node in all_nodes):
            continue
        candidate_values = {}
        key_values = {}
        try:
            for _, (key, arguments) in sites:
                result, memory, touched = evaluate(function, arguments, cache, stable_aliases)
                if touched != {key} or memory.get(key) != result or key in key_values and key_values[key] != result:
                    raise refused('memo key/value inconsistency')
                key_values[key] = result
                candidate_values[(cache, helper, key, arguments)] = result
        except (valueerror, arithmeticerror, recursionerror):
            continue
        replacements.update(candidate_values)
    if not replacements:
        return tree
    pairs = {(cache, helper) for cache, helper, _, _ in replacements}
    def replace(node):
        if node[0] == 'bin' and node[1] == 'or':
            for cache, helper in pairs:
                signature = callsite(node, cache, helper)
                if signature is not None:
                    key = (cache, helper, *signature)
                    if key in replacements:
                        return ('num', replacements[key])
        return node
    return walk(tree, replace)
