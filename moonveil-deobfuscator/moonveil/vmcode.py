from builtins import ValueError as valueerror
from collections import deque
from .luatext import escaped
from .luanumber import fmtnum
from .luafront import valid, keywords
from .v2structure import structure, structureerror
from .ircheck import validate, register_fields


arithmetic = {'ADD': '+', 'SUB': '-', 'MUL': '*', 'DIV': '/', 'MOD': '%', 'POW': '^'}
comparisons = {'JUMPIFEQ': '==', 'JUMPIFNOTEQ': '~=', 'JUMPIFLT': '<', 'JUMPIFNOTLT': '<', 'JUMPIFLE': '<=', 'JUMPIFNOTLE': '<='}


class codeerror(valueerror):
    pass


def literal(value):
    if value is None:
        return 'nil'
    if type(value) is bool:
        return 'true' if value else 'false'
    if isinstance(value, str):
        return escaped(value.encode('latin-1'))
    if type(value) in (int, float):
        return fmtnum(value)
    raise codeerror('unsupported IR constant')


def global_name(key):
    if isinstance(key, str) and key.isascii() and key.isidentifier() and key not in keywords:
        return key
    return access('(getfenv and getfenv() or _ENV)', key)


def access(base, key):
    return '(' + base + ')[' + literal(key) + ']'


class compiler:
    def __init__(self):
        self.statistics = dict(functions=0, gotos=0, instructions=0)
        self.serial = 0
        self.active = set()

    def function(self, proto, captures=(), chunk=False, depth=0):
        if depth > 100 or id(proto) in self.active:
            raise codeerror('source prototype depth or cycle')
        self.active.add(id(proto))
        try:
            return self.build(proto, captures, chunk, depth)
        finally:
            self.active.remove(id(proto))

    def build(self, proto, captures, chunk, depth):
        self.serial += 1
        serial = self.serial
        prefix = 'p' + str(serial) + '_'
        code = proto['code']
        if len(code) > 10000:
            raise codeerror('function instruction limit')
        self.statistics['functions'] += 1
        self.statistics['instructions'] += len(code)
        if not code:
            return '' if chunk else 'function(...) end'
        rows = {row['pc']: row for row in code}
        if len(rows) != len(code):
            raise codeerror('duplicate instruction addresses')
        pcs = sorted(rows)
        end = pcs[-1] + 1
        next_pc = {pc: pcs[index + 1] if index + 1 < len(pcs) else end for index, pc in enumerate(pcs)}
        cells = {index for row in code if row['op'] == 'CLOSURE' for mode, index in row['caps'] if mode == 1}
        def variable(index):
            if type(index) is not int or not 0 <= index < proto['nslots']:
                raise codeerror('register outside source frame')
            return prefix + 'r' + str(index)
        def cell(index):
            variable(index)
            return prefix + 'c' + str(index)
        def reg(index):
            return cell(index) + '[1]' if index in cells else variable(index)
        def up(index):
            if type(index) is not int or index < 0 or index >= proto['nups']:
                raise codeerror('upvalue outside source frame')
            return captures[index] if index < len(captures) else 'u' + str(index)
        def packet(pc):
            return prefix + 'values' + str(pc)
        def successors(row):
            operation = row['op']
            if operation == 'RETURN':
                return []
            if operation in ('JUMP', 'FORGPREP', 'LOADB'):
                return [row['target']] if 'target' in row else [next_pc[row['pc']]]
            if operation.startswith('JUMP') or operation in ('FORNPREP', 'FORNLOOP', 'FORGLOOP'):
                return [row['target'], next_pc[row['pc']]]
            return [next_pc[row['pc']]]
        def use_def(row):
            operation = row['op']
            reads = {row[role] for role in register_fields.get(operation, ()) if role in row}
            writes = set()
            non_destinations = {'RETURN', 'SETUPVAL', 'CLOSEUPVALS', 'JUMP', 'JUMPIF', 'JUMPIFNOT', 'JUMPIFEQ', 'JUMPIFNOTEQ', 'JUMPIFLT', 'JUMPIFNOTLT', 'JUMPIFLE', 'JUMPIFNOTLE', 'JUMPEQK', 'JUMPEQB', 'JUMPNIL', 'FORNPREP', 'FORNLOOP', 'FORGPREP', 'FORGLOOP'}
            if 'a' in row and operation not in non_destinations:
                writes.add(row['a'])
                reads.discard(row['a'])
                for role in ('b', 'c', 'o', 't', 'k'):
                    if role in register_fields.get(operation, ()) and row.get(role) == row['a']:
                        reads.add(row['a'])
            if operation == 'NAMECALL':
                writes.add(row['a'] + 1)
            elif operation == 'CALL':
                reads.update(range(row['a'], proto['nslots'] if row['nargs'] < 0 else row['a'] + row['nargs'] + 1))
                writes = set(range(row['a'], proto['nslots'] if row['nres'] < 0 else row['a'] + row['nres']))
            elif operation == 'GETVARARGS':
                writes = set(range(row['a'], proto['nslots'] if row['n'] < 0 else row['a'] + row['n']))
            elif operation == 'RETURN':
                reads.update(range(row['a'], proto['nslots'] if row['n'] < 0 else row['a'] + row['n']))
            elif operation == 'CONCAT':
                reads.update(range(row['first'], row['last'] + 1))
            elif operation == 'SETLIST':
                reads.update(range(row['src'], proto['nslots'] if row['n'] < 0 else row['src'] + row['n']))
            elif operation == 'CLOSURE':
                reads.update(index for mode, index in row['caps'] if mode in (0, 1))
            elif operation == 'CLOSEUPVALS':
                reads.update(index for index in cells if index >= row['a'])
            elif operation in ('FORNPREP', 'FORGPREP', 'FORNLOOP', 'FORGLOOP'):
                reads.update(range(row['a'], row['a'] + 3))
                if operation in ('FORNLOOP', 'FORGLOOP'):
                    writes.update(range(row['a'] + 3, row['a'] + 3 + (row.get('nvars', 1))))
            return reads, writes
        usage = {pc: use_def(row) for pc, row in rows.items()}
        live = {pc: set() for pc in pcs}
        for _ in range(len(pcs) + 1):
            changed = False
            for pc in reversed(pcs):
                outgoing = set().union(*(live.get(target, set()) for target in successors(rows[pc])))
                new = usage[pc][0] | (outgoing - usage[pc][1])
                if new != live[pc]:
                    live[pc] = new
                    changed = True
            if not changed:
                break
        else:
            raise codeerror('register liveness budget')
        incoming = {pc: set() for pc in pcs}
        incoming[pcs[0]].add(None)
        queue = deque([pcs[0]])
        updates = 0
        while queue:
            pc = queue.popleft()
            row = rows[pc]
            state = {pc} if row['op'] == 'CALL' and row['nres'] == -1 or row['op'] == 'GETVARARGS' and row['n'] == -1 else incoming[pc]
            for target in successors(row):
                if target == end:
                    continue
                if target not in rows:
                    raise codeerror('instruction edge outside source graph')
                old = len(incoming[target])
                incoming[target].update(state)
                if len(incoming[target]) != old:
                    queue.append(target)
                    updates += 1
                    if updates > 100000:
                        raise codeerror('multi-return reaching definition budget')
        packet_usage = {}
        for pc, row in rows.items():
            reads, writes = map(set, usage[pc])
            dynamic_start = None
            if row['op'] == 'RETURN' and row['n'] < 0:
                dynamic_start = row['a']
                reads = set()
            elif row['op'] == 'CALL' and row['nargs'] < 0:
                dynamic_start = row['a'] + 1
                reads = {row['a']}
            elif row['op'] == 'SETLIST' and row['n'] < 0:
                dynamic_start = row['src']
                reads = {row['t']}
            if dynamic_start is not None:
                origins = incoming[pc]
                if len(origins) == 1 and None not in origins:
                    base = rows[next(iter(origins))]['a']
                    reads.update(range(dynamic_start, base))
                else:
                    reads.update(range(dynamic_start, proto['nslots']))
            if row['op'] == 'CALL' and row['nres'] < 0 or row['op'] == 'GETVARARGS' and row['n'] < 0:
                writes = set()
            packet_usage[pc] = reads, writes
        packet_live = {pc: set() for pc in pcs}
        for _ in range(len(pcs) + 1):
            changed = False
            for pc in reversed(pcs):
                outgoing = set().union(*(packet_live.get(target, set()) for target in successors(rows[pc])))
                new = packet_usage[pc][0] | (outgoing - packet_usage[pc][1])
                if new != packet_live[pc]:
                    packet_live[pc] = new
                    changed = True
            if not changed:
                break
        else:
            raise codeerror('packet liveness budget')
        def expanding(pc, start):
            origins = incoming[pc]
            if len(origins) != 1 or None in origins:
                raise codeerror('dynamic return range lacks unique producer')
            origin = next(iter(origins))
            base = rows[origin]['a']
            if origin >= pc:
                raise codeerror('dynamic return producer is not a prior instruction')
            if start > base:
                raise codeerror('dynamic return starts inside an expansion')
            for position in pcs:
                if origin < position < pc:
                    statement = rows[position]
                    if statement.get('a', -1) >= base and statement['op'] not in ('JUMP', 'RETURN', 'CLOSEUPVALS'):
                        raise codeerror('dynamic return expansion overwritten')
            fixed = [reg(index) for index in range(start, base)]
            fixed.append('table.unpack(' + packet(origin) + ',1,' + packet(origin) + '.n)')
            return ','.join(fixed)
        graph = {end: dict(kind='return', terminal='', statements=[])}
        loops = {}
        for pc in pcs:
            row = rows[pc]
            operation = row['op']
            following = next_pc[pc]
            statements = []
            node = dict(kind='next', target=following, statements=statements)
            graph[pc] = node
            def assign(index, expression):
                statements.append(reg(index) + ' = ' + expression)
            if operation == 'NOP':
                pass
            elif operation == 'MOVE':
                assign(row['a'], reg(row['b']))
            elif operation in ('LOADK', 'LOADN', 'LOADB', 'LOADNIL'):
                value = row.get('k') if operation == 'LOADK' else row.get('value')
                assign(row['a'], literal(value))
                if operation == 'LOADB':
                    node['target'] = row['target']
            elif operation == 'GETUPVAL':
                assign(row['a'], up(row['u']) + '[1]')
            elif operation == 'SETUPVAL':
                statements.append(up(row['u']) + '[1] = ' + reg(row['a']))
            elif operation == 'GETIMPORT':
                path = row['path']
                if not path or not all(isinstance(key, str) for key in path):
                    raise codeerror('non-string global import path')
                expression = global_name(path[0])
                for key in path[1:]:
                    expression = access(expression, key)
                assign(row['a'], expression)
            elif operation == 'SETGLOBAL':
                statements.append(global_name(row['k']) + ' = ' + reg(row['v']))
            elif operation in ('GETFIELD', 'GETTABLE', 'GETTABLEN'):
                key = reg(row['k']) if operation == 'GETTABLE' else literal(row['k'] if operation == 'GETFIELD' else row['n'])
                assign(row['a'], reg(row['t']) + '[' + key + ']')
            elif operation in ('SETFIELD', 'SETTABLE', 'SETTABLEN'):
                key = reg(row['k']) if operation == 'SETTABLE' else literal(row['k'] if operation == 'SETFIELD' else row['n'])
                statements.append(reg(row['t']) + '[' + key + '] = ' + reg(row['v']))
            elif operation == 'NAMECALL':
                statements.append(reg(row['a'] + 1) + ' = ' + reg(row['o']))
                assign(row['a'], reg(row['a'] + 1) + '[' + literal(row['k']) + ']')
            elif operation in arithmetic or operation.endswith('K') and operation[:-1] in arithmetic or operation == 'SUBRK':
                base = operation[:-1] if operation.endswith('K') else operation
                symbol = '-' if operation == 'SUBRK' else arithmetic[base]
                left = literal(row['k']) if operation == 'SUBRK' else reg(row['b'])
                right = reg(row['b']) if operation == 'SUBRK' else literal(row['k']) if operation.endswith('K') else reg(row['c'])
                assign(row['a'], left + ' ' + symbol + ' ' + right)
            elif operation in ('NOT', 'LEN'):
                assign(row['a'], ('not ' if operation == 'NOT' else '#') + reg(row['b']))
            elif operation == 'ORK':
                assign(row['a'], reg(row['b']) + ' or ' + literal(row['k']))
            elif operation == 'CONCAT':
                assign(row['a'], ' .. '.join(reg(index) for index in range(row['first'], row['last'] + 1)))
            elif operation == 'NEWTABLE':
                assign(row['a'], '{}')
            elif operation in ('CALL', 'GETVARARGS'):
                start = row['a']
                count = row['nres'] if operation == 'CALL' else row['n']
                if operation == 'GETVARARGS':
                    expression = '...'
                else:
                    args = expanding(pc, start + 1) if row['nargs'] == -1 else ','.join(reg(index) for index in range(start + 1, start + 1 + row['nargs']))
                    expression = reg(start) + '(' + args + ')'
                if count == -1:
                    statements.append(packet(pc) + ' = table.pack(' + expression + ')')
                    needed = cells | set().union(*(packet_live.get(target, set()) for target in successors(row)))
                    for index in sorted(needed & set(range(start, proto['nslots']))):
                        offset = str(index - start + 1)
                        statements.append('if ' + packet(pc) + '.n >= ' + offset + ' then ' + reg(index) + ' = ' + packet(pc) + '[' + offset + '] end')
                elif count > 0:
                    statements.append(','.join(reg(index) for index in range(start, start + count)) + ' = ' + expression)
                elif operation == 'CALL':
                    statements.append(expression)
            elif operation == 'RETURN':
                values = expanding(pc, row['a']) if row['n'] == -1 else ','.join(reg(index) for index in range(row['a'], row['a'] + row['n']))
                node.update(kind='return', terminal='return' + (' ' + values if values else ''))
                node.pop('target', None)
            elif operation == 'SETLIST':
                if row['n'] < 0:
                    expression = expanding(pc, row['src'])
                    temp = prefix + 'list' + str(pc)
                    statements.extend(['local ' + temp + ' = table.pack(' + expression + ')', 'for i=1,' + temp + '.n do ' + reg(row['t']) + '[' + str(row['start']) + '+i-1] = ' + temp + '[i] end'])
                else:
                    statements.extend(reg(row['t']) + '[' + str(row['start'] + offset) + '] = ' + reg(row['src'] + offset) for offset in range(row['n']))
            elif operation == 'CLOSURE':
                child = proto['children'].get(str(row['child']))
                if child is None or child['nups'] != len(row['caps']):
                    raise codeerror('closure child/capture mismatch')
                parameters, arguments = [], []
                for index, (mode, source) in enumerate(row['caps']):
                    parameters.append(prefix + 'up' + str(pc) + '_' + str(index))
                    if mode == 0:
                        arguments.append('{' + reg(source) + '}')
                    elif mode == 1:
                        arguments.append(cell(source))
                    elif mode == 2:
                        arguments.append(up(source))
                    else:
                        raise codeerror('unknown closure capture mode')
                function = self.function(child, parameters, False, depth + 1)
                if parameters:
                    function = '(function(' + ','.join(parameters) + ') return ' + function + ' end)(' + ','.join(arguments) + ')'
                assign(row['a'], function)
            elif operation == 'CLOSEUPVALS':
                for index in sorted(cells):
                    if index >= row['a']:
                        statements.append(cell(index) + ' = {' + reg(index) + '}')
            elif operation in ('FORNPREP', 'FORGPREP'):
                latch_kind = 'FORNLOOP' if operation == 'FORNPREP' else 'FORGLOOP'
                candidates = [position for position in pcs if position > pc and rows[position]['op'] == latch_kind and rows[position]['a'] == row['a'] and (rows[position]['target'] == following if operation == 'FORNPREP' else position == row['target'])]
                if len(candidates) != 1:
                    raise codeerror('loop latch missing or ambiguous')
                latch = candidates[0]
                body = following if operation == 'FORNPREP' else rows[latch]['target']
                if not pc < body <= latch:
                    raise codeerror('loop body range invalid')
                if operation == 'FORGPREP':
                    private = set(range(row['a'], row['a'] + 3))
                    if private & cells or any(private & usage[position][1] for position in pcs if body <= position < latch):
                        raise codeerror('generic loop iterator/state/control registers can be mutated by body')
                elif row['target'] != next_pc[latch]:
                    raise codeerror('numeric loop exit differs from paired latch')
                for source in pcs:
                    if source == pc or body <= source <= latch:
                        continue
                    if any(body <= target <= latch for target in successors(rows[source])):
                        raise codeerror('external edge enters loop body')
                loops[pc] = (body, latch, next_pc[latch], row)
                node['target'] = next_pc[latch]
            elif operation in ('FORNLOOP', 'FORGLOOP'):
                node['target'] = row['target']
            elif operation == 'JUMP':
                node['target'] = row['target']
            elif operation.startswith('JUMP'):
                left = reg(row['a'])
                if operation in ('JUMPIF', 'JUMPIFNOT'):
                    condition = left if operation == 'JUMPIF' else 'not ' + left
                elif operation in ('JUMPEQK', 'JUMPNIL', 'JUMPEQB'):
                    right = 'nil' if operation == 'JUMPNIL' else literal(bool(row['k'])) if operation == 'JUMPEQB' else literal(row['k'])
                    condition = left + (' ~= ' if row['neg'] else ' == ') + right
                elif operation in comparisons:
                    condition = left + ' ' + comparisons[operation] + ' ' + reg(row['b'])
                    if operation in ('JUMPIFNOTLT', 'JUMPIFNOTLE'):
                        condition = 'not (' + condition + ')'
                else:
                    raise codeerror('unsupported conditional opcode')
                node.update(kind='branch', condition=condition, yes=row['target'], no=following)
                node.pop('target', None)
            else:
                raise codeerror('unsupported source opcode: ' + operation)
        def region(entry, lower, upper, latch=None, escape=None, active=(), continuation='continue', breaking='break'):
            local_graph = {}
            boundary_continue, boundary_break = ('continue', lower), ('break', lower)
            def translate(target):
                if target == latch:
                    return boundary_continue
                if target == escape:
                    return boundary_break
                if target != end and not lower <= target <= upper:
                    raise codeerror('loop edge escapes verified source region')
                return target
            def visit(pc):
                if pc in local_graph:
                    return
                if pc == boundary_continue or pc == boundary_break:
                    local_graph[pc] = dict(kind='return', terminal=continuation if pc == boundary_continue else breaking, statements=[])
                    return
                if pc not in graph:
                    raise codeerror('source edge missing')
                node = dict(graph[pc])
                node['statements'] = list(node['statements'])
                local_graph[pc] = node
                if pc in loops:
                    if pc in active:
                        raise codeerror('overlapping source loops')
                    body, closing, after, prep = loops[pc]
                    index = prep['a']
                    if prep['op'] == 'FORNPREP':
                        counter = reg(index + 2)
                        step = reg(index + 1)
                        limit = reg(index)
                        text = region(body, body, closing, closing, after, active + (pc,), counter + ' = ' + counter + ' + ' + step + '\ncontinue')
                        for offset in range(3):
                            value = reg(index + offset)
                            node['statements'].append("if type(" + value + ") ~= 'number' then " + value + " = tonumber(" + value + ") if " + value + " == nil then error('') end end")
                        positive = '(' + step + ' > 0)'
                        condition = '(' + positive + ' and ' + counter + ' <= ' + limit + ') or (not ' + positive + ' and ' + limit + ' <= ' + counter + ')'
                        header = 'while ' + condition + ' do'
                        initial = ''
                        suffix = ''
                    else:
                        count = rows[closing]['nvars']
                        if type(count) is not int or not 1 <= count <= 32:
                            raise codeerror('invalid generic loop result count')
                        completed = prefix + 'complete' + str(pc)
                        node['statements'].append('local ' + completed + ' = true')
                        text = region(body, body, closing, closing, after, active + (pc,), 'continue', completed + ' = false\nbreak')
                        names = [prefix + 'item' + str(pc) + '_' + str(offset) for offset in range(count)]
                        header = 'for ' + ','.join(names) + ' in ' + ','.join(reg(index + offset) for offset in range(3)) + ' do'
                        initial = ','.join(reg(index + 3 + offset) for offset in range(count)) + ' = ' + ','.join(names) + '\n' + reg(index + 2) + ' = ' + names[0] + '\n'
                        suffix = '\nif ' + completed + ' then ' + ','.join(reg(index + 3 + offset) for offset in range(count)) + ' = ' + ','.join('nil' for _ in range(count)) + ' end'
                    node['statements'].append(header + '\n' + '\n'.join('  ' + line for line in (initial + text).splitlines()) + '\nend' + suffix)
                targets = ('target',) if node['kind'] == 'next' else ('yes', 'no') if node['kind'] == 'branch' else ()
                for key in targets:
                    node[key] = translate(node[key])
                    visit(node[key])
            visit(translate(entry))
            return structure(local_graph, translate(entry), terminal_exits=True)
        body = region(pcs[0], pcs[0], end)
        declarations = [variable(index) for index in range(proto['nparams'], proto['nslots']) if index not in cells]
        declarations += [packet(pc) for pc in pcs if rows[pc]['op'] == 'CALL' and rows[pc]['nres'] == -1 or rows[pc]['op'] == 'GETVARARGS' and rows[pc]['n'] == -1]
        prelude = 'local ' + ','.join(declarations) + '\n' if declarations else ''
        for index in sorted(cells):
            prelude += 'local ' + cell(index) + ' = {' + (variable(index) if index < proto['nparams'] else '') + '}\n'
        body = prelude + body
        if chunk:
            if proto['nparams']:
                body = 'local ' + ','.join(variable(index) for index in range(proto['nparams'])) + ' = ...\n' + body
            return body
        parameters = [variable(index) for index in range(proto['nparams'])] + ['...']
        return 'function(' + ','.join(parameters) + ')\n' + '\n'.join('  ' + line for line in body.splitlines()) + '\nend'


def compile(root):
    errors = validate(root)
    if errors:
        raise codeerror('IR operand validation failed: ' + str(errors[:3]))
    instance = compiler()
    source = instance.function(root, chunk=True)
    if not valid(source):
        raise codeerror('generated source failed syntax validation')
    return source, instance.statistics
