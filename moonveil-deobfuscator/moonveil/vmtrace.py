from builtins import ValueError as valueerror
from dataclasses import dataclass
from pathlib import Path as path_value
from .luafront import unparen
from .luaopt import tonum
from .luaemit import b_fn, e_fn
from .vmconstraints import collect, ycond
from .vmrecognize import nodes
from .luaruntime import make_interp, scope_type, truthy


@dataclass(frozen=True)
class branch:
    arms: tuple


@dataclass(frozen=True)
class terminal:
    kind: str
    target: object = None


def compare(operation, left, right):
    if operation == '==':
        return left == right
    if operation == '~=':
        return left != right
    if operation == '<':
        return left < right
    if operation == '<=':
        return left <= right
    if operation == '>':
        return left > right
    if operation == '>=':
        return left >= right
    raise valueerror('unsupported dispatcher comparison')


def dispatch_leaf(body, variable, state):
    for _ in range(10000):
        if len(body) != 1 or body[0][0] != 'if':
            return body
        statement = body[0]
        tests = [ycond(condition, variable) for condition, _ in statement[1]]
        if not tests or any(test is None for test in tests):
            return body
        chosen = statement[2] or []
        for (_, arm), (operation, constant) in zip(statement[1], tests):
            if compare(operation, state, constant):
                chosen = arm
                break
        body = chosen
    raise valueerror('dispatcher tree depth budget')


class machine_type:
    def __init__(self, tree):
        candidates = []
        for node in nodes(tree):
            if node[0] not in ('while', 'repeat'):
                continue
            condition = unparen(node[1] if node[0] == 'while' else node[2])
            if condition[0] != 'bin':
                continue
            body = node[2] if node[0] == 'while' else node[1]
            for variable in {child[1] for child in nodes(condition) if child[0] == 'name'}:
                test = ycond(condition, variable)
                expected = ('~=',) if node[0] == 'while' else ('==',)
                if test is not None and test[0] in expected:
                    candidates.append((sum(1 for _ in nodes(node)), variable, test[1], body))
        candidates.sort(key=lambda candidate: candidate[0], reverse=True)
        if not candidates or len(candidates) > 1 and candidates[0][0] == candidates[1][0]:
            raise valueerror('dispatcher loop missing or ambiguous')
        _, self.var, self.end, self.body = candidates[0]
        leaves, warnings = {}, []
        collect(self.body, self.var, [], leaves, warnings)
        possible = list(leaves.values()) + [warning[3] for warning in warnings if warning[0] == 'range']
        fetches = []
        for body in possible:
            body = [statement for statement in body if statement[0] != 'nop']
            if len(body) != 2 or any(statement[0] != 'assign' for statement in body):
                continue
            load, advance = body
            if len(load[1]) != 1 or len(load[2]) != 1 or load[1][0][0] != 'name':
                continue
            access = unparen(load[2][0])
            if access[0] != 'index' or any(unparen(part)[0] != 'name' for part in access[1:]):
                continue
            instruction = load[1][0][1]
            pairs = dict((target[1], value) for target, value in zip(advance[1], advance[2]) if target[0] == 'name')
            if len(pairs) != 2 or self.var not in pairs:
                continue
            start = tonum(unparen(pairs[self.var]))
            others = [(name, unparen(value)) for name, value in pairs.items() if name != self.var]
            if start is None or len(others) != 1:
                continue
            opcode, read = others[0]
            if read[0] == 'index' and unparen(read[1]) == ('name', instruction):
                fetches.append((start, opcode, instruction, load, advance))
        if len(fetches) != 1:
            raise valueerror('instruction fetch missing or ambiguous')
        self.start, self.ovar, self.qvar, load, advance = fetches[0]
        self.fetch = (load, advance)

    def leaf(self, state):
        return dispatch_leaf(self.body, self.var, state)


def predicate(expression, variable, opcode, runtime=None, scope=None):
    allowed = {'name', 'num', 'true', 'false', 'nil', 'paren', 'bin', 'un'}
    for node in nodes(expression):
        if node[0] not in allowed or node[0] == 'name' and node[1] != variable:
            return None
    runtime = runtime or make_interp()
    scope = scope or scope_type()
    scope.v[variable] = opcode
    return truthy(runtime.ev(expression, scope))


def trace(machine, opcode, max_steps=40000, max_transitions=100):
    budget = [max_steps]
    predicates = {}
    cache = {}
    runtime, scope = make_interp(), scope_type()
    def execute(statements, following, visited, transitions):
        key = (tuple(id(statement) for statement in statements), following, visited, transitions)
        if key not in cache:
            cache[key] = execute_body(statements, following, visited, transitions)
        return cache[key]
    def execute_body(statements, following, visited, transitions):
        output = []
        position = 0
        while position < len(statements):
            budget[0] -= 1
            if budget[0] < 0:
                raise valueerror('handler trace budget')
            statement = statements[position]
            position += 1
            kind = statement[0]
            if kind == 'continue':
                break
            if kind == 'if':
                rest = list(statements[position:])
                undecided = []
                fallback = statement[2] or []
                for condition, body in statement[1]:
                    identity = id(condition)
                    if identity not in predicates:
                        predicates[identity] = predicate(condition, machine.ovar, opcode, runtime, scope)
                    known = predicates[identity]
                    if known is False:
                        continue
                    if known is True:
                        fallback = body
                        break
                    undecided.append((condition, body))
                if not undecided:
                    statements = list(fallback) + rest
                    position = 0
                    continue
                arms = [(condition, tuple(execute(list(body) + rest, following, visited, transitions))) for condition, body in undecided]
                arms.append((None, tuple(execute(list(fallback) + rest, following, visited, transitions))))
                if all(arm[1] == arms[0][1] for arm in arms):
                    output.extend(arms[0][1])
                else:
                    output.append(branch(tuple(arms)))
                return output
            if kind == 'assign':
                kept_targets, kept_values = [], []
                touches_fetch = False
                for target, value in zip(statement[1], statement[2]):
                    if target == ('name', machine.var):
                        following = tonum(unparen(value))
                        if following is None:
                            raise valueerror('dynamic dispatcher transition')
                    else:
                        kept_targets.append(target)
                        kept_values.append(value)
                        touches_fetch |= target in (('name', machine.ovar), ('name', machine.qvar))
                if touches_fetch:
                    if any(target not in (('name', machine.ovar), ('name', machine.qvar)) for target in kept_targets):
                        raise valueerror('fetch assignment has external effects')
                elif kept_targets:
                    output.append(('assign', kept_targets, kept_values))
            elif kind != 'nop':
                output.append(statement)
        if following is None:
            output.append(terminal('stop'))
        elif following == machine.start:
            output.append(terminal('next'))
        elif following == machine.end:
            output.append(terminal('exit'))
        elif following in visited or transitions >= max_transitions:
            output.append(terminal('goto state', following))
        else:
            output.extend(execute(machine.leaf(following), None, visited | {following}, transitions + 1))
        return output
    return execute(machine.leaf(machine.start), None, frozenset({machine.start}), 0)


def render(sequence, indent=0, cache=None):
    cache = {} if cache is None else cache
    key = (id(sequence), indent)
    if key in cache:
        return cache[key]
    result = render_body(sequence, indent, cache)
    cache[key] = result
    return result


def render_body(sequence, indent, cache):
    lines = []
    pad = '  ' * indent
    for item in sequence:
        if isinstance(item, terminal):
            lines.append(pad + item.kind + ('' if item.target is None else ' ' + str(item.target)))
        elif isinstance(item, branch):
            texts = [render(body, indent, cache) for _, body in item.arms]
            if len(set(texts)) == 1:
                lines.append(texts[0])
                continue
            for index, (condition, body) in enumerate(item.arms):
                header = 'else' if condition is None else ('if ' if index == 0 else 'elseif ') + e_fn(condition) + ' then'
                lines.append(pad + header)
                lines.append(render(body, indent + 1, cache))
            lines.append(pad + 'end')
        else:
            lines.append(b_fn([item], indent).rstrip('\n'))
    return '\n'.join(line for line in lines if line)


def dump_all(tree, path):
    machine = machine_type(tree)
    groups = {}
    for opcode in range(256):
        text = render(trace(machine, opcode))
        groups.setdefault(text, []).append(opcode)
    lines = ['state variable: ' + machine.var, 'opcode variable: ' + machine.ovar, 'instruction variable: ' + machine.qvar, 'dispatch start: ' + str(machine.start), '']
    for text, opcodes in groups.items():
        lines.extend(['=== opcodes ' + ','.join(map(str, opcodes)), text, ''])
    path_value(path).write_text('\n'.join(lines), encoding='latin-1')
    return len(groups)
