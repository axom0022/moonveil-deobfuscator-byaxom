from builtins import Exception as exception
from dataclasses import dataclass
from .luaruntime import luafunction, luatable, truthy, make_interp


class refused(exception):
    pass


@dataclass(frozen=True)
class marker:
    kind: str


def range_unpack(it, fn, limit=16000):
    if not isinstance(fn, luafunction) or fn.va or len(fn.ps) != 3:
        return False
    if len(fn.body) > 12:
        return False
    original = it
    it = make_interp()
    trusted = it.g_value
    it.g_value = original.g_value
    names = ('call', 'index', 'setindex', 'binop', 'ev', 'stat', 'getvar', 'setvar')
    saved = {name: getattr(it, name) for name in names}
    inputtable = luatable()
    start, end, nextindex, head, tail = [marker(name) for name in ('start', 'end', 'next', 'head', 'tail')]
    pure = set()
    libraries = {b'bit32': {b'band', b'bor', b'bxor', b'bnot', b'lshift', b'rshift', b'arshift', b'lrotate', b'rrotate', b'extract', b'replace', b'btest'}, b'math': {b'floor', b'ceil', b'abs', b'fmod', b'min', b'max'}}
    for name, keys in libraries.items():
        library = it.g_value.get(name)
        standard = trusted.get(name)
        if type(library) is luatable and type(standard) is luatable:
            for key in keys:
                value, expected = library.get(key), standard.get(key)
                if callable(value) and (value is expected or (getattr(value, '__code__', None) is not None and getattr(value, '__code__', None) is getattr(expected, '__code__', None) and (not value.__closure__ or (getattr(value, '_moonveil_scalar_pure', False) and getattr(expected, '_moonveil_scalar_pure', False))))):
                    pure.add(id(value))
    conditions = set()
    def scan(node):
        if isinstance(node, tuple) and node:
            if node[0] in ('if', 'ifexp'):
                conditions.update(id(c) for c, _ in node[1])
            elif node[0] == 'while':
                conditions.add(id(node[1]))
            elif node[0] == 'repeat':
                conditions.add(id(node[2]))
        if isinstance(node, (list, tuple)):
            for child in node:
                scan(child)
    scan(fn.body)
    forbidden = set()
    scope = fn.sc
    while scope is not None:
        forbidden.add(id(scope))
        scope = scope.p
    def execute(empty):
        owned = set()
        budget = [limit]
        active = set()
        def tick():
            budget[0] -= 1
            if budget[0] < 0:
                raise refused('helper proof budget')
        def call(value, args):
            tick()
            if value is fn and active:
                if args != [inputtable, nextindex, end] or empty:
                    raise refused('noncanonical recursive range')
                return [tail]
            if isinstance(value, luafunction):
                scan(value.body)
                if id(value) in active:
                    raise refused('secondary recursion')
                active.add(id(value))
                try:
                    return saved['call'](value, args)
                finally:
                    active.remove(id(value))
            if id(value) in pure and all(type(v) in (int, float) for v in args):
                return saved['call'](value, args)
            raise refused('untrusted helper call')
        def index(obj, key):
            tick()
            if obj is inputtable:
                if key != start or empty:
                    raise refused('unexpected range read')
                return head
            if type(obj) is not luatable or obj is it.g_value or obj.mt is not None or isinstance(key, marker):
                raise refused('nonconstant helper indexing')
            return obj.get(key)
        def setindex(obj, key, value):
            tick()
            if id(obj) not in owned or isinstance(key, marker):
                raise refused('observable helper write')
            return saved['setindex'](obj, key, value)
        def binop(expr, sc):
            tick()
            op = expr[1]
            left = it.ev(expr[2], sc)
            if op in ('and', 'or'):
                if isinstance(left, marker):
                    raise refused('symbolic helper truthiness')
                return it.ev(expr[3], sc) if truthy(left) == (op == 'and') else left
            right = it.ev(expr[3], sc)
            if left is inputtable or right is inputtable:
                raise refused('unsupported helper array operation')
            if isinstance(left, marker) or isinstance(right, marker):
                if op == '>' and left == start and right == end:
                    return empty
                if op == '<' and left == end and right == start:
                    return empty
                if op == '<=' and left == start and right == end:
                    return not empty
                if op == '>=' and left == end and right == start:
                    return not empty
                if op == '+' and left == start and right == 1:
                    return nextindex
                raise refused('unsupported helper symbolic arithmetic')
            local = type(sc)()
            local.v.update(left=left, right=right)
            return saved['binop'](('bin', op, ('name', 'left'), ('name', 'right')), local)
        def ev(expr, sc):
            tick()
            if expr[0] == 'un':
                operand = it.ev(expr[2], sc)
                if isinstance(operand, marker) or operand is inputtable:
                    raise refused('symbolic helper unary operation')
            value = saved['ev'](expr, sc)
            if value is tail:
                raise refused('recursive expansion used as scalar')
            if id(expr) in conditions and isinstance(value, marker):
                raise refused('symbolic helper condition')
            if expr[0] == 'table' and type(value) is luatable:
                owned.add(id(value))
            return value
        def stat(statement, sc):
            tick()
            if statement[0] in ('forin', 'fornum'):
                raise refused('unmodeled helper iteration')
            value = saved['stat'](statement, sc)
            if statement[0] == 'local' and any(sc.v.get(name) is tail for name in statement[1]):
                raise refused('recursive expansion stored as scalar')
            return value
        def getvar(sc, name):
            tick()
            owner = it.lookup(sc, name)
            if owner is None:
                raise refused('helper global lookup')
            return owner[name]
        def setvar(sc, name, value):
            tick()
            owner = sc
            while owner is not None and name not in owner.v:
                owner = owner.p
            if value is tail or owner is None or id(owner) in forbidden:
                raise refused('helper capture assignment')
            return saved['setvar'](sc, name, value)
        hooks = dict(call=call, index=index, setindex=setindex, binop=binop, ev=ev, stat=stat, getvar=getvar, setvar=setvar)
        try:
            for name, value in hooks.items():
                setattr(it, name, value)
            result = it.call(fn, [inputtable, start, end])
            return result == ([] if empty else [head, tail])
        finally:
            for name, value in saved.items():
                setattr(it, name, value)
    try:
        return execute(True) and execute(False)
    except exception:
        return False
