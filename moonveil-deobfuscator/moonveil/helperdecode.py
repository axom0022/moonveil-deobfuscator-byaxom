from builtins import ArithmeticError as arithmeticerror, KeyError as keyerror, RecursionError as recursionerror, TypeError as typeerror, ValueError as valueerror
from .vendor.moonveil_vm.luai import luafunction
from .vendor.moonveil_vm.lemit import b_fn
from .sourcecleanup import resolver_type, names
_xor = 'local function f1(p1,p2)\n  local v1,v2,v3,v4,v5\n  v3,v1 = 1,0\n  while true do\n    if p1 > 0 and p2 > 0 then\n      v4,v2 = p1 % 2,p2 % 2\n      if v4 ~= v2 then\n        v1 = v1 + v3\n      else\n      end\n      p1,p2,v3 = (p1 - v4) / 2,(p2 - v2) / 2,v3 * 2\n      continue\n    else\n      break\n    end\n  end\n  if p1 < p2 then\n    p1 = p2\n  else\n  end\n  while true do\n    if p1 > 0 then\n      v5 = p1 % 2\n      if v5 > 0 then\n        v1 = v1 + v3\n      else\n      end\n      p1,v3 = (p1 - v5) / 2,v3 * 2\n      continue\n    else\n      break\n    end\n  end\n  return v1\nend\nreturn f1\n'
_string = "local function f1(p1,p2)\n  local v1,v2,v3,v4,v5\n  v2,v3 = _G.string.char,_G.string.byte\n  v5 = ''\n  v4,v1 = 0,#p1 - 1\n  if v1 ~= v1 then\n  else\n    while true do\n      if (v4 > v1) or false then\n        break\n      else\n        local v6 = v4\n        v5 = v5 .. v2(xor(v3(p1,v6 + 1),v3(p2,v6 % #p2 + 1)))\n        v4 = v4 + 1\n        if v4 ~= v4 then\n          break\n        else\n          continue\n        end\n      end\n    end\n  end\n  return v5\nend\nreturn f1\n"

def replace(node, old, new):
    if node == ('name', old):
        return ('name', new)
    if isinstance(node, tuple):
        return tuple((replace(x, old, new) for x in node))
    if isinstance(node, list):
        return [replace(x, old, new) for x in node]
    return node

def canonical(function):
    from .cffsource import recover
    return recover(b_fn([('localfunc', 'candidate', function), ('return', [('name', 'candidate')])]))[0]

def install(it, *, max_bytes=4000000, max_shapes=128):
    saved = it.call
    cache = {}
    string = it.g_value.get(b'string')
    char = string.get(b'char')
    byte = string.get(b'byte')
    from .vendor.moonveil_vm.luai import s_char, s_byte
    trusted_string = char is s_char and byte is s_byte
    stats = {'xor_calls': 0, 'string_xor_calls': 0, 'recognized_xor_shapes': 0, 'recognized_string_shapes': 0, 'shape_attempts': 0}

    def shape(fn):
        key = id(fn.body)
        if key in cache:
            return cache[key][1:]
        if stats['shape_attempts'] >= max_shapes:
            return (None, None)
        stats['shape_attempts'] += 1
        cache[key] = (fn.body, None, None)
        if len(fn.ps) != 2 or fn.va:
            return (None, None)
        todo = [fn.body]
        count = 0
        hascalls = False
        while todo:
            node = todo.pop()
            if not isinstance(node, (tuple, list)):
                continue
            count += 1
            if count > 4096 or (node and node[0] == 'function'):
                return (None, None)
            if node and node[0] in ('call', 'mcall'):
                hascalls = True
            todo.extend((x for x in node if isinstance(x, (tuple, list))))
        try:
            resolver = resolver_type([])
            resolved = resolver.expr(('function', fn.ps, False, fn.body), {})
            free = names(resolved) - resolver.bindings.keys()
            if not free and (not hascalls) and (canonical(resolved) == _xor):
                cache[key] = (fn.body, 'xor', None)
                stats['recognized_xor_shapes'] += 1
            elif '_G' in free and len(free) == 2:
                dependency = next(iter(free - {'_G'}))
                if canonical(replace(resolved, dependency, 'xor')) == _string:
                    cache[key] = (fn.body, 'string', dependency)
                    stats['recognized_string_shapes'] += 1
        except (valueerror, typeerror, keyerror, arithmeticerror, recursionerror):
            pass
        return cache[key][1:]

    def call(fn, args):
        if isinstance(fn, luafunction) and len(fn.ps) == 2 and (not fn.va) and (len(args) == 2):
            kind, dependency = shape(fn)
            if kind == 'xor' and all((type(v) in (int, float) and 0 <= v <= 4294967295 and (v == int(v)) for v in args)):
                stats['xor_calls'] += 1
                return [int(args[0]) ^ int(args[1])]
            if kind == 'string' and all((isinstance(v, bytes) for v in args)) and args[1] and (max(map(len, args)) <= max_bytes):
                if trusted_string and it.getvar(fn.sc, '_G') is it.g_value and (it.g_value.get(b'string') is string) and (string.get(b'char') is char) and (string.get(b'byte') is byte):
                    helper = it.getvar(fn.sc, dependency)
                    if isinstance(helper, luafunction) and shape(helper)[0] == 'xor':
                        stats['string_xor_calls'] += 1
                        data, key = args
                        return [bytes((v ^ key[i % len(key)] for i, v in enumerate(data)))]
        return saved(fn, args)
    it.call = call
    return stats
