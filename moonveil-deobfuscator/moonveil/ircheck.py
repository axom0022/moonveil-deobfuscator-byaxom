register_fields = {'MOVE': ('a', 'b'), 'LOADNIL': ('a',), 'LOADN': ('a',), 'LOADK': ('a',), 'GETUPVAL': ('a',), 'SETUPVAL': ('a',), 'GETIMPORT': ('a',), 'SETGLOBAL': ('v',), 'GETTABLE': ('a', 't', 'k'), 'SETTABLE': ('t', 'k', 'v'), 'GETFIELD': ('a', 't'), 'SETFIELD': ('t', 'v'), 'GETTABLEN': ('a', 't'), 'SETTABLEN': ('t', 'v'), 'NAMECALL': ('a', 'o'), 'CALL': ('a',), 'RETURN': (), 'GETVARARGS': ('a',), 'NEWTABLE': ('a',), 'SETLIST': ('t', 'src'), 'CONCAT': ('a', 'first', 'last'), 'LOADB': ('a',), 'NOT': ('a', 'b'), 'LEN': ('a', 'b'), 'ORK': ('a', 'b'), 'JUMPIF': ('a',), 'JUMPIFNOT': ('a',), 'JUMPEQK': ('a',), 'JUMPNIL': ('a',), 'JUMPEQB': ('a',), 'CLOSURE': ('a',), 'CLOSEUPVALS': ('a',)}
for _op in ('ADD', 'SUB', 'MUL', 'DIV', 'MOD', 'POW'):
    register_fields[_op] = ('a', 'b', 'c')
for _op in ('ADDK', 'SUBK', 'MULK', 'DIVK', 'MODK', 'POWK', 'SUBRK'):
    register_fields[_op] = ('a', 'b')
for _op in ('JUMPIFEQ', 'JUMPIFNOTEQ', 'JUMPIFLT', 'JUMPIFNOTLT', 'JUMPIFLE', 'JUMPIFNOTLE'):
    register_fields[_op] = ('a', 'b')
for _op in ('FORGPREP', 'FORGLOOP', 'FORNPREP', 'FORNLOOP'):
    register_fields[_op] = ('a',)

def validate(root, path='0'):
    errors = []
    slots = root.get('nslots')

    def integer(v):
        return isinstance(v, int) and (not isinstance(v, bool))

    def error(c, message):
        errors.append({'prototype': path, 'pc': c.get('pc'), 'reason': message})
    if not integer(slots) or not 0 <= slots <= 256:
        error({}, 'invalid register count')
        return errors
    params = root.get('nparams')
    ups = root.get('nups')
    if not integer(params) or not 0 <= params <= slots:
        error({}, 'invalid parameter count')
    if not integer(ups) or not 0 <= ups <= 256:
        error({}, 'invalid upvalue count')

    def reg(c, value, label, allow_end=False):
        if not integer(value) or not 0 <= value < slots + bool(allow_end):
            error(c, 'register outside prototype: ' + label)
    for c in root['code']:
        op = c['op']
        for field in register_fields.get(op, ()):
            reg(c, c.get(field), field)
        if op == 'NAMECALL' and integer(c.get('a')):
            reg(c, c['a'] + 1, 'self slot')
        if op == 'CONCAT' and integer(c.get('first')) and integer(c.get('last')):
            if c['first'] > c['last']:
                error(c, 'reversed CONCAT range')
        if op == 'CALL':
            for key in ('nargs', 'nres'):
                n = c.get(key)
                if not integer(n) or n < -1:
                    error(c, 'invalid CALL ' + key)
                elif n > 0 and integer(c.get('a')):
                    reg(c, c['a'] + n - (key == 'nres'), key + ' end')
        if op == 'RETURN':
            n = c.get('n')
            a = c.get('a')
            if not integer(n) or n < -1:
                error(c, 'invalid return count')
            elif n != 0:
                reg(c, a, 'return start')
                if n > 0 and integer(a):
                    reg(c, a + n - 1, 'return end')
        if op in ('GETUPVAL', 'SETUPVAL'):
            u = c.get('u')
            if not integer(u) or not integer(ups) or (not 0 <= u < ups):
                error(c, 'upvalue outside prototype')
        if op == 'CLOSURE' and str(c.get('child')) not in root['children']:
            error(c, 'missing child prototype')
    for key, child in root['children'].items():
        errors.extend(validate(child, path + '.' + str(key)))
    return errors
