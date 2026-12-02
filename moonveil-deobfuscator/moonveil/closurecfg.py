from dataclasses import dataclass
from copy import deepcopy
import re, struct
from .v2cfg import stepper_type, registers_type, expr_type, unsupported, snapshot, literal
from .luaruntime import luatable, luafunction, scope_type
from .luair import parse
from .luaemit import b_fn, e_fn

def vector(function):
    matches = []
    for value in function.sc.v.values():
        if type(value) is not luatable or value.mt is not None or (not value.h):
            continue
        if len(value.h) > 128 or set(value.h) != set(range(1, len(value.h) + 1)):
            continue
        cells = []
        for n, cell in value.h.items():
            if not isinstance(cell, luatable) or cell.mt is not None or len(cell.h) not in (2, 3):
                break
            options = []
            for ik, index in cell.h.items():
                if type(index) is not int or not 0 <= index <= 1000:
                    continue
                for lk, link in cell.h.items():
                    if isinstance(link, luatable) and (link is cell or isinstance(link, registers_type)) and (link is not cell or index in cell.h or (len(cell.h) == 2 and index not in (ik, lk))):
                        options.append((ik, lk))
            if len(options) != 1:
                break
            cells.append((n, cell, *options[0]))
        else:
            if len({(ik, lk) for n, c, ik, lk in cells}) == 1:
                matches.append(cells)
    if len(matches) > 1:
        raise unsupported('capture vector is ambiguous')
    return matches[0] if matches else []

class cell_type(luatable):

    def __init__(self, kind, index):
        super().__init__()
        self.kind = kind
        self.index = index

class registry(luatable):
    pass

@dataclass(eq=False, frozen=True)
class argument_type:
    number: int

def frames_equal(left, right, skip_left, skip_right, seen=None):
    if id(left) in skip_left or id(right) in skip_right:
        return id(left) in skip_left and id(right) in skip_right and (skip_left[id(left)] == skip_right[id(right)])
    if type(left) is not type(right):
        return False
    if type(left) in (luatable, luafunction, scope_type, list):
        seen = ({}, {}) if seen is None else seen
        forward, reverse = seen
        a, b = id(left), id(right)
        if a in forward or b in reverse:
            return forward.get(a) == b and reverse.get(b) == a
        forward[a] = b
        reverse[b] = a
    if left is right:
        return True
    if type(left) is float:
        return struct.pack('>d', left) == struct.pack('>d', right)
    if type(left) in (bytes, bool, int, float, type(None)):
        return left == right
    if type(left) is luatable:
        return set(left.h) == set(right.h) and frames_equal(left.mt, right.mt, skip_left, skip_right, seen) and all((frames_equal(left.h[k], right.h[k], skip_left, skip_right, seen) for k in left.h))
    if type(left) is list:
        return len(left) == len(right) and all(frames_equal(a, b, skip_left, skip_right, seen) for a, b in zip(left, right))
    if type(left) is scope_type:
        return set(left.v) == set(right.v) and frames_equal(left.p, right.p, skip_left, skip_right, seen) and all(frames_equal(left.v[k], right.v[k], skip_left, skip_right, seen) for k in left.v)
    if type(left) is luafunction:
        return left.body is right.body and left.ps == right.ps and left.va == right.va and left.interp is right.interp and frames_equal(left.sc, right.sc, skip_left, skip_right, seen)
    return False

def signature(it, function, tables, baseline):
    samples = []
    for size in (65, 66):
        snap = snapshot(it, function, tables, arguments=[argument_type(n) for n in range(1, size + 1)])
        if snap['code'] is not baseline['code'] or snap['function'].body is not baseline['function'].body or snap['function'].ps != baseline['function'].ps or snap['function'].va != baseline['function'].va:
            raise unsupported('argument-dependent instruction image or dispatcher closure')
        regs = snap['registers']
        mapping = {}
        for k, v in regs.h.items():
            if type(k) is not int or not 0 <= k <= 1000 or (not isinstance(v, argument_type)):
                raise unsupported('non-parameter entry register initialization')
            mapping[k] = v.number
        count = len(mapping)
        if count >= 65 or set(mapping.values()) != set(range(1, count + 1)):
            raise unsupported('noncontiguous or excessive fixed parameters')
        candidates = []
        for value in snap['scope'].v.values():
            if type(value) is not luatable or value.mt is not None or len(value.h) != 2:
                continue
            for k, array in value.h.items():
                if type(array) is not luatable or array.mt is not None:
                    continue
                rest = [v for a, v in value.h.items() if a != k]
                if rest != [size - count] or set(array.h) != set(range(1, size - count + 1)):
                    continue
                if all((isinstance(array.get(n), argument_type) and array.get(n).number == count + n for n in range(1, size - count + 1))):
                    candidates.append(value)
        if len(candidates) != 1:
            raise unsupported('vararg entry frame is not structurally unique')
        samples.append((snap, mapping, candidates[0]))
    (a, ma, va), (b, mb, vb) = samples
    if ma != mb or set(a['scope'].v) != set(b['scope'].v):
        raise unsupported('argument-dependent fixed frame')
    if any((not frames_equal(a['scope'].v[k], b['scope'].v[k], {id(a['registers']): 'registers', id(va): 'varargs'}, {id(b['registers']): 'registers', id(vb): 'varargs'}) for k in a['scope'].v)):
        raise unsupported('argument-dependent initializer state outside the vararg frame')
    if not frames_equal(a['function'], b['function'], {id(a['registers']): 'registers', id(va): 'varargs'}, {id(b['registers']): 'registers', id(vb): 'varargs'}):
        raise unsupported('argument-dependent dispatcher capture state')
    keys = [k for k, v in a['scope'].v.items() if v is va]
    if len(keys) != 1 or set(baseline['scope'].v) != set(a['scope'].v):
        raise unsupported('zero-argument frame layout mismatch')
    empty = baseline['scope'].v[keys[0]]
    if type(empty) is not luatable or empty.mt is not None or len(empty.h) != 2:
        raise unsupported('zero-argument tail frame is not empty')
    arrays = [v for v in empty.h.values() if type(v) is luatable and v.mt is None and (not v.h)]
    zeros = [v for v in empty.h.values() if type(v) is int and v == 0]
    if len(arrays) != 1 or len(zeros) != 1:
        raise unsupported('zero-argument tail frame is not empty')
    if any((not frames_equal(baseline['scope'].v[k], a['scope'].v[k], {id(baseline['registers']): 'registers', id(empty): 'varargs'}, {id(a['registers']): 'registers', id(va): 'varargs'}) for k in a['scope'].v)):
        raise unsupported('zero/nonzero argument-dependent initializer state')
    if baseline['registers'].h:
        raise unsupported('nonempty zero-argument register initializer')
    if not frames_equal(baseline['function'], a['function'], {id(baseline['registers']): 'registers', id(empty): 'varargs'}, {id(a['registers']): 'registers', id(va): 'varargs'}):
        raise unsupported('zero/nonzero-argument dispatcher capture mismatch')
    return {str(k): v for k, v in ma.items()}

def flow_nodes(flow):
    yield flow
    if flow['kind'] == 'branch':
        yield from flow_nodes(flow['yes'])
        yield from flow_nodes(flow['no'])

class closurestepper(stepper_type):

    def __init__(self, it, snap, tables, *, context, **kwargs):
        super().__init__(it, snap, tables, **kwargs)
        self.context = context
        self.capture_vector = vector(snap['function'])
        self.upvalues = None
        self.capture_slots = context['slots'].get(id(snap['code']), set())
        self.capture_layout = context.get('layout')
        self.closed_slots = []
        weak = []
        seen = set()

        def visit(value, depth=0):
            if type(value) is not luatable or id(value) in seen or depth > 2:
                return
            seen.add(id(value))
            if value.mt is not None and set(value.mt.h) == {b'__mode'} and (value.mt.get(b'__mode') in (b'v', b'vs')) and (not value.h):
                weak.append(value)
            for child in value.h.values():
                visit(child, depth + 1)
        for value in snap['scope'].v.values():
            visit(value)
        self.registry = weak[0] if len(weak) == 1 else None
        if self.capture_slots and (self.registry is None or self.capture_layout is None):
            raise unsupported('open-capture registry is not structurally unique')
        context['snapshots'][id(snap['code'])] = snap
        context['capture_counts'][id(snap['code'])] = len(self.capture_vector)

    def clone(self, value, memo):
        if id(value) in memo:
            return memo[id(value)]
        if self.capture_slots and value is self.registry:
            copied = registry()
            copied.mt = value.mt
            memo[id(value)] = copied
            ik, lk = self.capture_layout
            for n in sorted(self.capture_slots):
                cell = cell_type('register', n)
                cell.set(ik, n)
                cell.set(lk, memo[id(self.snap['registers'])])
                copied.set(n, cell)
            return copied
        return super().clone(value, memo)

    def index(self, obj, key):
        for n, cell, ik, lk in self.capture_vector:
            if obj is cell:
                if key == ik:
                    return n
                if key == lk:
                    return registers_type('U')
        return super().index(obj, key)

    def setindex(self, obj, key, value):
        if isinstance(obj, cell_type) and value is obj:
            if obj.kind != 'register' or self.capture_layout is None or key != self.capture_layout[1]:
                raise unsupported('unsupported capture link mutation')
            self.events.append('__close(' + str(obj.index) + ')')
            self.closed_slots.append(obj.index)
        return super().setindex(obj, key, value)

    def application(self, value):
        if isinstance(value, (cell_type, registry)):
            raise unsupported('internal capture storage escapes')
        return super().application(value)

    def call(self, fn, args):
        if self.builtins.get(id(fn)) == 'pairs' and len(args) == 1 and isinstance(args[0], registry):
            keys = list(args[0].h)
            state = args[0]

            def advance(table, key):
                if table is not state:
                    raise unsupported('capture iterator state changed')
                if set(table.h) - set(keys):
                    raise unsupported('capture registry grows during closing')
                start = 0 if key is None else keys.index(key) + 1
                for k in keys[start:]:
                    if k in table.h:
                        return [k, table.get(k)]
                return [None]
            return [advance, state, None]
        return super().call(fn, args)

    def describe(self, fn):
        cells = vector(fn)
        result = []
        aliases = {}
        for text in self.events:
            match = re.fullmatch('local (_t\\d+) = (R\\[\\d+\\]|U\\[\\d+\\])', text)
            if match:
                aliases[match[1]] = match[2]
        for n, cell, ik, lk in cells:
            self.context['layouts'].add((ik, lk))
            source = next((k for k, c, a, b in self.capture_vector if c is cell), None)
            if source is not None:
                result.append({'kind': 'capture', 'index': source})
                continue
            if isinstance(cell, cell_type):
                result.append({'kind': cell.kind, 'index': cell.index})
                continue
            link = cell.get(lk)
            index = cell.get(ik)
            if isinstance(link, registers_type) and link.name in ('R', 'U'):
                result.append({'kind': 'register' if link.name == 'R' else 'capture', 'index': index})
            elif link is cell:
                value = cell.get(index)
                if isinstance(value, expr_type) and value.text in aliases:
                    expression = aliases[value.text]
                elif type(value) in (bytes, bool, int, float, type(None)):
                    expression = literal(value)
                else:
                    raise unsupported('closed capture origin is not a scalar or direct frame read')
                result.append({'kind': 'value', 'expression': expression})
            else:
                raise unsupported('unidentified capture storage')
        return result

    def run(self, pc, *args, **kwargs):
        self.closures = []
        self.closed_slots = []
        result = super().run(pc, *args, **kwargs)
        result['captures'] = {name: self.describe(fn) for name, fn in self.closures}
        result['closed_registers'] = list(self.closed_slots)
        return result

def recover(it, entry, tables):
    from .v2cfg import recover_cfg
    context = {'slots': {}, 'layout': None, 'layouts': set(), 'snapshots': {}, 'capture_counts': {}}

    def stepper(*args, **kwargs):
        return closurestepper(*args, context=context, **kwargs)
    first = recover_cfg(it, entry, tables, stepper_factory=stepper)
    if first['discovery_errors']:
        raise unsupported('capture discovery errors')
    if any(not r.get('dominance_verified') for p in first['prototypes'] for r in p.get('normalization', [])):
        raise unsupported('capture lifting requires verified normalization dominance')
    normalized = {p['_code_identity']: p.get('normalization', []) for p in first['prototypes']}
    if len(context['layouts']) != 1:
        raise unsupported('capture-cell layout is not unique')
    context['layout'] = next(iter(context['layouts']))
    for proto in first['prototypes']:
        codeid = proto['_code_identity']
        slots = set()
        for row in proto['instructions']:
            if 'flow' not in row:
                continue
            for node in flow_nodes(row['flow']):
                for captures in node.get('captures', {}).values():
                    slots.update((v['index'] for v in captures if v['kind'] == 'register'))
        context['slots'][codeid] = slots
    snapshots = dict(context['snapshots'])
    parameters = {key: signature(it, snap['entry_function'], tables, snap) for key, snap in snapshots.items()}
    result = recover_cfg(it, entry, tables, stepper_factory=stepper)
    if result['discovery_errors']:
        raise unsupported('capture-aware prototype discovery errors')
    if set(context['snapshots']) != set(snapshots):
        raise unsupported('capture-aware prototype set changed')
    for proto in result['prototypes']:
        key = proto.pop('_code_identity')
        if proto.get('normalization', []) != normalized[key] or any(not r.get('dominance_verified') for r in proto.get('normalization', [])):
            raise unsupported('capture-aware normalization is not reproducible')
        proto['capture_count'] = context['capture_counts'][key]
        proto['capture_registers'] = sorted(context['slots'][key])
        proto['parameter_registers'] = parameters[key]
    result['lexical_capture_lifting'] = {'passes': 2, 'frame_argument_probes': [65, 66], 'capture_layout_structural': True, 'shared_cells': True, 'explicit_close_detachment': True, 'limitations': ['Capture cells use ordinary Lua tables; debug/frame/memory-allocation reflection and mutable builtins are not modeled.', 'Argument frame inference is bounded differential evidence, not native equivalence proof.']}
    return result

def emit(cfg):
    from .v2source import emit as emit_single
    if cfg.get('discovery_errors') or not cfg.get('lexical_capture_lifting'):
        raise unsupported('unverified lexical capture CFG')
    protos = cfg['prototypes']
    bindings = {b['name']: b['prototype'] for b in cfg['closure_bindings']}
    if len(bindings) != len(cfg['closure_bindings']):
        raise unsupported('ambiguous closure bindings')
    if not protos or protos[0]['id'] != 0 or protos[0]['capture_count']:
        raise unsupported('root captures need bootstrap binding')
    ids = {p['id'] for p in protos}
    counts = {p['id']: p['capture_count'] for p in protos}
    parts = []
    roottext = None
    for original in protos:
        proto = deepcopy(original)
        ident = proto['id']
        slots = set(proto['capture_registers'])
        if any((type(k) is not int or not 0 <= k <= 1000 for k in slots)):
            raise unsupported('capture register bound')

        def rewrite(n):
            if isinstance(n, tuple):
                if n and n[0] == 'call':
                    concat = ('index', ('name', 'table'), ('str', "'concat'"))
                    args = n[2]
                    offset = 1 if n[1] == ('name', 'pcall') and args and (args[0] == concat) else 0
                    if (n[1] == concat or offset) and len(args) == offset + 4 and (args[offset] == ('name', 'R')) and all((v[0] == 'num' for v in args[-2:])):
                        first, last = [int(v[1]) for v in args[-2:]]
                        if not 0 <= first <= last <= 1000:
                            raise unsupported('fixed register concat bounds')
                        args = list(args)
                        args[offset] = ('table', [('kv', ('num', str(k)), ('index', ('name', 'R'), ('num', str(k)))) for k in range(first, last + 1)])
                        n = ('call', n[1], args)
                if n and n[0] == 'index' and (n[1] in (('name', 'R'), ('name', 'U'))) and (n[2][0] == 'num'):
                    k = int(n[2][1])
                    if n[1][1] == 'U':
                        if not 1 <= k <= proto['capture_count']:
                            raise unsupported('unbound capture index')
                        return ('index', ('name', 'up' + str(k)), ('num', '1'))
                    if k in slots:
                        return ('index', ('name', 'cell' + str(k)), ('num', '1'))
                if n and n[0] == 'name' and n[1].startswith('closure_'):
                    return ('name', 'made' + n[1][8:])
                return tuple((rewrite(v) for v in n))
            if isinstance(n, list):
                return [rewrite(v) for v in n]
            return n

        def expression(s):
            return e_fn(rewrite(parse('return ' + s)[0][1][0]))
        for row in proto['instructions']:
            if 'flow' not in row:
                continue
            for node in flow_nodes(row['flow']):
                out = []
                used = set()
                closes = []
                for position, text in enumerate(node['statements']):
                    match = re.fullmatch('-- (closure_\\d+_\\d+) requires child prototype and capture lifting', text)
                    close = re.fullmatch('__close\\((\\d+)\\)', text)
                    if match:
                        name = match[1]
                        used.add(name)
                        captures = node.get('captures', {}).get(name)
                        child = bindings.get(str(ident) + '.' + name)
                        if child not in ids or captures is None or len(captures) != counts[child]:
                            raise unsupported('incomplete lexical capture binding')
                        args = []
                        for capture in captures:
                            kind = capture['kind']
                            if kind == 'register':
                                if capture['index'] not in slots:
                                    raise unsupported('undiscovered open capture')
                                args.append('cell' + str(capture['index']))
                            elif kind == 'capture':
                                if not 1 <= capture['index'] <= proto['capture_count']:
                                    raise unsupported('unknown forwarded capture')
                                args.append('up' + str(capture['index']))
                            elif kind == 'value':
                                raw = capture['expression']
                                tail = node['statements'][position + 1:]
                                source = parse('return ' + raw)[0][1][0]
                                from .sourcecleanup import walk
                                if any((n and n[0] == 'assign' and (source in n[1]) for s in tail for n in walk(parse(s)))):
                                    raise unsupported('closed capture changes between factory and snapshot')
                                if any((n and n[0] in ('call', 'mcall') for s in tail for n in walk(parse(s)))):
                                    raise unsupported('application effect before closed capture snapshot')
                                args.append('{' + expression(raw) + '}')
                            else:
                                raise unsupported('unknown capture binding kind')
                        out.append('local made' + name[8:] + ' = maker' + str(child) + '(' + ', '.join(args) + ')')
                    elif close:
                        k = int(close[1])
                        closes.append(k)
                        if k not in slots:
                            raise unsupported('close of an unknown capture register')
                        out.append('cell' + str(k) + ' = {cell' + str(k) + '[1]}')
                    else:
                        out.append(b_fn(rewrite(parse(text))).strip())
                if used != set(node.get('captures', {})) or closes != node.get('closed_registers', []):
                    raise unsupported('capture markers do not match their provenance')
                node['statements'] = out
                if 'condition' in node:
                    node['condition'] = expression(node['condition'])
                for key in ('values', 'arguments'):
                    if key in node:
                        node[key] = [expression(v) for v in node[key]]
        body = emit_single({'prototypes': [proto]})['source']
        tree = parse(body)
        header = parse('local _ENV=getfenv and getfenv()or _ENV')[0]
        if not tree or tree[0] != header:
            raise unsupported('unexpected generated environment header')
        from .sourcecleanup import walk
        bound = {x for n in walk(tree[1:]) if n and n[0] == 'local' for x in n[1]}
        bound.update(('up' + str(k) for k in range(1, proto['capture_count'] + 1)))
        bound.update(('cell' + str(k) for k in slots))
        params = {int(k): v for k, v in proto['parameter_registers'].items()}
        bound.update(('arg' + str(v) for v in params.values()))
        bound.update(('maker' + str(p['id']) for p in protos))
        if any((n == ('name', v) for n in walk(tree[1:]) for v in ('setfenv', 'getfenv', 'debug'))):
            raise unsupported('environment or frame reflection blocks lexical global projection')

        def environment(n):
            if isinstance(n, tuple):
                if n and n[0] == 'index' and (n[1] == ('name', '_ENV')) and (n[2][0] == 'str'):
                    from .luatext import decode
                    name = decode(n[2][1]).decode('ascii')
                    if not re.fullmatch('[A-Za-z_][A-Za-z_0-9]*', name) or name in bound or name in ('_ENV', 'setfenv', 'getfenv'):
                        raise unsupported('unsafe lexical global projection')
                    return ('name', name)
                if n == ('name', '_ENV'):
                    raise unsupported('generated environment table escapes')
                return tuple((environment(v) for v in n))
            if isinstance(n, list):
                return [environment(v) for v in n]
            return n
        tree = environment(tree[1:])
        initial = []
        for k in sorted(slots):
            initial += parse('local cell' + str(k) + ' = {}')
        for k, v in params.items():
            if k in slots or 'r' + str(k) in bound:
                initial += parse(('cell' + str(k) + '[1]' if k in slots else 'r' + str(k)) + ' = arg' + str(v))
        position = 1 if tree and tree[0][0] == 'local' and (not tree[0][2]) and all((re.fullmatch('r\\d+', v) for v in tree[0][1])) else 0
        tree[position:position] = initial
        body = b_fn(tree)
        if ident:
            parts.append('maker' + str(ident) + ' = function(' + ', '.join(('up' + str(k) for k in range(1, proto['capture_count'] + 1))) + ')\n return function(' + ', '.join(('arg' + str(k) for k in range(1, len(params) + 1))) + ')\n' + body + '\n end\nend')
        else:
            roottext = body
    if roottext is None:
        raise unsupported('missing root body')
    text = ('local ' + ', '.join(('maker' + str(p['id']) for p in protos if p['id'])) + '\n' if len(protos) > 1 else '') + '\n'.join(parts) + '\n' + roottext
    from .sourcecleanup import cleanup
    from .exportsource import render
    text, stats = cleanup(text, standard_globals=True)
    text, checks = render(text)
    return {'source': text, 'status': 'lexical_callback_source_candidate', 'recovery_complete': False, 'prototypes': len(protos), 'syntax_valid': True, 'readability': stats, 'limitations': ['Stable global environment and builtins, no debug/frame/allocation reflection.', 'Capture and parameter inference remain modeled, not native-equivalence proven.']}
