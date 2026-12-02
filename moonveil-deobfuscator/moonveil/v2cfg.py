from builtins import BaseException as baseexception, Exception as exception, ValueError as valueerror
from dataclasses import dataclass
from collections import Counter as counter_value
import re
from .vm import vmlimit
from .luaruntime import scope_type, luatable, luafunction, returnex, breakex, continueex, truthy
from .luastring import lua
from .luaemit import e_fn, b_fn
safe_globals = {'string', 'table', 'bit32', 'math', 'buffer', 'coroutine', 'type', 'select', 'setmetatable', 'getmetatable', 'pairs', 'ipairs', 'error', 'assert', 'tonumber', 'tostring', 'pcall', 'next', 'unpack', 'getfenv'}

class unsupported(exception):
    pass

class boundary(baseexception):

    def __init__(self, target):
        self.target = target

class needchoice(baseexception):

    def __init__(self, condition):
        self.condition = condition

class found_type(baseexception):
    pass

class scripterror(baseexception):

    def __init__(self, args):
        self.arguments = args

@dataclass(frozen=True)
class expr_type:
    text: str
    result: bool = False
    known_truth: bool | None = None
    known_type: str | None = None
    origin: str | None = None

@dataclass(frozen=True)
class expansion:
    name: str
    start: int = 1

class multireturn(list):

    def __init__(self, name):
        super().__init__([expansion(name)])
        self.name = name

    def __getitem__(self, key):
        if isinstance(key, int):
            return expr_type(self.name + '[' + str(key + 1) + ']')
        return super().__getitem__(key)

class registers_type(luatable):

    def __init__(self, name, known=None):
        super().__init__()
        self.name = name
        self.known = {} if known is None else known

class varpack(luatable):

    def __init__(self, prefix, tail):
        super().__init__()
        self.prefix = prefix
        self.tail = tail

    def get(self, key):
        if key in self.h:
            return self.h[key]
        if key == b'n':
            offset = len(self.prefix) - self.tail.start + 1
            return expr_type(self.tail.name + '.n' if offset == 0 else '(' + self.tail.name + '.n + ' + str(offset) + ')')
        if not isinstance(key, int):
            raise unsupported('dynamic pack index')
        if 1 <= key <= len(self.prefix):
            return self.prefix[key - 1]
        return expr_type(self.tail.name + '[' + str(key - len(self.prefix) + self.tail.start - 1) + ']')

def literal(v):
    if isinstance(v, expr_type):
        if v.result:
            raise unsupported('unresolved external multiple return values')
        return v.text
    if v is None:
        return 'nil'
    if v is True:
        return 'true'
    if v is False:
        return 'false'
    if isinstance(v, bytes):
        return lua(v)
    if isinstance(v, (int, float)):
        if v != v:
            raise unsupported('nonfinite constant with unspecified NaN representation')
        if v == float('inf'):
            return '(1/0)'
        if v == float('-inf'):
            return '(-1/0)'
        return str(v)
    if isinstance(v, registers_type):
        return v.name
    raise unsupported('non-scalar expression: ' + type(v).__name__)

def _walk(n):
    if isinstance(n, (tuple, list)):
        yield n
        for x in n:
            yield from _walk(x)

def snapshot(it, entry, tables, *, arguments=()):
    names = ('call', 'ev', 'index', 'getvar', 'stat')
    saved = {n: getattr(it, n) for n in names}
    frames = []
    current = [None]
    result = {}
    active_loops = []

    def stat(statement, sc):
        looping = statement[0] in ('repeat', 'while', 'fornum', 'forin')
        if looping:
            active_loops.append((frames[-1][0] if frames else None, statement))
        try:
            return saved['stat'](statement, sc)
        finally:
            if looping:
                active_loops.pop()
    ids = {id(t) for t in tables}
    image_ids = set()
    todo = list(tables)
    while todo:
        value = todo.pop()
        if not isinstance(value, luatable) or id(value) in image_ids:
            continue
        image_ids.add(id(value))
        todo.extend(value.h.values())

    def call(fn, args):
        if isinstance(fn, luafunction):
            sc = scope_type(fn.sc)
            for i, name in enumerate(fn.ps):
                sc.v[name] = args[i] if i < len(args) else None
            if fn.va:
                sc.v['...'] = list(args[len(fn.ps):])
            frames.append((fn, sc, args))
            try:
                it.block(fn.body, sc)
            except returnex as r:
                return r.v
            finally:
                frames.pop()
            return []
        return saved['call'](fn, args)

    def ev(e, sc):
        previous = current[0]
        current[0] = (e, sc)
        try:
            return saved['ev'](e, sc)
        finally:
            current[0] = previous

    def index(obj, key):
        if id(obj) in ids:
            if not frames:
                raise unsupported('instruction access outside Lua frame')
            e, sc = current[0]
            if e[0] != 'index':
                raise unsupported('non-index instruction fetch')

            def frame_value(expr):
                if expr[0] == 'name':
                    scope = frame
                    while scope is not None:
                        if expr[1] in scope.v:
                            return scope.v[expr[1]]
                        scope = scope.p
                    raise unsupported('dispatcher frame path refers to a global')
                if expr[0] == 'index':
                    obj = frame_value(expr[1])
                    keyexpr = expr[2]
                    if not isinstance(obj, luatable) or obj.mt is not None:
                        raise unsupported('non-plain indexed dispatcher frame')
                    if keyexpr[0] == 'num':
                        from .luaemit import pyval
                        key = pyval(keyexpr[1]) if isinstance(keyexpr[1], str) else keyexpr[1]
                    elif keyexpr[0] == 'str':
                        from .luatext import decode
                        key = decode(keyexpr[1])
                    else:
                        raise unsupported('nonconstant dispatcher frame slot')
                    return obj.get(key)
                raise unsupported('dispatcher frame location is not a local path')
            owners = {id(owner) for owner, st in active_loops if st[0] in ('repeat', 'while')}
            matching = [item for item in frames if id(item[0]) in owners]
            if not matching:
                raise unsupported('instruction access outside dispatcher loop')
            fn, frame, args = matching[-1]
            loops = [st for owner, st in active_loops if owner is fn and st[0] in ('repeat', 'while')]
            if not loops:
                raise unsupported('instruction access outside dispatcher loop')
            loops = loops[:1]
            loop = loops[0]
            body = loop[1] if loop[0] == 'repeat' else loop[2]
            if frame_value(e[2]) != key or type(key) not in (int, float):
                raise unsupported('non-numeric dispatcher PC location')
            pc_containers = set()
            part = e[2]
            while part[0] == 'index':
                pc_containers.add(id(frame_value(part[1])))
                part = part[1]
            stores = counter_value()
            locations = {}
            for n in _walk(fn.body):
                if n and n[0] == 'assign':
                    for tg in n[1]:
                        if tg[0] == 'index':
                            try:
                                value = frame_value(tg[1])
                            except unsupported:
                                continue
                            if isinstance(value, luatable) and value is not it.g_value and (id(value) not in image_ids | pc_containers):
                                name = e_fn(tg[1])
                                stores[name] += 1
                                locations[name] = (tg[1], value)
            candidates = sorted(((count, name) for name, count in stores.items()), reverse=True)
            if not candidates or (len(candidates) > 1 and candidates[0][0] == candidates[1][0]):
                raise unsupported('register table not structurally unique: ' + repr(candidates[:4]) + ' pc=' + e_fn(e[2]) + ' locals=' + repr(list(frame.v)))
            regname = candidates[0][1]
            regexpr, regs = locations[regname]
            roots = []
            for expr in (regexpr, e[2]):
                while expr[0] == 'index':
                    expr = expr[1]
                owner = frame
                while owner is not None and expr[1] not in owner.v:
                    owner = owner.p
                roots.append(owner)
            clone_root = frame
            owner = frame
            while owner is not None:
                if owner in roots:
                    clone_root = owner
                owner = owner.p
            if frame_value(e[2]) != key:
                raise unsupported('dispatcher PC changed during frame discovery')
            result.update(function=fn, entry_function=entry, scope=frame, clone_root_scope=clone_root, body=body, loop=loop, pc_name=e[2][1] if e[2][0] == 'name' else None, pc_expression=e[2], code_name=e_fn(e[1]), code=obj, register_name=regname, register_expression=regexpr, registers=regs, fetch_expression=e)
            raise found_type()
        if obj is it.g_value:
            if key in (b'_G', b'_ENV') and saved['index'](obj, key) is it.g_value:
                return it.g_value
            if isinstance(key, bytes) and key.decode('ascii', errors='replace') in safe_globals:
                return saved['index'](obj, key)
            raise unsupported('application global access before first instruction: ' + repr(key))
        return saved['index'](obj, key)

    def getvar(sc, name):
        if name in ('_G', '_ENV') and saved['getvar'](sc, name) is it.g_value:
            return it.g_value
        if it.lookup(sc, name) is None and name not in safe_globals:
            raise unsupported('application global before instruction fetch: ' + name)
        return saved['getvar'](sc, name)
    try:
        it.call = call
        it.ev = ev
        it.index = index
        it.getvar = getvar
        it.stat = stat
        try:
            it.call(entry, list(arguments))
        except found_type:
            pass
        if not result:
            raise unsupported('entry returned without fetching instructions')
        return result
    finally:
        for n, v in saved.items():
            setattr(it, n, v)

class stepper_type:

    def __init__(self, it, snap, tables, *, code_overrides=None, constant_rewrites=False):
        self.it = it
        self.snap = snap
        self.tables = tables
        self.code_overrides = {} if code_overrides is None else code_overrides
        self.constant_rewrites = constant_rewrites
        self.saved = {n: getattr(it, n) for n in ('call', 'ev', 'index', 'setindex', 'binop', 'stat', 'getvar')}
        self.frozen = set()

        def freeze(v):
            if not isinstance(v, luatable) or id(v) in self.frozen:
                return
            self.frozen.add(id(v))
            for x in v.h.values():
                freeze(x)
        for t in tables:
            freeze(t)
        self.closures = []
        self.all_closures = []
        self.tree_operations = 0
        self.operation_limit = 250000
        self.pack_aliases = {}
        self.materialized = {}
        self.materialized_objects = []
        self.observed_instruction_reads = set()
        self.upvalues = None
        self.cell_link = None
        self.cell_index = None
        from .v2 import capture_values
        try:
            captures = capture_values(snap['function'])
            empty = [v for v in captures if isinstance(v, luatable) and (not v.h) and (v is not it.g_value)]
            if len(empty) == 1:
                vectors = [v for v in snap['function'].sc.v.values() if isinstance(v, luatable) and v.h and (set(v.h) == set(range(1, len(v.h) + 1)))]
                for vector in vectors:
                    cell = vector.get(1)
                    if not isinstance(cell, luatable):
                        continue
                    links = [k for k, v in cell.h.items() if v is cell]
                    indices = [k for k, v in cell.h.items() if type(v) is int and v in cell.h]
                    if len(links) == len(indices) == 1:
                        self.upvalues = empty[0]
                        self.cell_link = links[0]
                        self.cell_index = indices[0]
                        break
        except valueerror:
            pass
        self.builtins = {}
        for name, fn in it.g_value.h.items():
            if isinstance(name, bytes) and callable(fn):
                self.builtins[id(fn)] = name.decode()
            if isinstance(name, bytes) and isinstance(fn, luatable) and (fn is not it.g_value):
                for key, value in fn.h.items():
                    if callable(value) and isinstance(key, bytes):
                        self.builtins[id(value)] = name.decode() + '.' + key.decode()

    def clone(self, v, memo):
        if not isinstance(v, (luatable, list, luafunction, scope_type)):
            return v
        if id(v) in memo:
            return memo[id(v)]
        if isinstance(v, scope_type):
            owner = v
            while owner is not None and owner is not self.snap.get('clone_root_scope', self.snap['scope']):
                owner = owner.p
            if owner is None:
                return v
            result = scope_type()
            memo[id(v)] = result
            result.p = self.clone(v.p, memo)
            result.v = {k: self.clone(x, memo) for k, x in v.v.items()}
            return result
        if isinstance(v, luafunction):
            result = luafunction(v.ps, v.va, v.body, v.sc, v.interp)
            memo[id(v)] = result
            result.sc = self.clone(v.sc, memo)
            if result.sc is v.sc:
                memo[id(v)] = v
                return v
            return result
        if id(v) in self.frozen:
            return v
        if isinstance(v, list):
            result = []
            memo[id(v)] = result
            result.extend((self.clone(x, memo) for x in v))
            return result
        if v is self.it.g_value:
            return v
        if v.mt is not None and set(v.mt.h) - {b'__mode'}:
            raise unsupported('mutable frame with behavioral metatable')
        result = luatable()
        result.mt = v.mt
        memo[id(v)] = result
        for k, x in v.h.items():
            result.h[k] = self.clone(x, memo)
        return result

    def getvar(self, sc, name):
        if name in ('_G', '_ENV') and self.saved['getvar'](sc, name) is self.it.g_value:
            return self.it.g_value
        if self.it.lookup(sc, name) is None and name not in safe_globals:
            return self.index(self.it.g_value, name.encode())
        return self.saved['getvar'](sc, name)

    def choose(self, value):
        if not isinstance(value, expr_type):
            return truthy(value)
        if value.known_truth is not None:
            return value.known_truth
        condition = literal(value)
        if condition in self.decisions:
            return self.decisions[condition]
        self.conditions.append(condition)
        if self.choice_pos >= len(self.choices):
            raise needchoice(condition)
        result = self.choices[self.choice_pos]
        self.choice_pos += 1
        self.decisions[condition] = result
        return result

    def temp(self, source, *, origin=None):
        name = '_t' + str(self.tempno)
        self.tempno += 1
        self.events.append('local ' + name + ' = ' + source)
        return expr_type(name, origin=origin)

    def index(self, obj, key):
        if id(obj) in self.active_originals:
            obj = self.active_originals[id(obj)]
        if id(obj) in self.pack_aliases:
            obj = self.pack_aliases[id(obj)]
        if obj is self.active_code:
            if not self.fetch_context:
                self.instruction_reads.add(key)
                self.observed_instruction_reads.add(key)
                return obj.get(key)
            if self.fetched:
                instruction = obj.get(key)
                signature = tuple(sorted(instruction.h.items())) if isinstance(instruction, luatable) else None
                if key == self.pc and signature != self.instruction_signature:
                    self.rewrites += 1
                    if self.rewrites > 8:
                        raise unsupported('instruction rewrite chain limit')
                    self.instruction_signature = signature
                    return instruction
                raise boundary(key)
            self.fetched = True
            if key != self.pc:
                raise unsupported('initial instruction PC mismatch')
            return obj.get(key)
        owner = self.active_instruction_ids.get(id(obj))
        if owner is not None and owner != self.pc:
            self.instruction_reads.add(owner)
            self.observed_instruction_reads.add(owner)
        if self.upvalues is not None and obj is self.upvalues:
            cell = luatable()
            cell.set(self.cell_link, registers_type('U'))
            cell.set(self.cell_index, key)
            return cell
        if id(obj) in self.materialized:
            return self.temp('(' + literal(self.materialized[id(obj)]) + ')[' + literal(key) + ']')
        if isinstance(obj, registers_type):
            if obj.name == 'R' and isinstance(key, int):
                self.register_reads.add(key)
            if not isinstance(key, expr_type) and key in obj.known:
                return obj.known[key]
            return self.temp(obj.name + '[' + literal(key) + ']')
        if isinstance(obj, varpack):
            return obj.get(key)
        if obj is self.it.g_value:
            if not isinstance(key, bytes):
                raise unsupported('dynamic global key')
            return self.temp('_ENV[' + literal(key) + ']', origin='global')
        if isinstance(obj, expr_type):
            return self.temp('(' + literal(obj) + ')[' + literal(key) + ']')
        if isinstance(key, expr_type):
            raise unsupported('symbolic internal table index')
        return self.saved['index'](obj, key)

    def application(self, value):
        if callable(value) and id(value) in self.builtins:
            return self.builtins[id(value)]
        if isinstance(value, luatable) and (not isinstance(value, (registers_type, varpack))):
            if id(value) in self.frozen:
                raise unsupported('shared instruction-image table constant requires identity lifting')
            if id(value) in self.materialized:
                return literal(self.materialized[id(value)])
            if value.mt is not None:
                raise unsupported('application table metatable construction')
            if len(value.h) > 1000:
                raise unsupported('application table size limit')
            name = '_table' + str(self.tempno)
            self.tempno += 1
            self.materialized[id(value)] = expr_type(name)
            self.materialized_objects.append(value)
            self.events.append('local ' + name + ' = {}')
            for k, v in value.h.items():
                self.events.append(name + '[' + literal(k) + '] = ' + self.application(v))
            return name
        return literal(value)

    def setindex(self, obj, key, value):
        if id(obj) in self.active_originals:
            obj = self.active_originals[id(obj)]
        if id(obj) in self.pack_aliases:
            obj = self.pack_aliases[id(obj)]
        if id(obj) in self.materialized:
            obj = self.materialized[id(obj)]
        if isinstance(obj, (registers_type, expr_type)):
            if isinstance(obj, registers_type):
                if isinstance(key, expr_type):
                    obj.known.clear()
                else:
                    obj.known.pop(key, None)
            self.events.append(literal(obj) + '[' + literal(key) + '] = ' + self.application(value))
            return
        if obj is self.it.g_value:
            raise unsupported('global mutation')
        if obj is self.active_code:
            if key != self.pc and (not self.constant_rewrites):
                raise unsupported('cross-instruction mutation requires persistent-state lifting')
            if not isinstance(value, luatable):
                raise unsupported('instruction replacement is not a table')
            self.active_instruction_ids[id(value)] = key
        elif id(obj) in self.active_instruction_ids and self.active_instruction_ids[id(obj)] != self.pc and (not self.constant_rewrites):
            raise unsupported('cross-instruction mutation requires persistent-state lifting')
        if isinstance(key, expr_type):
            raise unsupported('symbolic internal table write')
        if id(obj) in self.frozen:
            raise unsupported('instruction/prototype mutation')
        return self.saved['setindex'](obj, key, value)

    def static_operand(self, e, sc, depth=0):
        if depth > 32:
            return (False, None)
        if e[0] in ('nil', 'true', 'false', 'num', 'str'):
            return (True, self.saved['ev'](e, sc))
        if e[0] == 'paren':
            return self.static_operand(e[1], sc, depth + 1)
        if e[0] == 'name':
            owner = self.it.lookup(sc, e[1])
            return (True, owner[e[1]]) if owner is not None else (False, None)
        if e[0] == 'index':
            a, obj = self.static_operand(e[1], sc, depth + 1)
            b, key = self.static_operand(e[2], sc, depth + 1)
            if a and b and (type(obj) is luatable) and (obj is not self.it.g_value) and (obj.mt is None) and (id(obj) not in self.frozen) and (id(obj) not in self.materialized) and (obj is not getattr(self, 'active_code', None)) and (id(obj) not in getattr(self, 'active_instruction_ids', {})) and (type(key) in (bytes, bool, int, float)):
                return (True, obj.get(key))
        return (False, None)

    def binop(self, e, sc):
        op = e[1]
        left = self.it.ev(e[2], sc)
        if op in ('and', 'or'):
            if isinstance(left, expr_type) and left.origin == 'global':
                safe, right = self.static_operand(e[3], sc)
                if safe and type(right) in (bytes, bool, int, float, type(None)):
                    return expr_type('(' + literal(left) + ' ' + op + ' ' + literal(right) + ')')
            yes = self.choose(left)
            if op == 'and':
                return self.it.ev(e[3], sc) if yes else left
            return left if yes else self.it.ev(e[3], sc)
        right = self.it.ev(e[3], sc)
        if isinstance(left, expr_type) or isinstance(right, expr_type):
            numeric = all((isinstance(v, (int, float)) and (not isinstance(v, bool)) or (isinstance(v, expr_type) and v.known_truth is True) for v in (left, right)))
            return expr_type('(' + literal(left) + ' ' + op + ' ' + literal(right) + ')', known_truth=True if numeric and op not in ('==', '~=', '<', '>', '<=', '>=') else None)
        scope = scope_type()
        scope.v.update(left=left, right=right)
        return self.saved['binop'](('bin', op, ('name', 'left'), ('name', 'right')), scope)

    def ev(self, e, sc):
        previous = self.fetch_context
        self.fetch_context = e is self.snap['fetch_expression']
        try:
            return self._ev(e, sc)
        finally:
            self.fetch_context = previous

    def _ev(self, e, sc):
        self.tree_operations += 1
        if self.tree_operations > self.operation_limit:
            raise unsupported('per-instruction symbolic replay operation limit')
        if e[0] == 'un':
            value = self.it.ev(e[2], sc)
            if isinstance(value, expr_type):
                return expr_type('(' + e[1] + ' ' + literal(value) + ')')
            scope = scope_type()
            scope.v['value'] = value
            return self.saved['ev'](('un', e[1], ('name', 'value')), scope)
        result = self.saved['ev'](e, sc)
        if isinstance(result, expansion):
            return expr_type(result.name + '[' + str(result.start) + ']')
        if e[0] == 'table' and isinstance(result, luatable):
            tails = [(k, v) for k, v in result.h.items() if isinstance(v, expansion)]
            if tails:
                if len(tails) != 1:
                    raise unsupported('multiple dynamic table expansion tails')
                k, tail = tails[0]
                if not isinstance(k, int) or any((not isinstance(q, int) or q > k for q in result.h)):
                    raise unsupported('mixed-key dynamic table expansion')
                return varpack([result.get(i) for i in range(1, k)], tail)
        return result

    def argument(self, value):
        if isinstance(value, expansion):
            return 'table.unpack(' + value.name + ',' + str(value.start) + ',' + value.name + '.n)'
        return self.application(value)

    def table_expression(self, value):
        if id(value) in self.pack_aliases:
            value = self.pack_aliases[id(value)]
        if isinstance(value, varpack):
            if not value.prefix and value.tail.start == 1 and (set(value.h) <= {b'n'}):
                return value.tail.name
            return 'table.pack(' + ', '.join([literal(v) for v in value.prefix] + [self.argument(value.tail)]) + ')'
        if isinstance(value, (registers_type, expr_type)):
            return literal(value)
        raise unsupported('internal table is not a runtime expression')

    def pack(self, args):
        if args and isinstance(args[-1], expansion):
            return varpack(args[:-1], args[-1])
        result = luatable()
        for i, v in enumerate(args, 1):
            result.set(i, v)
        result.set(b'n', len(args))
        return result

    def is_recursive_unpack(self, fn):
        if not isinstance(fn, luafunction) or fn.va or len(fn.ps) != 3:
            return False
        cache = getattr(self, 'unpack_proofs', None)
        if cache is None:
            cache = self.unpack_proofs = {}
        if id(fn) not in cache:
            from .helperproof import range_unpack
            cache[id(fn)] = (fn, self.canonical_unpack(fn) or range_unpack(self.it, fn))
        return cache[id(fn)][1]

    def canonical_unpack(self, fn):
        if not isinstance(fn, luafunction) or len(fn.ps) != 3 or len(fn.body) != 2:
            return False
        a, b, c = [('name', n) for n in fn.ps]
        guard, ret = fn.body
        if guard != ('if', [(('bin', '>', b, c), [('return', [])])], None):
            return False
        if ret[0] != 'return' or len(ret[1]) != 2 or ret[1][0] != ('index', a, b):
            return False
        call = ret[1][1]
        if call[0] != 'call' or call[2] != [a, ('bin', '+', b, ('num', '1')), c]:
            return False
        try:
            return self.it.ev(call[1], fn.sc) is fn
        except exception:
            return False

    def is_vararg_copy(self, fn):
        if not isinstance(fn, luafunction) or len(fn.ps) != 2 or (not fn.va):
            return False
        body = [st for st in fn.body if st[0] != 'nop']
        if len(body) != 3:
            return False
        a, b, loop = body
        if a[0] != 'local' or len(a[1]) != 1 or a[2] != [('table', [('v', ('vararg',))])]:
            return False
        if b[0] != 'local' or len(b[1]) != 1 or len(b[2]) != 1:
            return False
        call = b[2][0]
        if call[0] != 'call' or call[1] != ('name', 'select') or len(call[2]) != 2 or (call[2][1] != ('vararg',)):
            return False
        try:
            if self.it.ev(call[2][0], fn.sc) != b'#' or self.saved['getvar'](fn.sc, 'select') is not self.it.g_value.get(b'select'):
                return False
        except exception:
            return False
        if loop[0] != 'fornum' or loop[3] != ('name', b[1][0]) or loop[4] is not None:
            return False
        try:
            if self.it.ev(loop[2], fn.sc) != 1:
                return False
        except exception:
            return False
        i = ('name', loop[1])
        dest = ('name', fn.ps[0])
        start = ('name', fn.ps[1])
        if len(loop[5]) != 1:
            return False
        st = loop[5][0]
        if st[0] != 'assign' or len(st[1]) != 1 or len(st[2]) != 1:
            return False
        target = st[1][0]
        value = st[2][0]
        if value != ('index', ('name', a[1][0]), i) or target[0] != 'index' or target[1] != dest:
            return False
        idx = target[2]
        if idx[0] != 'bin' or idx[1] != '-' or idx[2] != ('bin', '+', start, i):
            return False
        try:
            return self.it.ev(idx[3], fn.sc) == 1
        except exception:
            return False

    def range_unpack(self, value, start, end):
        name = '_seq' + str(self.tempno)
        self.tempno += 1
        self.events.append('local ' + name + ' = table.pack(table.unpack(' + self.table_expression(value) + ',' + literal(start) + ',' + literal(end) + '))')
        return multireturn(name)

    def call(self, fn, args):
        if args and id(args[0]) in self.pack_aliases:
            args = [self.pack_aliases[id(args[0])]] + args[1:]
        if self.is_vararg_copy(fn) and len(args) >= 3 and isinstance(args[-1], expansion):
            dst, start = args[:2]
            tail = args[-1]
            prefix = args[2:-1]
            if not isinstance(start, int) or start < 1:
                raise unsupported('dynamic vararg-copy destination')
            if isinstance(dst, (registers_type, expr_type)):
                packed = self.pack(args[2:])
                self.events.append('table.move(' + self.table_expression(packed) + ', 1, ' + literal(packed.get(b'n')) + ', ' + str(start) + ', ' + literal(dst) + ')')
                return []
            if isinstance(dst, luatable) and all((type(k) is int and 1 <= k < start for k in dst.h)):
                self.pack_aliases[id(dst)] = varpack([dst.get(i) for i in range(1, start)] + prefix, tail)
                self.materialized_objects.append(dst)
                return []
            raise unsupported('nonempty dynamic vararg-copy destination')
        if self.is_recursive_unpack(fn) and len(args) == 3 and isinstance(args[0], registers_type) and isinstance(args[2], expr_type):
            return self.range_unpack(*args)
        if self.is_recursive_unpack(fn) and args and isinstance(args[0], varpack):
            value = args[0]
            start = args[1]
            end = args[2]
            if not value.prefix and start == 1 and (end == value.get(b'n')):
                return multireturn(value.tail.name)
        if isinstance(fn, expr_type):
            name = '_ret' + str(self.tempno)
            self.tempno += 1
            self.events.append('local ' + name + ' = table.pack(' + literal(fn) + '(' + ', '.join((self.argument(a) for a in args)) + '))')
            return multireturn(name)
        builtin = self.builtins.get(id(fn))
        if builtin == 'type' and len(args) == 1 and isinstance(args[0], expr_type) and (args[0].known_type is not None):
            return [args[0].known_type.encode()]
        if builtin == 'select' and args:
            if args[0] == b'#':
                if args[1:] and isinstance(args[-1], expansion):
                    tail = args[-1]
                    offset = len(args) - 2 - tail.start + 1
                    return [expr_type(tail.name + '.n' if offset == 0 else '(' + tail.name + '.n + ' + str(offset) + ')')]
                return [len(args) - 1]
            if isinstance(args[0], expr_type):
                raise unsupported('symbolic select offset')
        if builtin in ('pairs', 'ipairs') and any((isinstance(v, expr_type) for v in args)):
            names = ['_iter' + str(self.tempno) + '_' + str(i) for i in range(3)]
            self.tempno += 1
            self.events.append('local ' + ', '.join(names) + ' = ' + builtin + '(' + ', '.join((self.argument(v) for v in args)) + ')')
            return [expr_type(n) for n in names]
        if builtin == 'error':
            raise scripterror([self.argument(v) for v in args])
        if builtin == 'table.insert':
            if args and isinstance(args[0], (registers_type, expr_type)):
                self.events.append('table.insert(' + ', '.join((self.argument(v) for v in args)) + ')')
                return []
            return self.saved['call'](fn, args)
        if builtin == 'table.pack':
            return [self.pack(args)]
        if builtin in ('table.unpack', 'unpack') and args and isinstance(args[0], (registers_type, varpack)):
            t = args[0]
            start = args[1] if len(args) > 1 else 1
            end = args[2] if len(args) > 2 else t.get(b'n')
            if not isinstance(start, int) or not isinstance(end, int):
                return self.range_unpack(t, start, end)
            if end - start > 1000:
                raise unsupported('register unpack size limit')
            return [self.it.index(t, i) for i in range(start, end + 1)]
        if builtin == 'table.move' and len(args) >= 4 and any((isinstance(v, (registers_type, varpack)) for v in args)):
            src, f, e, t = args[:4]
            dst = args[4] if len(args) > 4 else src
            if not all((isinstance(x, int) for x in (f, e, t))):
                self.events.append('table.move(' + ', '.join([self.table_expression(src), literal(f), literal(e), literal(t), self.table_expression(dst)]) + ')')
                return [dst]
            if e - f > 1000:
                raise unsupported('register move size limit')
            vals = [self.it.index(src, i) for i in range(f, e + 1)]
            for i, value in enumerate(vals):
                self.it.setindex(dst, t + i, value)
            return [dst]
        if builtin in ('pcall', 'xpcall') and any((isinstance(v, (expr_type, registers_type, varpack, expansion)) for v in args)):
            name = '_ret' + str(self.tempno)
            self.tempno += 1
            self.events.append('local ' + name + ' = table.pack(' + builtin + '(' + ', '.join((self.argument(v) for v in args)) + '))')
            return multireturn(name)
        if callable(fn) and any((isinstance(v, (expr_type, registers_type, varpack, expansion)) for v in args)):
            pure = builtin in ('type', 'tostring', 'tonumber', 'getmetatable') or (builtin is not None and builtin.startswith(('string.', 'bit32.', 'math.')))
            if pure:
                return [self.temp(builtin + '(' + ', '.join((self.argument(a) for a in args)) + ')')]
            raise unsupported('native helper on symbolic data: ' + str(builtin or getattr(fn, '__name__', 'native')))
        result = self.saved['call'](fn, args)
        if len(result) == 1 and isinstance(result[0], luafunction) and (result[0].body == self.entry_body):
            self.closure_count += 1
            name = 'closure_' + str(self.pc) + '_' + str(self.closure_count)
            self.closures.append((name, result[0]))
            self.all_closures.append((name, result[0]))
            self.events.append('-- ' + name + ' requires child prototype and capture lifting')
            return [expr_type(name)]
        return result

    def fixed(self, values, count):
        tails = [i for i, v in enumerate(values) if isinstance(v, expansion)]
        if not tails:
            return [values[i] if i < len(values) else None for i in range(count)]
        if tails != [len(values) - 1]:
            raise unsupported('non-tail variable return expansion')
        prefix = values[:-1]
        tail = values[-1]
        return [prefix[i] if i < len(prefix) else expr_type(tail.name + '[' + str(tail.start + i - len(prefix)) + ']') for i in range(count)]

    def stat(self, st, sc):
        t = st[0]
        if t in ('assign', 'local'):
            targets = [('name', n) for n in st[1]] if t == 'local' else st[1]
            vals = self.fixed(self.it.args(st[2], sc), len(targets))
            for target, value in zip(targets, vals):
                if target[0] == 'name':
                    if t == 'local':
                        sc.v[target[1]] = value
                    else:
                        self.it.setvar(sc, target[1], value)
                else:
                    self.it.setindex(self.it.ev(target[1], sc), self.it.ev(target[2], sc), value)
            return
        if t == 'if':
            for cond, body in st[1]:
                if self.choose(self.it.ev(cond, sc)):
                    self.it.block(body, scope_type(sc))
                    return
            if st[2] is not None:
                self.it.block(st[2], scope_type(sc))
            return
        if t == 'while':
            while self.choose(self.it.ev(st[1], sc)):
                try:
                    self.it.block(st[2], scope_type(sc))
                except continueex:
                    continue
                except breakex:
                    break
            return
        if t == 'repeat':
            while True:
                scope = scope_type(sc)
                try:
                    self.it.block(st[1], scope)
                except continueex:
                    pass
                except breakex:
                    break
                if self.choose(self.it.ev(st[2], scope)):
                    break
            return
        if t == 'fornum':
            if any((isinstance(self.it.ev(x, sc), expr_type) for x in st[2:5] if x is not None)):
                raise unsupported('symbolic numeric iteration')
        if t == 'forin':
            values = self.it.args(st[2], sc)
            while len(values) < 3:
                values.append(None)
            fn, state, control = values[:3]
            if isinstance(fn, (expr_type, expansion)) or isinstance(state, (expr_type, expansion)) or isinstance(control, (expr_type, expansion)):
                raise unsupported('symbolic generic iteration')
            for _ in range(10000):
                result = self.it.call(fn, [state, control])
                if not result or result[0] is None:
                    return
                if isinstance(result[0], (expr_type, expansion)):
                    raise unsupported('symbolic generic iteration control')
                control = result[0]
                scope = scope_type(sc)
                for i, name in enumerate(st[1]):
                    scope.v[name] = result[i] if i < len(result) else None
                try:
                    self.it.block(st[3], scope)
                except continueex:
                    continue
                except breakex:
                    return
            raise unsupported('generic iteration limit')
        return self.saved['stat'](st, sc)

    def run(self, pc, choices=(), *, initial_registers=None):
        self.pc = pc
        self.choices = choices
        self.choice_pos = 0
        self.conditions = []
        self.decisions = {}
        self.events = []
        self.tempno = 1
        self.fetched = False
        self.closure_count = 0
        self.closures = []
        self.fetch_context = False
        self.materialized = {}
        self.materialized_objects = []
        self.register_reads = set()
        self.pack_aliases = {}
        memo = {id(self.snap['registers']): registers_type('R', dict(initial_registers or {}))}
        sc = scope_type(self.snap['scope'].p)
        memo[id(self.snap['scope'])] = sc
        self.active_code = luatable()
        self.active_instruction_ids = {}
        self.rewrites = 0
        self.instruction_reads = set()
        memo[id(self.snap['code'])] = self.active_code
        base = self.code_overrides.get(id(self.snap['code']), self.snap['code'])
        for index, instruction in base.h.items():
            if not isinstance(instruction, luatable) or instruction.mt is not None:
                raise unsupported('non-data instruction row')
            copied = luatable()
            copied.h = dict(instruction.h)
            self.active_code.set(index, copied)
            memo[id(instruction)] = copied
            original = self.snap['code'].get(index)
            if isinstance(original, luatable):
                memo[id(original)] = copied
            self.active_instruction_ids[id(copied)] = index
        self.active_originals = {k: v for k, v in memo.items() if k != id(self.snap['registers'])}
        self.instruction_signature = tuple(sorted(self.active_code.get(pc).h.items()))
        frames = []
        for value in self.snap['scope'].v.values():
            if not isinstance(value, luatable) or len(value.h) != 2:
                continue
            arrays = [(k, v) for k, v in value.h.items() if isinstance(v, luatable) and (not v.h) and (v is not self.snap['registers'])]
            counts = [k for k, v in value.h.items() if type(v) is int and v == 0]
            if len(arrays) == len(counts) == 1:
                frames.append((value, arrays[0], counts[0]))
        unique = {id(v): item for item in frames for v in [item[0]]}
        if len(unique) > 1:
            raise unsupported('ambiguous vararg frame layout')
        for value, (key, array), countkey in unique.values():
            packed = varpack([], expansion('varargs'))
            memo[id(array)] = packed
            copied = self.clone(value, memo)
            copied.set(countkey, expr_type('varargs.n'))
        sc.p = self.clone(self.snap['scope'].p, memo)
        sc.v = {k: self.clone(v, memo) for k, v in self.snap['scope'].v.items()}
        pc_expr = self.snap.get('pc_expression', ('name', self.snap['pc_name']))

        def frame_value(expr):
            if expr[0] == 'name':
                return sc.v[expr[1]]
            from .luaemit import pyval
            from .luatext import decode
            obj = frame_value(expr[1])
            k = expr[2]
            key = (pyval(k[1]) if isinstance(k[1], str) else k[1]) if k[0] == 'num' else decode(k[1])
            return obj.get(key)
        if pc_expr[0] == 'name':
            sc.v[pc_expr[1]] = pc
        else:
            from .luaemit import pyval
            from .luatext import decode
            key = pc_expr[2]
            key = (pyval(key[1]) if isinstance(key[1], str) else key[1]) if key[0] == 'num' else decode(key[1])
            frame_value(pc_expr[1]).set(key, pc)
        topvars = [k for k, v in sc.v.items() if v == -1 and (not isinstance(v, bool))]
        if len(topvars) > 1:
            raise unsupported('ambiguous stack-top local')
        for name in topvars:
            sc.v[name] = expr_type('top', known_truth=True)

        def statements():
            result = list(self.events)
            for name in topvars:
                if sc.v[name] != expr_type('top', known_truth=True):
                    result.append('top = ' + literal(sc.v[name]))
            return result
        try:
            for n in self.saved:
                setattr(self.it, n, getattr(self, n))

            def loop_exit():
                if not self.snap['function'].body or self.snap['function'].body[-1] is not self.snap['loop']:
                    raise unsupported('dispatcher exit has an unlifted function suffix')
                return {'kind': 'return', 'values': [], 'statements': statements()}
            for _ in range(10000):
                iteration = scope_type(sc)
                try:
                    self.it.block(self.snap['body'], iteration)
                except continueex:
                    pass
                except breakex:
                    return loop_exit()
                loop = self.snap['loop']
                if loop[0] == 'repeat':
                    if self.choose(self.it.ev(loop[2], iteration)):
                        return loop_exit()
                elif not self.choose(self.it.ev(loop[1], sc)):
                    return loop_exit()
            raise unsupported('instruction dispatcher iteration limit')
        except boundary as end:
            if not isinstance(end.target, (int, float)) or end.target != int(end.target):
                raise unsupported('symbolic or nonintegral next PC')
            return {'kind': 'next', 'target': int(end.target), 'statements': statements()}
        except scripterror as end:
            return {'kind': 'error', 'arguments': end.arguments, 'statements': list(self.events)}
        except returnex as end:
            return {'kind': 'return', 'values': [self.argument(v) for v in end.v], 'statements': statements()}
        finally:
            for n, fn in self.saved.items():
                setattr(self.it, n, fn)

    def tree(self, pc, choices=(), depth=0, prefix=(), *, initial_registers=None):
        if depth == 0:
            self.tree_operations = 0
            self.observed_instruction_reads = set()
        if depth > 8:
            raise unsupported('instruction decision-tree depth limit: ' + str(self.conditions[-3:])[:180])

        def strip(statements):
            if statements[:len(prefix)] != list(prefix):
                raise unsupported('non-reproducible instruction replay prefix')
            return statements[len(prefix):]
        try:
            result = self.run(pc, choices, initial_registers=initial_registers)
            result['statements'] = strip(result['statements'])
            return result
        except needchoice as branch:
            before = list(self.events)
            return {'kind': 'branch', 'condition': branch.condition, 'statements': strip(before), 'yes': self.tree(pc, choices + (True,), depth + 1, tuple(before), initial_registers=initial_registers), 'no': self.tree(pc, choices + (False,), depth + 1, tuple(before), initial_registers=initial_registers)}

def recover_cfg(it, entry, tables, *, max_functions=64, stepper_factory=None):
    pending = [('root', entry)]
    protos = []
    seen = {}
    bindings = []
    errors = []
    exhausted = False
    overrides = {}
    while pending:
        name, function = pending.pop(0)
        if len(protos) >= max_functions:
            errors.append({'name': name, 'blocked_by': 'prototype worklist limit'})
            break
        try:
            snap = snapshot(it, function, tables)
        except exception as error:
            errors.append({'name': name, 'blocked_by': type(error).__name__ + ': ' + str(error)[:250]})
            continue
        codeid = id(snap['code'])
        if codeid in seen:
            bindings.append({'name': name, 'prototype': seen[codeid]})
            continue
        ident = len(protos)
        seen[codeid] = ident
        bindings.append({'name': name, 'prototype': ident})
        stepper = (stepper_factory or stepper_type)(it, snap, tables, code_overrides=overrides)
        stepper.entry_body = entry.body
        instructions = []
        normalization = []
        dirty = set()
        stub_flows = {}
        for pc in sorted(snap['code'].h):
            row = {'pc': pc}
            try:
                if exhausted:
                    raise vmlimit('semantic CFG operation budget exhausted')
                row['flow'] = stepper.tree(pc)
                row['instruction_reads'] = sorted(stepper.observed_instruction_reads)
            except vmlimit as error:
                row['blocked_by'] = 'VMLimit: ' + str(error)
                exhausted = True
            except exception as error:
                row['blocked_by'] = type(error).__name__ + ': ' + str(error)[:250]
                if isinstance(error, unsupported) and str(error).startswith('cross-instruction mutation'):
                    from .v2normalize import propose
                    try:
                        proposal = propose(it, snap, tables, pc, overrides, entry.body)
                    except vmlimit:
                        proposal = None
                        exhausted = True
                    if proposal is not None and (not any((set(proposal[2]['targets']) & set(r['targets']) for r in normalization))):
                        image, flow, record = proposal
                        overrides[codeid] = image
                        normalization.append(record)
                        stub_flows[pc] = flow
                        dirty.update((k for k in record['targets'] if k < pc))
                        row = {'pc': pc, 'flow': flow, 'constant_decoding_stub': True}
            instructions.append(row)
        for row in instructions:
            pc = row['pc']
            if pc not in dirty or pc in stub_flows or exhausted:
                continue
            try:
                flow = stepper.tree(pc)
                row.clear()
                row.update(pc=pc, flow=flow, instruction_reads=sorted(stepper.observed_instruction_reads))
            except vmlimit:
                exhausted = True
                row.clear()
                row.update(pc=pc, blocked_by='VMLimit: normalized row replay budget exhausted')
            except exception as error:
                row.clear()
                row.update(pc=pc, blocked_by=type(error).__name__ + ': ' + str(error)[:250])
        if len(tables) == 1 and (not stepper.all_closures) and (not exhausted):
            from .v2facts import replay as replay_with_type_facts
            replay_with_type_facts(it, snap, tables, instructions, overrides, entry.body)
        from .v2normalize import verify_dominance
        verify_dominance(instructions, normalization)
        protos.append({'id': ident, 'name': name, 'instructions': instructions, 'normalization': normalization, 'decoded_instructions': sum(('flow' in r for r in instructions)), 'total_instructions': len(instructions), 'register_variable': snap['register_name'], 'pc_variable': snap['pc_name']})
        if stepper_factory is not None:
            protos[-1]['_code_identity'] = codeid
        if exhausted:
            errors.append({'name': name, 'blocked_by': 'semantic CFG operation budget exhausted; child discovery incomplete'})
            break
        names = set()
        for childname, child in stepper.all_closures:
            qualified = str(ident) + '.' + childname
            if qualified in names:
                continue
            names.add(qualified)
            pending.append((qualified, child))
    total = sum((len(t.h) for t in tables))
    decoded = sum((p['decoded_instructions'] for p in protos))
    return {'status': 'semantic_cfg_partial', 'recovery_complete': False, 'prototypes': protos, 'closure_bindings': bindings, 'discovery_errors': errors, 'decoded_instructions': decoded, 'attempted_instructions': sum((p['total_instructions'] for p in protos)), 'total_serialized_instructions': total, 'discovered_prototypes': len(protos), 'serialized_instruction_tables': len(tables), 'host_api_calls_executed': 0, 'limitations': ['No full-source claim: closure bindings and persistent frame effects are not generally lifted.', 'Instruction replay is a bounded specialization, not an equivalence proof.', 'Encrypted/mutating children may require context not available to an isolated instruction.', 'Register/top/vararg-frame layouts are inferred structurally; all blockers remain explicit.']}

def render_cfg(cfg):
    lines = ['EXPERIMENTAL SEMANTIC CFG - NOT EXECUTABLE RECOVERED SOURCE', '']

    def flow(node, indent='  '):
        lines.extend((indent + statement for statement in node.get('statements', [])))
        if node['kind'] == 'branch':
            lines.append(indent + 'if ' + node['condition'] + ' then')
            flow(node['yes'], indent + '  ')
            lines.append(indent + 'else')
            flow(node['no'], indent + '  ')
            lines.append(indent + 'end')
            return
        if node['kind'] == 'next':
            lines.append(indent + '-> PC ' + str(node['target']))
        elif node['kind'] == 'error':
            lines.append(indent + 'error(' + ', '.join(node['arguments']) + ')')
        else:
            lines.append(indent + 'return ' + ', '.join(node['values']))
    for proto in cfg.get('prototypes', []):
        lines.append('PROTOTYPE ' + str(proto['id']) + ' (' + proto['name'] + ')')
        normalized = proto.get('normalization', [])
        if normalized:
            lines.append('CONSTANT DECODING STUBS: ' + str(len(normalized)) + '; dominance checks passed: ' + str(sum((bool(r.get('dominance_verified')) for r in normalized))) + '; see JSON provenance')
        for row in proto['instructions']:
            lines.append('PC ' + str(row['pc']))
            if 'flow' in row:
                flow(row['flow'])
            else:
                lines.append('  BLOCKED: ' + row['blocked_by'])
        lines.append('')
    for err in cfg.get('discovery_errors', []):
        lines.append('UNDISCOVERED ' + err['name'] + ': ' + err['blocked_by'])
    return '\n'.join(lines) + '\n'
