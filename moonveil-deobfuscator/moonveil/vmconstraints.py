from builtins import ValueError as valueerror
from dataclasses import dataclass, replace
import math
from .luafront import unparen
from .luaopt import tonum


negations = {'==': '~=', '~=': '==', '<': '>=', '>=': '<', '>': '<=', '<=': '>'}
reversals = {'==': '==', '~=': '~=', '<': '>', '>': '<', '<=': '>=', '>=': '<='}


def ycond(expression, variable):
    inverted = False
    expression = unparen(expression)
    while expression[0] == 'un' and expression[1] == 'not':
        inverted = not inverted
        expression = unparen(expression[2])
    if expression[0] != 'bin' or expression[1] not in negations:
        return None
    operation = expression[1]
    left, right = unparen(expression[2]), unparen(expression[3])
    if right == ('name', variable):
        left, right = right, left
        operation = reversals[operation]
    constant = tonum(right)
    if left != ('name', variable) or constant is None:
        return None
    return (negations[operation] if inverted else operation), constant


@dataclass(frozen=True)
class integer_domain:
    lower: object = None
    upper: object = None
    excluded: frozenset = frozenset()
    impossible: bool = False

    def constrain(self, operation, constant):
        if self.impossible:
            return self
        low, high, excluded = self.lower, self.upper, self.excluded
        if operation in ('==', '~='):
            if constant != math.floor(constant):
                return replace(self, impossible=True) if operation == '==' else self
            constant = int(constant)
            if operation == '~=':
                excluded = excluded | {constant}
            else:
                low = constant if low is None else max(low, constant)
                high = constant if high is None else min(high, constant)
        elif operation in ('>', '>='):
            bound = math.floor(constant) + 1 if operation == '>' else math.ceil(constant)
            low = bound if low is None else max(low, bound)
        elif operation in ('<', '<='):
            bound = math.ceil(constant) - 1 if operation == '<' else math.floor(constant)
            high = bound if high is None else min(high, bound)
        else:
            raise valueerror('unsupported integer constraint')
        while low is not None and low in excluded:
            low += 1
        while high is not None and high in excluded:
            high -= 1
        impossible = low is not None and high is not None and low > high
        return integer_domain(low, high, excluded, impossible)

    def singleton(self):
        if not self.impossible and self.lower is not None and self.lower == self.upper:
            return self.lower
        return None


def collect(statements, variable, constraints, output, warnings, max_states=100000):
    domain = integer_domain()
    for operation, constant in constraints:
        domain = domain.constrain(operation, constant)
    pending = [(statements, domain)]
    visits = 0
    while pending:
        block, active = pending.pop()
        visits += 1
        if visits > max_states:
            raise valueerror('dispatcher constraint budget exceeded')
        if active.impossible:
            continue
        branch = block[0] if len(block) == 1 and block[0][0] == 'if' else None
        conditions = [ycond(condition, variable) for condition, _ in branch[1]] if branch else []
        if conditions and all(condition is not None for condition in conditions):
            alternatives = []
            remaining = active
            for (_, body), (operation, constant) in zip(branch[1], conditions):
                alternatives.append((body, remaining.constrain(operation, constant)))
                remaining = remaining.constrain(negations[operation], constant)
            if branch[2] is not None:
                alternatives.append((branch[2], remaining))
            pending.extend(reversed(alternatives))
            continue
        state = active.singleton()
        if state is not None and state not in output:
            output[state] = block
        else:
            if state is not None:
                warnings.append(('dup', state))
            warnings.append(('range', active.lower if active.lower is not None else -math.inf, active.upper if active.upper is not None else math.inf, block))
