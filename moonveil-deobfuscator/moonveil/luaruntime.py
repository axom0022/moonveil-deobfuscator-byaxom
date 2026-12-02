from builtins import Exception as exception, ValueError as valueerror, OverflowError as overflowerror, UnicodeError as unicodeerror
from functools import reduce
import math, operator
from .luanumber import pyval
from .luatext import decode


class luaerror(exception):

    def __init__(self, value):
        super().__init__(value)
        self.v = value


class returnex(exception):

    def __init__(self, values):
        self.v = values


class breakex(exception):
    pass


class continueex(exception):
    pass


def truthy(value):
    return value is not False and value is not None


def normal(value):
    if type(value) is float and value.is_integer() and abs(value) < 9007199254740992 and not (value == 0 and math.copysign(1, value) < 0):
        return int(value)
    return value


def numeric(value):
    if type(value) in (int, float):
        return value
    if isinstance(value, bytes):
        try:
            return pyval(value.decode('ascii').strip())
        except (valueerror, unicodeerror):
            pass
    raise luaerror(b'number expected')


def integer(value):
    value = numeric(value)
    if not math.isfinite(value) or value != int(value):
        raise luaerror(b'integer expected')
    return int(value)


def key_value(key):
    if key is None or (type(key) is float and math.isnan(key)):
        raise luaerror(b'invalid table key')
    return ('b', int(key)) if type(key) is bool else key


class luatable:

    def __init__(self):
        self.h = {}
        self.mt = None
        self.n = 0

    def get(self, key):
        if key is None:
            return None
        return self.h.get(key_value(key))

    def set(self, key, value):
        key = key_value(key)
        if value is None:
            self.h.pop(key, None)
        else:
            self.h[key] = value

    def length(self):
        length = 0
        while length + 1 in self.h:
            length += 1
        return length


class scope_type:

    def __init__(self, parent=None):
        self.p = parent
        self.v = {}


class luafunction:

    def __init__(self, parameters, variadic, body, scope, interpreter):
        self.ps = parameters
        self.va = variadic
        self.body = body
        self.sc = scope
        self.interp = interpreter


def bytes_value(value):
    if isinstance(value, bytes):
        return value
    if type(value) in (int, float):
        if type(value) is float and math.isfinite(value) and value.is_integer():
            value = int(value)
        return str(value).encode('ascii')
    raise luaerror(b'string expected')


def s_char(*values):
    values = [integer(value) for value in values]
    if any(value < 0 or value > 255 for value in values):
        raise luaerror(b'byte outside range')
    return [bytes(values)]


def relative(index, size):
    index = integer(index)
    return index if index >= 0 else size + index + 1


def s_byte(value, first=1, last=None):
    value = bytes_value(value)
    first = relative(first, len(value))
    last = first if last is None else relative(last, len(value))
    return list(value[max(1, first) - 1:max(0, min(last, len(value)))])


def typename(value):
    if value is None:
        return b'nil'
    if type(value) is bool:
        return b'boolean'
    if type(value) in (int, float):
        return b'number'
    if isinstance(value, bytes):
        return b'string'
    if isinstance(value, luatable):
        return b'table'
    if isinstance(value, luafunction) or callable(value):
        return b'function'
    return b'userdata'


class interpreter:

    def __init__(self):
        self.g_value = luatable()
        self.glob = self.g_value
        self.strlib = luatable()
        self.index_depth = 0

    def lookup(self, scope, name):
        while scope is not None:
            if name in scope.v:
                return scope.v
            scope = scope.p
        return None

    def getvar(self, scope, name):
        owner = self.lookup(scope, name)
        return owner[name] if owner is not None else self.g_value.get(name.encode())

    def setvar(self, scope, name, value):
        owner = self.lookup(scope, name)
        if owner is None:
            self.setindex(self.g_value, name.encode(), value)
        else:
            owner[name] = value

    def index(self, value, key):
        if isinstance(value, bytes):
            return self.strlib.get(key)
        if not isinstance(value, luatable):
            raise luaerror(b'attempt to index a non-table value')
        present = value.get(key)
        if present is not None or value.mt is None:
            return present
        handler = value.mt.get(b'__index')
        if handler is None:
            return None
        self.index_depth += 1
        try:
            if self.index_depth > 64:
                raise luaerror(b'metatable indexing depth exceeded')
            if isinstance(handler, luatable):
                return self.index(handler, key)
            values = self.call(handler, [value, key])
            return values[0] if values else None
        finally:
            self.index_depth -= 1

    def setindex(self, value, key, content):
        if not isinstance(value, luatable):
            raise luaerror(b'attempt to index a non-table value')
        if value.get(key) is None and value.mt is not None:
            handler = value.mt.get(b'__newindex')
            if handler is not None:
                if isinstance(handler, luatable):
                    return self.setindex(handler, key, content)
                self.call(handler, [value, key, content])
                return
        value.set(key, content)

    def call(self, function, arguments):
        if isinstance(function, luafunction):
            scope = scope_type(function.sc)
            scope.v.update({name: arguments[index] if index < len(arguments) else None for index, name in enumerate(function.ps)})
            if function.va:
                scope.v['...'] = list(arguments[len(function.ps):])
            try:
                self.block(function.body, scope)
            except returnex as result:
                return result.v
            return []
        if isinstance(function, luatable) and function.mt is not None:
            handler = function.mt.get(b'__call')
            if handler is not None:
                return self.call(handler, [function] + arguments)
        if callable(function):
            result = function(*arguments)
            return result if isinstance(result, list) else [] if result is None else [result]
        raise luaerror(b'attempt to call a non-function value')

    def evm(self, expression, scope):
        kind = expression[0]
        if kind == 'vararg':
            return self.getvar(scope, '...') or []
        if kind == 'call':
            function = self.ev(expression[1], scope)
            return self.call(function, self.args(expression[2], scope))
        if kind == 'mcall':
            receiver = self.ev(expression[1], scope)
            function = self.index(receiver, expression[2].encode())
            return self.call(function, [receiver] + self.args(expression[3], scope))
        return [self.ev(expression, scope)]

    def args(self, expressions, scope):
        if not expressions:
            return []
        result = [self.ev(expression, scope) for expression in expressions[:-1]]
        result.extend(self.evm(expressions[-1], scope))
        return result

    def ev(self, expression, scope):
        kind = expression[0]
        if kind == 'name':
            return self.getvar(scope, expression[1])
        if kind == 'num':
            return pyval(expression[1])
        if kind == 'str':
            return decode(expression[1])
        if kind in ('nil', 'true', 'false'):
            return {'nil': None, 'true': True, 'false': False}[kind]
        if kind == 'paren':
            return self.ev(expression[1], scope)
        if kind == 'index':
            return self.index(self.ev(expression[1], scope), self.ev(expression[2], scope))
        if kind in ('call', 'mcall', 'vararg'):
            values = self.evm(expression, scope)
            return values[0] if values else None
        if kind == 'bin':
            return self.binop(expression, scope)
        if kind == 'un':
            value = self.ev(expression[2], scope)
            if expression[1] == 'not':
                return not truthy(value)
            if expression[1] == '-':
                return -numeric(value)
            if expression[1] == '~':
                return ~integer(value)
            if expression[1] == '#':
                if isinstance(value, bytes):
                    return len(value)
                if isinstance(value, luatable):
                    return value.length()
            raise luaerror(b'unsupported unary operation')
        if kind == 'table':
            result, position = luatable(), 1
            for offset, field in enumerate(expression[1]):
                if field[0] == 'kv':
                    key = self.ev(field[1], scope)
                    value = self.ev(field[2], scope)
                    result.set(key, value)
                else:
                    values = self.evm(field[1], scope) if offset == len(expression[1]) - 1 else [self.ev(field[1], scope)]
                    for value in values:
                        result.set(position, value)
                        position += 1
            return result
        if kind == 'function':
            return luafunction(expression[1], expression[2], expression[3], scope, self)
        if kind == 'ifexp':
            for condition, value in expression[1]:
                if truthy(self.ev(condition, scope)):
                    return self.ev(value, scope)
            return self.ev(expression[2], scope)
        raise luaerror(('unimplemented expression ' + kind).encode())

    def binop(self, expression, scope):
        operation = expression[1]
        left = self.ev(expression[2], scope)
        if operation in ('and', 'or'):
            evaluate_right = truthy(left) if operation == 'and' else not truthy(left)
            return self.ev(expression[3], scope) if evaluate_right else left
        right = self.ev(expression[3], scope)
        if operation in ('==', '~='):
            equal = left == right if (type(left) is type(right) or (type(left) in (int, float) and type(right) in (int, float))) else False
            return equal if operation == '==' else not equal
        if operation in ('<', '>', '<=', '>='):
            if not ((type(left) in (int, float) and type(right) in (int, float)) or (isinstance(left, bytes) and isinstance(right, bytes))):
                raise luaerror(b'attempt to compare incompatible values')
            return {'<': operator.lt, '>': operator.gt, '<=': operator.le, '>=': operator.ge}[operation](left, right)
        if operation == '..':
            return bytes_value(left) + bytes_value(right)
        left, right = numeric(left), numeric(right)
        if operation == '+':
            return normal(left + right)
        if operation == '-':
            return normal(left - right)
        if operation == '*':
            return normal(left * right)
        if operation in ('/', '//', '%') and right == 0:
            if operation == '%':
                return float('nan')
            result = float('nan') if left == 0 else math.copysign(float('inf'), math.copysign(1, left) * math.copysign(1, right))
            return result
        if operation == '/':
            return normal(left / right)
        if operation == '//':
            return math.floor(left / right)
        if operation == '%':
            return normal(left % right)
        if operation == '^':
            try:
                return normal(math.pow(left, right))
            except (valueerror, overflowerror):
                return float('nan')
        if operation in ('&', '|', '~', '<<', '>>'):
            return {'&': operator.and_, '|': operator.or_, '~': operator.xor, '<<': operator.lshift, '>>': operator.rshift}[operation](integer(left), integer(right))
        raise luaerror(b'unsupported binary operation')

    def address(self, target, scope):
        if target[0] == 'name':
            return ('name', scope, target[1])
        if target[0] == 'index':
            return ('index', self.ev(target[1], scope), self.ev(target[2], scope))
        raise luaerror(b'invalid assignment location')

    def store(self, address, value):
        if address[0] == 'name':
            self.setvar(address[1], address[2], value)
        else:
            self.setindex(address[1], address[2], value)

    def block(self, statements, scope):
        for statement in statements:
            self.stat(statement, scope)

    def stat(self, statement, scope):
        kind = statement[0]
        if kind == 'local':
            values = self.args(statement[2], scope)
            for position, name in enumerate(statement[1]):
                scope.v[name] = values[position] if position < len(values) else None
        elif kind == 'assign':
            locations = [self.address(target, scope) for target in statement[1]]
            values = self.args(statement[2], scope)
            for position, location in enumerate(locations):
                self.store(location, values[position] if position < len(values) else None)
        elif kind == 'update':
            location = self.address(statement[1], scope)
            old = self.getvar(location[1], location[2]) if location[0] == 'name' else self.index(location[1], location[2])
            temporary = scope_type(scope)
            temporary.v['left'], temporary.v['right'] = old, self.ev(statement[3], scope)
            value = self.binop(('bin', statement[2], ('name', 'left'), ('name', 'right')), temporary)
            self.store(location, value)
        elif kind == 'localfunc':
            scope.v[statement[1]] = None
            scope.v[statement[1]] = self.ev(statement[2], scope)
        elif kind == 'return':
            raise returnex(self.args(statement[1], scope))
        elif kind == 'callstat':
            self.evm(statement[1], scope)
        elif kind == 'do':
            self.block(statement[1], scope_type(scope))
        elif kind == 'if':
            for condition, body in statement[1]:
                if truthy(self.ev(condition, scope)):
                    self.block(body, scope_type(scope))
                    return
            if statement[2] is not None:
                self.block(statement[2], scope_type(scope))
        elif kind in ('while', 'repeat'):
            while kind == 'repeat' or truthy(self.ev(statement[1], scope)):
                iteration = scope_type(scope)
                try:
                    self.block(statement[1] if kind == 'repeat' else statement[2], iteration)
                except continueex:
                    pass
                except breakex:
                    break
                if kind == 'repeat' and truthy(self.ev(statement[2], iteration)):
                    break
        elif kind == 'fornum':
            first, last = numeric(self.ev(statement[2], scope)), numeric(self.ev(statement[3], scope))
            step = numeric(self.ev(statement[4], scope)) if statement[4] is not None else 1
            if step == 0:
                raise luaerror(b'zero numeric loop step')
            value = first
            while value <= last if step > 0 else value >= last:
                iteration = scope_type(scope)
                iteration.v[statement[1]] = value
                try:
                    self.block(statement[5], iteration)
                except continueex:
                    pass
                except breakex:
                    break
                value += step
        elif kind == 'forin':
            values = self.args(statement[2], scope)
            function, state, control = (values + [None, None, None])[:3]
            if isinstance(function, luatable):
                iterable = function
                iterator = iterable.mt.get(b'__iter') if iterable.mt is not None else None
                if iterator is not None:
                    function, state, control = (self.call(iterator, [iterable]) + [None, None, None])[:3]
                else:
                    state, control = iterable, None
                    def table_next(table, previous):
                        keys = list(table.h)
                        normalized = key_value(previous) if previous is not None else None
                        if normalized is not None and normalized not in table.h:
                            raise luaerror(b'invalid iterator key')
                        position = 0 if previous is None else keys.index(normalized) + 1
                        if position == len(keys):
                            return [None]
                        key = keys[position]
                        public = bool(key[1]) if isinstance(key, tuple) and len(key) == 2 and key[0] == 'b' else key
                        return [public, table.h[key]]
                    function = table_next
            while True:
                results = self.call(function, [state, control])
                if not results or results[0] is None:
                    break
                control = results[0]
                iteration = scope_type(scope)
                iteration.v.update({name: results[index] if index < len(results) else None for index, name in enumerate(statement[1])})
                try:
                    self.block(statement[3], iteration)
                except continueex:
                    pass
                except breakex:
                    break
        elif kind == 'break':
            raise breakex()
        elif kind == 'continue':
            raise continueex()
        elif kind != 'nop':
            raise luaerror(('unimplemented statement ' + kind).encode())


def pack_values(*values):
    result = luatable()
    for position, value in enumerate(values, 1):
        result.set(position, value)
    result.set(b'n', len(values))
    return [result]


def unpack_values(table, start=1, stop=None):
    start = integer(start)
    stop = table.length() if stop is None else integer(stop)
    if stop - start > 200000:
        raise luaerror(b'unpack result limit')
    return [table.get(index) for index in range(start, stop + 1)]


def make_interp():
    runtime = interpreter()
    def library(entries):
        table = luatable()
        for key, value in entries.items():
            table.set(key.encode(), value)
        return table
    def sub(value, first, last=-1):
        value = bytes_value(value)
        return [value[max(1, relative(first, len(value))) - 1:max(0, relative(last, len(value)))]]
    def select(index, *values):
        if index == b'#':
            return [len(values)]
        position = integer(index)
        if position == 0 or position < -len(values):
            raise luaerror(b'select index outside range')
        return list(values[position - 1 if position > 0 else len(values) + position:])
    def tonumber(value, base=None):
        try:
            return [numeric(value) if base is None else int(bytes_value(value).strip(), integer(base))]
        except (luaerror, valueerror):
            return [None]
    def tostring(value):
        if value is None:
            return [b'nil']
        if type(value) is bool:
            return [b'true' if value else b'false']
        if type(value) in (int, float) or isinstance(value, bytes):
            return [bytes_value(value)]
        raise luaerror(b'object address reflection is not modeled')
    def setmetatable(value, metatable):
        if not isinstance(value, luatable) or (metatable is not None and not isinstance(metatable, luatable)):
            raise luaerror(b'invalid metatable arguments')
        value.mt = metatable
        return [value]
    def next_value(value, key=None):
        keys = list(value.h)
        if key is None:
            position = 0
        else:
            normalized = key_value(key)
            if normalized not in value.h:
                raise luaerror(b'invalid iterator key')
            position = keys.index(normalized) + 1
        if position >= len(keys):
            return [None]
        key = keys[position]
        public_key = bool(key[1]) if isinstance(key, tuple) and len(key) == 2 and key[0] == 'b' else key
        return [public_key, value.h[key]]
    def ipairs_next(value, key):
        key = integer(key) + 1
        content = value.get(key)
        return [None] if content is None else [key, content]
    def error(value=None, level=None):
        raise luaerror(value)
    def assertion(value, *messages):
        if not truthy(value):
            raise luaerror(messages[0] if messages else b'assertion failed!')
        return [value] + list(messages)
    def pcall(function, *values):
        try:
            return [True] + runtime.call(function, list(values))
        except luaerror as failure:
            return [False, failure.v]
    def insert(table, *values):
        if len(values) == 1:
            position, value = table.length() + 1, values[0]
        elif len(values) == 2:
            position, value = integer(values[0]), values[1]
            if not 1 <= position <= table.length() + 1:
                raise luaerror(b'insert position outside range')
        else:
            raise luaerror(b'insert arity')
        for index in range(table.length(), position - 1, -1):
            table.set(index + 1, table.get(index))
        table.set(position, value)
        return []
    def concat(table, separator=b'', first=1, last=None):
        values = unpack_values(table, first, last)
        return [bytes_value(separator).join(bytes_value(value) for value in values)]
    def create(size, value=None):
        size = integer(size)
        if not 0 <= size <= 200000:
            raise luaerror(b'table allocation limit')
        result = luatable()
        for index in range(1, size + 1):
            result.set(index, value)
        return [result]
    def move(source, first, last, target, destination=None):
        first, last, target = integer(first), integer(last), integer(target)
        if last - first > 200000:
            raise luaerror(b'table move limit')
        destination = source if destination is None else destination
        for index, value in enumerate(unpack_values(source, first, last), target):
            destination.set(index, value)
        return [destination]
    def unpack_string(format_value, value, position=1):
        from .packing import unpack
        return unpack(format_value, value, position)
    def word(value):
        return integer(value) & 4294967295
    def bit_reduce(operation, identity, values):
        return [reduce(operation, (word(value) for value in values), identity) & 4294967295]
    def shift(value, count, direction):
        count = integer(count) * direction
        if abs(count) >= 32:
            return [0]
        return [(word(value) << count) & 4294967295 if count >= 0 else word(value) >> -count]
    def rotate(value, count):
        count = integer(count) % 32
        value = word(value)
        return [((value << count) | (value >> ((32 - count) % 32))) & 4294967295]
    def arshift(value, count):
        signed = word(value)
        if signed >= 2147483648:
            signed -= 4294967296
        count = integer(count)
        if count < 0:
            return shift(value, -count, 1)
        return [(signed >> min(count, 32)) & 4294967295]
    def extract(value, start, width=1):
        start, width = integer(start), integer(width)
        if start < 0 or width < 1 or start + width > 32:
            raise luaerror(b'bit field outside range')
        return [(word(value) >> start) & ((1 << width) - 1)]
    runtime.strlib = library({'char': s_char, 'byte': s_byte, 'sub': sub, 'len': lambda value: [len(bytes_value(value))], 'rep': lambda value, count: [bytes_value(value) * max(0, integer(count))], 'unpack': unpack_string})
    runtime.g_value.set(b'string', runtime.strlib)
    runtime.g_value.set(b'table', library({'pack': pack_values, 'unpack': unpack_values, 'insert': insert, 'concat': concat, 'create': create, 'move': move}))
    runtime.g_value.set(b'bit32', library({'band': lambda *values: bit_reduce(operator.and_, 4294967295, values), 'bor': lambda *values: bit_reduce(operator.or_, 0, values), 'bxor': lambda *values: bit_reduce(operator.xor, 0, values), 'bnot': lambda value: [(~word(value)) & 4294967295], 'btest': lambda *values: [bit_reduce(operator.and_, 4294967295, values)[0] != 0], 'lshift': lambda value, count: shift(value, count, 1), 'rshift': lambda value, count: shift(value, count, -1), 'arshift': arshift, 'lrotate': rotate, 'rrotate': lambda value, count: rotate(value, -integer(count)), 'extract': extract}))
    for function_value in runtime.g_value.get(b'bit32').h.values():
        function_value._moonveil_scalar_pure = True
    runtime.g_value.set(b'math', library({'floor': lambda value: [math.floor(numeric(value))], 'ceil': lambda value: [math.ceil(numeric(value))], 'abs': lambda value: [abs(numeric(value))], 'huge': float('inf')}))
    runtime.g_value.set(b'coroutine', library({}))
    globals_value = {'type': lambda value=None: [typename(value)], 'select': select, 'tonumber': tonumber, 'tostring': tostring, 'getfenv': lambda *args: [runtime.g_value], 'setmetatable': setmetatable, 'getmetatable': lambda value: [value.mt if isinstance(value, luatable) else None], 'next': next_value, 'pairs': lambda value: [next_value, value, None], 'ipairs': lambda value: [ipairs_next, value, 0], 'error': error, 'assert': assertion, 'pcall': pcall, 'unpack': unpack_values}
    for name, value in globals_value.items():
        runtime.g_value.set(name.encode(), value)
    return runtime
