from builtins import AttributeError as attributeerror, TypeError as typeerror, ValueError as valueerror
from luaparser import ast, astnodes as n_value
alphabet = b'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
bits_value = 'function(j)\nif j=="=" then return "" end\nlocal q,o="",("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"):find(j)-1\nfor p=6,1,-1 do q=q..(o%2^p-o%2^(p-1)>0 and "1" or "0") end\nreturn q\nend'
byte_value = 'function(w)\nif #w~=8 then return "" end\nlocal a=0\nfor z=1,8 do a=a+(w:sub(z,z)=="1" and 2^(8-z) or 0) end\nreturn char(a)\nend'
expected_value = None

def signature(fn, env):
    from .pure import constant_bytes, builtin_type, unsupported, table_type, key
    from .core import walk
    locals_ = {a.id for a in fn.args if isinstance(a, n_value.Name)}
    for node in walk(fn.body):
        if isinstance(node, n_value.LocalAssign):
            locals_.update((t.id for t in node.targets if isinstance(t, n_value.Name)))
        if isinstance(node, n_value.Fornum):
            locals_.add(node.target.id)
    names = {}

    def constant_ref(n):
        if isinstance(n, n_value.Name) and n.id not in locals_:
            return env.get(n.id)
        if isinstance(n, n_value.Number):
            return n.n
        if isinstance(n, n_value.String):
            return constant_bytes(n)
        if isinstance(n, n_value.Index):
            value = constant_ref(n.value)
            index = n.idx.id if n.notation == n_value.IndexNotation.DOT else key(constant_ref(n.idx))
            if isinstance(value, table_type):
                return value.get(index)
        raise unsupported('not a constant reference')

    def sig(n, field=False):
        if isinstance(n, n_value.Index):
            try:
                value = constant_ref(n)
                if isinstance(value, builtin_type):
                    return ('builtin', value.name)
                if isinstance(value, bytes):
                    return ('string', value)
            except unsupported:
                pass
        if isinstance(n, n_value.Name):
            if field:
                return ('field', n.id)
            if n.id in locals_:
                if n.id not in names:
                    names[n.id] = len(names)
                return ('local', names[n.id])
            value = env.get(n.id)
            if isinstance(value, bytes):
                return ('string', value)
            if isinstance(value, builtin_type):
                return ('builtin', value.name)
            raise unsupported('nonconstant capture in specialization')
        if isinstance(n, n_value.String):
            return ('string', constant_bytes(n))
        if isinstance(n, n_value.Number):
            return ('number', n.n)
        if isinstance(n, (int, float)):
            return ('number', n)
        if type(n).__name__ == 'UMinusOp' and isinstance(n.operand, n_value.Number):
            return ('number', -n.operand.n)
        if n is None:
            return None
        if isinstance(n, list):
            return tuple((sig(x) for x in n if type(x).__name__ != 'SemiColon'))
        if isinstance(n, n_value.Node):
            fields = []
            for k, v in vars(n).items():
                if k.startswith('_') or k in ('comments', 'wrapped'):
                    continue
                is_field = isinstance(n, n_value.Invoke) and k == 'func' or (isinstance(n, n_value.Index) and n.notation == n_value.IndexNotation.DOT and (k == 'idx'))
                fields.append((k, sig(v, is_field)))
            return (type(n).__name__, tuple(fields))
        return str(n)
    return sig(fn)

def expected():
    global expected_value
    if expected_value is None:
        from .pure import evaluator, env_type
        ev = evaluator()
        env = env_type(ev.root)
        env.data['char'] = ev.root.get('string')['char']
        expected_value = (signature(ast.parse('return ' + bits_value).body.body[0].values[0], env), signature(ast.parse('return ' + byte_value).body.body[0].values[0], env))
    return expected_value

def gsub(pattern, fn, data, max_count):
    from .pure import closure_type, unsupported, limit_type
    if not isinstance(fn, closure_type):
        return None
    if pattern not in (b'.', b'%d%d%d?%d?%d?%d?%d?%d?'):
        return None
    try:
        shape = signature(fn.node, fn.env)
    except (unsupported, attributeerror, typeerror, valueerror):
        return None
    bits, byte = expected()
    if pattern == b'.' and shape == bits:
        if len(data) * 6 > 4000000:
            raise limit_type('Base64 bitstream size limit')
        chunks = []
        count = min(len(data), max_count)
        for c in data[:count]:
            if c == 61:
                continue
            i = alphabet.find(bytes((c,)))
            if i < 0:
                raise unsupported('invalid Base64 character')
            chunks.append(format(i, '06b').encode())
        chunks.append(data[count:])
        return (b''.join(chunks), count)
    if pattern == b'%d%d%d?%d?%d?%d?%d?%d?' and shape == byte:
        if any((c not in (48, 49) for c in data)):
            return None
        import re
        out = []
        end = 0
        count = 0
        for match in re.finditer(b'[01]{2,8}', data):
            if count >= max_count:
                break
            chunk = match.group()
            out.append(data[end:match.start()])
            if len(chunk) == 8:
                out.append(bytes((int(chunk, 2),)))
            end = match.end()
            count += 1
        out.append(data[end:])
        return (b''.join(out), count)
    return None
