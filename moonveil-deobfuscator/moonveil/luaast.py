from builtins import ValueError as valueerror, UnicodeError as unicodeerror, AttributeError as attributeerror
from types import SimpleNamespace as namespace
from .luanumber import pyval, fmtnum
from .luatext import decode, escaped
from .luafront import keywords


class node:
    _schema = ()

    def __init__(self, *values, **attributes):
        if len(values) > len(type(self)._schema):
            raise valueerror('too many node fields')
        self.comments = []
        self.wrapped = False
        for key in type(self)._schema:
            setattr(self, key, None)
        for key, value in zip(type(self)._schema, values):
            setattr(self, key, value)
        for key, value in attributes.items():
            setattr(self, key, value)


indexnotation = namespace(dot='dot', square='square')
stringdelimiter = namespace(single_quote="'", double_quote='"', double_square='long')
schema = {'chunk': ('body',), 'block': ('body',), 'name': ('id',), 'number': ('n',), 'string': ('s', 'raw', 'delimiter'), 'trueexpr': (), 'falseexpr': (), 'nil': (), 'dots': (), 'varargs': (), 'index': ('value', 'idx', 'notation'), 'anonymousfunction': ('args', 'body'), 'function': ('name', 'args', 'body'), 'localfunction': ('name', 'args', 'body'), 'table': ('fields',), 'field': ('key', 'value', 'between_brackets'), 'call': ('func', 'args'), 'invoke': ('source', 'func', 'args'), 'assign': ('targets', 'values'), 'localassign': ('targets', 'values'), 'ifnode': ('test', 'body', 'orelse'), 'elseif': ('test', 'body', 'orelse'), 'whileloop': ('test', 'body'), 'repeatloop': ('body', 'test'), 'fornum': ('target', 'start', 'stop', 'step', 'body'), 'forin': ('targets', 'iter', 'body'), 'returnnode': ('values',), 'breaknode': (), 'donode': ('body',), 'semicolon': (), 'gotonode': ('name',), 'label': ('name',)}
binary = {'+': 'addop', '-': 'subop', '*': 'multop', '/': 'floatdivop', '//': 'floordivop', '%': 'modop', '^': 'expoop', '..': 'concat', 'and': 'andloop', 'or': 'orloop', '==': 'eqtoop', '~=': 'noteqtoop', '<': 'lessthanop', '<=': 'lessoreqthanop', '>': 'greaterthanop', '>=': 'greateroreqthanop', '&': 'bandop', '|': 'borop', '~': 'bxorop', '<<': 'bshiftlop', '>>': 'bshiftrop'}
unary = {'-': 'uminusop', 'not': 'ulnotop', '#': 'ulengthop', '~': 'ubnotop'}
for typename in binary.values():
    schema[typename] = ('left', 'right')
for typename in unary.values():
    schema[typename] = ('operand',)
for typename, fields in schema.items():
    base = globals()['assign'] if typename == 'localassign' else globals()['function'] if typename == 'localfunction' else node
    globals()[typename] = type(typename, (base,), {'_schema': fields, '__module__': __name__})


def identifier(data):
    try:
        text = data.decode('ascii')
    except (unicodeerror, attributeerror):
        return None
    return text if text.isidentifier() and text not in keywords else None


def make_string(spelling):
    data = decode(spelling)
    if spelling.startswith('['):
        width = spelling.index('[', 1) + 1
        raw, delimiter = spelling[width:-width], stringdelimiter.double_square
        result = string(data, raw, delimiter)
        result._spelling = spelling
        return result
    return string(data, spelling[1:-1], spelling[0])


def from_expression(expression):
    tag = expression[0]
    if tag == 'name':
        return name(expression[1])
    if tag == 'num':
        return number(pyval(expression[1]))
    if tag == 'str':
        return make_string(expression[1])
    if tag in ('nil', 'true', 'false', 'vararg'):
        return {'nil': nil, 'true': trueexpr, 'false': falseexpr, 'vararg': dots}[tag]()
    if tag == 'paren':
        result = from_expression(expression[1])
        result.wrapped = True
        return result
    if tag == 'bin':
        return globals()[binary[expression[1]]](from_expression(expression[2]), from_expression(expression[3]))
    if tag == 'un':
        return globals()[unary[expression[1]]](from_expression(expression[2]))
    if tag == 'function':
        arguments = [name(item) for item in expression[1]] + ([varargs()] if expression[2] else [])
        return anonymousfunction(arguments, from_block(expression[3]))
    if tag == 'index':
        key = from_expression(expression[2])
        word = identifier(key.s) if isinstance(key, string) else None
        return index(from_expression(expression[1]), name(word) if word else key, indexnotation.dot if word else indexnotation.square)
    if tag == 'call':
        return call(from_expression(expression[1]), [from_expression(item) for item in expression[2]])
    if tag == 'mcall':
        return invoke(from_expression(expression[1]), name(expression[2]), [from_expression(item) for item in expression[3]])
    if tag == 'table':
        fields = []
        for item in expression[1]:
            if item[0] == 'v':
                fields.append(field(None, from_expression(item[1]), False))
            else:
                key = from_expression(item[1])
                word = identifier(key.s) if isinstance(key, string) else None
                fields.append(field(name(word) if word else key, from_expression(item[2]), not bool(word)))
        return table(fields)
    if tag == 'ifexp':
        fallback = from_expression(expression[2])
        for condition, yes in reversed(expression[1]):
            fallback = call(name('_if_expression'), [from_expression(condition), from_expression(yes), fallback])
            fallback._luau_ifexpr = True
        return fallback
    raise valueerror('unsupported expression node ' + tag)


def from_statement(statement):
    tag = statement[0]
    if tag == 'local':
        return localassign([name(item) for item in statement[1]], [from_expression(item) for item in statement[2]])
    if tag == 'assign':
        return assign([from_expression(item) for item in statement[1]], [from_expression(item) for item in statement[2]])
    if tag == 'update':
        result = assign([from_expression(statement[1])], [from_expression(statement[3])])
        result._compound_op = statement[2]
        return result
    if tag == 'localfunc':
        fn = from_expression(statement[2])
        return localfunction(name(statement[1]), fn.args, fn.body)
    if tag == 'callstat':
        return from_expression(statement[1])
    if tag == 'do':
        return donode(from_block(statement[1]))
    if tag == 'while':
        return whileloop(from_expression(statement[1]), from_block(statement[2]))
    if tag == 'repeat':
        return repeatloop(from_block(statement[1]), from_expression(statement[2]))
    if tag == 'if':
        fallback = from_block(statement[2]) if statement[2] is not None else None
        for offset, (condition, body) in reversed(list(enumerate(statement[1]))):
            fallback = (ifnode if offset == 0 else elseif)(from_expression(condition), from_block(body), fallback)
        return fallback
    if tag == 'fornum':
        return fornum(name(statement[1]), from_expression(statement[2]), from_expression(statement[3]), from_expression(statement[4]) if statement[4] is not None else None, from_block(statement[5]))
    if tag == 'forin':
        return forin([name(item) for item in statement[1]], [from_expression(item) for item in statement[2]], from_block(statement[3]))
    if tag == 'return':
        return returnnode([from_expression(item) for item in statement[1]])
    if tag == 'continue':
        result = call(name('_continue_statement'), [])
        result._luau_continue = True
        return result
    if tag in ('break', 'nop'):
        return breaknode() if tag == 'break' else semicolon()
    if tag in ('goto', 'label'):
        return (gotonode if tag == 'goto' else label)(statement[1])
    raise valueerror('unsupported statement node ' + tag)


def from_block(statements):
    return block([from_statement(item) for item in statements])


def to_expression(item, *, wrapping=True):
    kind = type(item).__name__
    if getattr(item, '_luau_ifexpr', False):
        result = ('ifexp', [(to_expression(item.args[0]), to_expression(item.args[1]))], to_expression(item.args[2]))
    elif kind == 'name':
        result = ('name', item.id)
    elif kind == 'number':
        result = ('num', fmtnum(item.n))
    elif kind == 'string':
        spelling = getattr(item, '_spelling', None)
        if spelling is None:
            spelling = escaped(item.s) if item.delimiter == stringdelimiter.double_square else (item.delimiter or "'") + item.raw + (item.delimiter or "'")
        result = ('str', spelling)
    elif kind in ('nil', 'trueexpr', 'falseexpr', 'dots', 'varargs'):
        result = ({'nil': 'nil', 'trueexpr': 'true', 'falseexpr': 'false', 'dots': 'vararg', 'varargs': 'vararg'}[kind],)
    elif kind in binary.values():
        operator = next(op for op, name_value in binary.items() if name_value == kind)
        result = ('bin', operator, to_expression(item.left), to_expression(item.right))
    elif kind in unary.values():
        operator = next(op for op, name_value in unary.items() if name_value == kind)
        result = ('un', operator, to_expression(item.operand))
    elif kind in ('anonymousfunction', 'function', 'localfunction'):
        result = ('function', [arg.id for arg in item.args if isinstance(arg, name)], any(isinstance(arg, (dots, varargs)) for arg in item.args), to_block(item.body))
    elif kind == 'index':
        key = ('str', escaped(item.idx.id.encode())) if item.notation == indexnotation.dot else to_expression(item.idx)
        result = ('index', to_expression(item.value), key)
    elif kind == 'call':
        result = ('call', to_expression(item.func), [to_expression(arg) for arg in item.args])
    elif kind == 'invoke':
        result = ('mcall', to_expression(item.source), item.func.id, [to_expression(arg) for arg in item.args])
    elif kind == 'table':
        fields = []
        for entry in item.fields:
            if entry.key is None:
                fields.append(('v', to_expression(entry.value)))
            else:
                key = ('str', escaped(entry.key.id.encode())) if isinstance(entry.key, name) and not entry.between_brackets else to_expression(entry.key)
                fields.append(('kv', key, to_expression(entry.value)))
        result = ('table', fields)
    else:
        raise valueerror('unsupported object expression ' + kind)
    return ('paren', result) if wrapping and getattr(item, 'wrapped', False) else result


def to_statement(item):
    kind = type(item).__name__
    if getattr(item, '_luau_continue', False):
        return ('continue',)
    if getattr(item, '_compound_op', None):
        return ('update', to_expression(item.targets[0]), item._compound_op, to_expression(item.values[0]))
    if kind == 'localassign':
        return ('local', [target.id for target in item.targets], [to_expression(value) for value in item.values])
    if kind == 'assign':
        return ('assign', [to_expression(value) for value in item.targets], [to_expression(value) for value in item.values])
    if kind == 'localfunction':
        return ('localfunc', item.name.id, to_expression(item, wrapping=False))
    if kind == 'function':
        return ('assign', [to_expression(item.name)], [to_expression(item, wrapping=False)])
    if kind in ('call', 'invoke'):
        return ('callstat', to_expression(item))
    if kind == 'donode':
        return ('do', to_block(item.body))
    if kind == 'whileloop':
        return ('while', to_expression(item.test), to_block(item.body))
    if kind == 'repeatloop':
        return ('repeat', to_block(item.body), to_expression(item.test))
    if kind in ('ifnode', 'elseif'):
        clauses = []
        cursor = item
        while isinstance(cursor, (ifnode, elseif)):
            clauses.append((to_expression(cursor.test), to_block(cursor.body)))
            cursor = cursor.orelse
        return ('if', clauses, to_block(cursor) if cursor is not None else None)
    if kind == 'fornum':
        return ('fornum', item.target.id, to_expression(item.start), to_expression(item.stop), to_expression(item.step) if item.step is not None else None, to_block(item.body))
    if kind == 'forin':
        return ('forin', [target.id for target in item.targets], [to_expression(value) for value in item.iter], to_block(item.body))
    if kind == 'returnnode':
        return ('return', [to_expression(value) for value in item.values])
    if kind in ('breaknode', 'semicolon'):
        return ('break',) if kind == 'breaknode' else ('nop',)
    if kind in ('gotonode', 'label'):
        return ('goto' if kind == 'gotonode' else 'label', item.name)
    raise valueerror('unsupported object statement ' + kind)


def to_block(item):
    return [to_statement(statement) for statement in item.body]
