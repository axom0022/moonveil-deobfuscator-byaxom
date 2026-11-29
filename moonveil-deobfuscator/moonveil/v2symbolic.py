from builtins import Exception as exception
from dataclasses import dataclass
import re

class symbolicstop(exception):
    pass

@dataclass(frozen=True)
class symbol:
    source: str
    result: bool = False
    returns: int | None = None

def compile_entry(it, entry, code_tables):
    from .vendor.moonveil_vm.luai import scope_type, luatable, luafunction, truthy
    from .vendor.moonveil_vm.strdec import lua
    events = []
    reads = {id(t): [] for t in code_tables}
    by_id = {id(t): t for t in code_tables}
    saved = {name: getattr(it, name) for name in ('call', 'index', 'setindex', 'stat', 'binop', 'ev')}
    table = it.g_value.get(b'table')
    structural = {table.get(k) for k in (b'pack', b'unpack', b'insert', b'move', b'create')}
    select_builtin = it.g_value.get(b'select')
    structural.add(select_builtin)

    def expression(v, active=None):
        if isinstance(v, symbol):
            if v.result:
                raise symbolicstop('symbolic call results require explicit multi-return lifting')
            return v.source
        if isinstance(v, bytes):
            return lua(v)
        if v is None:
            return 'nil'
        if isinstance(v, bool):
            return 'true' if v else 'false'
        if isinstance(v, (int, float)):
            if v != v or v in (float('inf'), float('-inf')):
                raise symbolicstop('nonfinite literal')
            return str(v)
        if isinstance(v, luatable):
            active = set() if active is None else active
            if id(v) in active:
                raise symbolicstop('cyclic application table')
            active.add(id(v))
            items = []
            if len(v.h) > 1000:
                raise symbolicstop('large application table')
            for key, value in v.h.items():
                items.append('[' + expression(key, active) + ']=' + expression(value, active))
            active.remove(id(v))
            return '{' + ','.join(items) + '}'
        raise symbolicstop('nonliteral application value: ' + type(v).__name__)

    def field(obj, key):
        if isinstance(key, bytes) and re.fullmatch(b'[A-Za-z_]\\w*', key):
            return obj + '.' + key.decode()
        return obj + '[' + expression(key) + ']'

    def index(obj, key):
        if obj is it.g_value:
            if not isinstance(key, bytes):
                raise symbolicstop('dynamic global key')
            name = key.decode('utf8')
            return symbol(name if re.fullmatch('[A-Za-z_]\\w*', name) else '_ENV[' + expression(key) + ']', returns=0 if key == b'print' else None)
        if isinstance(obj, symbol):
            return symbol(field(expression(obj), key))
        if isinstance(key, symbol):
            raise symbolicstop('symbolic table index')
        if id(obj) in reads:
            reads[id(obj)].append(key)
        return saved['index'](obj, key)

    def setindex(obj, key, value):
        if isinstance(obj, symbol):
            events.append(field(expression(obj), key) + ' = ' + expression(value))
            return
        if obj is it.g_value:
            raise symbolicstop('global environment mutation needs explicit lifting')
        if isinstance(key, symbol):
            raise symbolicstop('symbolic table write index')
        return saved['setindex'](obj, key, value)

    def call(fn, args):
        if isinstance(fn, symbol):
            if len(events) >= 1000:
                raise symbolicstop('symbolic output operation limit')
            events.append(expression(fn) + '(' + ', '.join((expression(a) for a in args)) + ')')
            if fn.returns == 0:
                return []
            return [symbol('unresolved_result_' + str(len(events)), True)]
        if fn is select_builtin and args and isinstance(args[0], symbol):
            raise symbolicstop('symbolic select index')
        if fn is select_builtin and args and (args[0] == b'#') and any((isinstance(v, symbol) and v.result for v in args[1:])):
            return [symbol('unknown_external_return_count', True)]
        if fn is table.get(b'pack') and any((isinstance(v, symbol) and v.result for v in args)):
            packed = saved['call'](fn, args)
            packed[0].set(b'n', symbol('unknown_external_return_count', True))
            return packed
        if callable(fn) and fn not in structural and any((isinstance(a, symbol) for a in args)):
            raise symbolicstop('native helper applied to symbolic application data: ' + getattr(fn, '__name__', 'native'))
        return saved['call'](fn, args)

    def binop(e, scope):
        op = e[1]
        left = it.ev(e[2], scope)
        if isinstance(left, symbol):
            raise symbolicstop('symbolic arithmetic/comparison/boolean expression')
        if op in ('and', 'or'):
            if op == 'and':
                return it.ev(e[3], scope) if truthy(left) else left
            return left if truthy(left) else it.ev(e[3], scope)
        right = it.ev(e[3], scope)
        if isinstance(right, symbol):
            raise symbolicstop('symbolic arithmetic/comparison expression')
        temp = scope_type()
        temp.v.update(left=left, right=right)
        return saved['binop'](('bin', op, ('name', 'left'), ('name', 'right')), temp)

    def ev(e, scope):
        if e[0] == 'un':
            value = it.ev(e[2], scope)
            if isinstance(value, symbol):
                raise symbolicstop('symbolic unary expression')
            temp = scope_type()
            temp.v['value'] = value
            return saved['ev'](('un', e[1], ('name', 'value')), temp)
        return saved['ev'](e, scope)

    def stat(st, scope):
        if st[0] == 'if':
            for condition, body in st[1]:
                value = it.ev(condition, scope)
                if isinstance(value, symbol):
                    raise symbolicstop('symbolic application branch requires CFG recovery')
                if truthy(value):
                    it.block(body, scope_type(scope))
                    return
            if st[2] is not None:
                it.block(st[2], scope_type(scope))
            return
        if st[0] == 'while':
            from .vendor.moonveil_vm.luai import breakex, continueex
            while True:
                value = it.ev(st[1], scope)
                if isinstance(value, symbol):
                    raise symbolicstop('symbolic loop condition')
                if not truthy(value):
                    break
                try:
                    it.block(st[2], scope_type(scope))
                except continueex:
                    continue
                except breakex:
                    break
            return
        if st[0] == 'repeat':
            from .vendor.moonveil_vm.luai import breakex, continueex
            while True:
                body_scope = scope_type(scope)
                try:
                    it.block(st[1], body_scope)
                except continueex:
                    pass
                except breakex:
                    break
                value = it.ev(st[2], body_scope)
                if isinstance(value, symbol):
                    raise symbolicstop('symbolic repeat condition')
                if truthy(value):
                    break
            return
        if st[0] == 'forin':
            raise symbolicstop('generic iteration requires explicit CFG recovery')
        return saved['stat'](st, scope)
    try:
        for name, fn in [('call', call), ('index', index), ('setindex', setindex), ('binop', binop), ('ev', ev), ('stat', stat)]:
            setattr(it, name, fn)
        result = it.call(entry, [])
        if result:
            events.append('return ' + ', '.join((expression(v) for v in result)))
        coverage = []
        for ident, visits in reads.items():
            expected = set(by_id[ident].h)
            visited = set(visits)
            coverage.append({'instructions': len(expected), 'visited': len(expected & visited), 'all_visited': expected <= visited, 'fetches': len(visits)})
        if not coverage or not all((c['all_visited'] for c in coverage)):
            raise symbolicstop('not every captured instruction was visited')
        if not events:
            raise symbolicstop('no application operations recovered')
        return {'status': 'straightline_candidate', 'source': '\n'.join(events) + '\n', 'coverage': coverage, 'application_operations': len(events), 'host_api_calls_executed': 0}
    except exception as error:
        return {'status': 'blocked', 'blocked_by': type(error).__name__ + ': ' + str(error)[:400], 'partial_application_operations': len(events), 'host_api_calls_executed': 0}
    finally:
        for name, fn in saved.items():
            setattr(it, name, fn)
