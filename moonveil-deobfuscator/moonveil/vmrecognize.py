from .luafront import unparen
from .luatext import decode


def nodes(value):
    pending = [value]
    while pending:
        current = pending.pop()
        if isinstance(current, (tuple, list)):
            if isinstance(current, tuple) and current and isinstance(current[0], str):
                yield current
                pending.extend(reversed(current[1:]))
            else:
                pending.extend(reversed(current))


def bindings(statements):
    for position, statement in enumerate(statements):
        kind = statement[0]
        if kind == 'localfunc':
            yield position, statement[1], statement[2]
        elif kind in ('assign', 'local'):
            for target, expression in zip(statement[1], statement[2]):
                if kind == 'local':
                    yield position, target, expression
                elif target[0] == 'name':
                    yield position, target[1], expression


def string_value(expression):
    expression = unparen(expression)
    if not expression or expression[0] != 'str':
        return None
    return decode(expression[1])


def xor_aliases(statements):
    aliases = set()
    for _, name, value in bindings(statements):
        value = unparen(value)
        if value[0] == 'index' and unparen(value[1]) == ('name', 'bit32') and string_value(value[2]) == b'bxor':
            aliases.add(name)
    return aliases


def calls_to(value, names):
    for node in nodes(value):
        if node[0] == 'call':
            callee = unparen(node[1])
            if callee[0] == 'name' and callee[1] in names:
                return True
    return False


def has_node(value, kind):
    return any(node[0] == kind for node in nodes(value))


def contains_str(value, substring):
    wanted = substring.encode() if isinstance(substring, str) else substring
    return any(node[0] == 'str' and wanted in decode(node[1]) for node in nodes(value))


def function_bindings(statements, arity):
    for _, name, expression in bindings(statements):
        expression = unparen(expression)
        if expression[0] == 'function' and len(expression[1]) == arity and not expression[2]:
            yield name, expression


def unique(candidates):
    candidates = list(dict.fromkeys(candidates))
    return candidates[0] if len(candidates) == 1 else None


def find_strdec(statements, xors):
    candidates = []
    for name, function in function_bindings(statements, 2):
        body = list(nodes(function[3]))
        kinds = {node[0] for node in body}
        empty = any(node[0] == 'str' and string_value(node) == b'' for node in body)
        if empty and 'return' in kinds and kinds.intersection({'while', 'repeat', 'fornum', 'forin'}) and calls_to(function[3], xors):
            candidates.append((len(body), name))
    if not candidates:
        return None
    size = min(size for size, _ in candidates)
    return unique(name for count, name in candidates if count == size)


def find_b64(statements):
    alphabet = b'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
    return unique(name for _, name, value in bindings(statements) if contains_str(value, alphabet))


def find_deserializer(statements):
    candidates = []
    for name, function in function_bindings(statements, 1):
        parameter = ('name', function[1][0])
        body = function[3]
        if not body or body[0][0] != 'local':
            continue
        initial = body[0][2]
        if len(initial) != 1:
            continue
        access = unparen(initial[0])
        if access[0] != 'index' or unparen(access[2]) != parameter:
            continue
        registry = unparen(access[1])
        if registry[0] == 'index' and unparen(registry[2])[0] == 'num':
            candidates.append(name)
    return unique(candidates)


def find_interpreter_alias(statements):
    candidates = []
    for statement in statements:
        if statement[0] != 'assign' or len(statement[1]) != 1 or len(statement[2]) != 1:
            continue
        target, value = statement[1][0], unparen(statement[2][0])
        if target[0] == value[0] == 'name':
            candidates.append(target[1])
    return candidates[-1] if candidates else None
