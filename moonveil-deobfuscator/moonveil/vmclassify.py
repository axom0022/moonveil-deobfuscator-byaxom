from builtins import ValueError as valueerror
from collections import Counter as counter_value
from pathlib import Path as path_value
from .luair import parse
from .luafront import unparen, parseerror
from .luaopt import tonum, walk, fold
from .vmrecognize import nodes, string_value
from .operands import infer


arithmetic = {'+': 'ADD', '-': 'SUB', '*': 'MUL', '/': 'DIV', '%': 'MOD', '^': 'POW'}


def handler_ast(text):
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped in ('next', 'exit', 'stop') or stripped.startswith('goto state '):
            lines.append('')
        else:
            lines.append(line)
    return walk(parse('\n'.join(lines)), fold)


def scalar_field(expression, instruction):
    expression = unparen(expression)
    if expression[0] == 'index' and unparen(expression[1]) == ('name', instruction):
        number = tonum(unparen(expression[2]))
        if number is not None and int(number) == number:
            return str(int(number))
    return None


def substitute(expression, aliases):
    if isinstance(expression, list):
        return [substitute(child, aliases) for child in expression]
    if not isinstance(expression, tuple):
        return expression
    if expression[0] == 'name':
        return aliases.get(expression[1], expression)
    return tuple(substitute(child, aliases) if isinstance(child, (tuple, list)) else child for child in expression)


def effects(statements):
    assignments, conditions, observations = [], [], []
    def sequence(body, aliases):
        aliases = dict(aliases)
        for statement in body:
            kind = statement[0]
            if kind in ('local', 'assign'):
                targets = [('name', name) for name in statement[1]] if kind == 'local' else statement[1]
                values = [substitute(value, aliases) for value in statement[2]]
                observations.extend(values)
                updates = {}
                for target, value in zip(targets, values):
                    if target[0] == 'name':
                        if sum(1 for _ in nodes(value)) < 200:
                            updates[target[1]] = value
                        else:
                            aliases.pop(target[1], None)
                    else:
                        assignments.append((substitute(target, aliases), value))
                aliases.update(updates)
            elif kind == 'if':
                for condition, body in statement[1]:
                    conditions.append((substitute(condition, aliases), body, statement[2]))
                    sequence(body, aliases)
                if statement[2] is not None:
                    sequence(statement[2], aliases)
                changed = {target[1] for node in nodes(statement) if node[0] == 'assign' for target in node[1] if target[0] == 'name'}
                for name in changed:
                    aliases.pop(name, None)
            elif kind in ('do', 'repeat', 'while', 'fornum', 'forin'):
                index = {'do': 1, 'repeat': 1, 'while': 2, 'fornum': 5, 'forin': 3}[kind]
                sequence(statement[index], aliases)
    sequence(statements, {})
    return assignments, conditions, observations


def bit_masks(tree, instruction):
    found = []
    for node in nodes(tree):
        if node[0] == 'call' and len(node[2]) == 2:
            field = scalar_field(node[2][0], instruction)
            mask = tonum(unparen(node[2][1]))
            if field is not None and mask is not None:
                found.append((field, int(mask)))
    return found


def stub_rules(tree, fields, instruction):
    result = {}
    for node in nodes(tree):
        if node[0] != 'if':
            continue
        for condition, body in node[1]:
            condition = unparen(condition)
            if condition[0] != 'bin' or condition[1] != '==':
                continue
            selector = scalar_field(condition[2], instruction)
            selector_value = tonum(unparen(condition[3]))
            if selector != fields['C'] or selector_value is None:
                continue
            for statement in nodes(body):
                if statement[0] != 'assign':
                    continue
                for target, value in zip(statement[1], statement[2]):
                    value = unparen(value)
                    if target[0] != 'index' or value[0] != 'table':
                        continue
                    entries = {}
                    for entry in value[1]:
                        if entry[0] == 'kv' and tonum(unparen(entry[1])) is not None:
                            entries[str(int(tonum(unparen(entry[1]))))] = entry[2]
                    if tonum(entries.get(fields['C'], ('nil',))) != 0 or fields['op'] not in entries:
                        continue
                    opcode = tonum(unparen(entries[fields['op']]))
                    if opcode is None:
                        continue
                    masks = dict(bit_masks(value, instruction))
                    result[int(selector_value)] = (int(opcode), masks.get(fields['A'], 0), masks.get(fields['B'], 0))
    return result


def classify_semantics(body, fields, proto, instruction):
    tree = handler_ast(body)
    all_nodes = list(nodes(tree))
    reads = {field for node in all_nodes if (field := scalar_field(node, instruction)) is not None}
    numbers = {value for node in all_nodes if (value := tonum(node)) is not None}
    strings = {string_value(node) for node in all_nodes if node[0] == 'str'}
    masks = bit_masks(tree, instruction)
    mask_map = dict(masks)
    metadata = {'stubs': stub_rules(tree, fields, instruction)}
    prefix = {string_value(node[2]) for node in all_nodes if node[0] == 'bin' and node[1] == '..' and string_value(node[2]) not in (None, b'')}
    if len(prefix) == 1:
        metadata['prefix'] = next(iter(prefix))
    if any(node[0] == 'bin' and node[1] == '%' and any(child[0] == 'un' and child[1] == '#' for child in nodes(node[3])) for node in all_nodes) and any(node[0] == 'bin' and node[1] == '..' for node in all_nodes):
        kind = 'DECRYPT_MULTI' if fields['kind'] in reads else 'DECRYPT_SINGLE'
        return (kind,), metadata
    numeric_indices = {str(int(tonum(unparen(node[2])))) for node in all_nodes if node[0] == 'index' and tonum(unparen(node[2])) is not None}
    if proto['nups'] in numeric_indices:
        if fields['D'] in reads:
            rule = {'type': 'D', 'd_xor': mask_map.get(fields['D'], 0), 'a_xor': mask_map.get(fields['A'], 0)}
            metadata['closure'] = rule
            return ('CLOSURE_D', rule['d_xor'], rule['a_xor']), metadata
        metadata['closure'] = {'type': 'K', 'a_xor': mask_map.get(fields['A'], 0)}
        return ('CLOSURE_K', mask_map.get(fields['A'], 0)), metadata
    for kind in ('LOADB', 'NAMECALL', 'CONCAT', 'GETUPVAL'):
        recognized = infer(body, kind)
        if recognized:
            return recognized, metadata
    if 32768 in numbers and fields['D'] in reads:
        metadata['loadn'] = (mask_map.get(fields['D'], 0), mask_map.get(fields['A'], 0))
        return ('LOADN', *metadata['loadn']), metadata
    assignments, expanded_conditions, observations = effects(tree)
    calls = [node for node in nodes(observations) if node[0] == 'call'] + [node for node in all_nodes if node[0] == 'call']
    if any(unparen(node[1])[0] == 'index' and any(child[0] == 'call' and len(child[2]) >= 3 and unparen(child[2][1])[0] == 'bin' and unparen(child[2][1])[1] == '+' for child in nodes(node[2])) for node in calls):
        metadata['call'] = [(int(field), mask) for field, mask in masks[:3]] if len(masks) >= 3 else []
        return ('CALL', metadata['call']), metadata
    if any(node[0] == 'return' for node in all_nodes):
        return ('RETURN', fields['A'], fields['B']), metadata
    if any(len(node[2]) >= 3 and unparen(node[2][0])[0] == 'index' and tonum(unparen(node[2][1])) == 1 for node in calls):
        return ('GETVARARGS', fields['A'], fields['B']), metadata
    if b'__iter' in strings:
        return ('CLOSEUPVALS', fields['A']), metadata
    if any(len(node[2]) == 2 and all(unparen(argument)[0] == 'index' and unparen(unparen(argument)[2])[0] == 'bin' for argument in node[2]) for node in calls):
        return ('FORGLOOP', fields['A'], fields['k1']), metadata
    if any(node[0] == 'bin' and node[1] == '==' and tonum(unparen(node[3])) == -1 for node in all_nodes) and any(node[0] == 'call' and len(node[2]) == 5 for node in all_nodes):
        return ('SETLIST', fields['C'], fields['A'], fields['B']), metadata
    if fields['sD'] in reads:
        if b'number' in strings:
            return ('FORNPREP', fields['A']), metadata
        if b'function' in strings:
            return ('FORGPREP', fields['A']), metadata
        if any(node[0] == 'bin' and node[1] == '>' and tonum(unparen(node[3])) == 0 for node in all_nodes) and 2 in numbers:
            return ('FORNLOOP', fields['A']), metadata
        conditions = expanded_conditions
        for condition, yes, no in conditions:
            yes_reads = {scalar_field(child, instruction) for child in nodes(yes)}
            no_reads = {scalar_field(child, instruction) for child in nodes(no or [])}
            if (fields['sD'] in yes_reads) == (fields['sD'] in no_reads):
                continue
            inverted = fields['sD'] in no_reads
            condition = unparen(condition)
            register_reads = [scalar_field(child[2], instruction) for child in nodes(condition) if child[0] == 'index' and scalar_field(child[2], instruction) is not None]
            if not register_reads:
                continue
            source = register_reads[0]
            if any(child[0] == 'nil' for child in nodes(condition)):
                return ('JUMPNIL', source), metadata
            if fields['f1'] in reads:
                return ('JUMPEQB' if b'boolean' in strings else 'JUMPEQK', source), metadata
            if fields['aux'] in reads and condition[0] == 'bin' and condition[1] in ('==', '<', '<='):
                operation = {'==': ('JUMPIFEQ', 'JUMPIFNOTEQ'), '<': ('JUMPIFLT', 'JUMPIFNOTLT'), '<=': ('JUMPIFLE', 'JUMPIFNOTLE')}[condition[1]][inverted]
                return (operation, source), metadata
            negative = condition[0] == 'un' and condition[1] == 'not'
            return ('JUMPIFNOT' if negative != inverted else 'JUMPIF', source), metadata
        if not conditions:
            return ('JUMP',), metadata
    if any(len(node[2]) == 2 and all(unparen(argument)[0] == 'index' and unparen(unparen(argument)[2])[0] == 'bin' for argument in node[2]) for node in calls):
        return ('FORGLOOP', fields['A'], fields['k1']), metadata
    register_bases = counter_value()
    for target, value in assignments:
        for expression in (target, value):
            for node in nodes(expression):
                if node[0] == 'index' and unparen(node[1])[0] == 'name' and scalar_field(node[2], instruction) in {fields['A'], fields['B'], fields['C']}:
                    register_bases[unparen(node[1])[1]] += 1
    if not register_bases:
        return ('UNKNOWN',), metadata
    registers = register_bases.most_common(1)[0][0]
    def reg(expression):
        expression = unparen(expression)
        return scalar_field(expression[2], instruction) if expression[0] == 'index' and unparen(expression[1]) == ('name', registers) else None
    def indexed(expression):
        expression = unparen(expression)
        return (unparen(expression[1]), unparen(expression[2])) if expression[0] == 'index' else None
    witnesses = []
    for target, value in assignments:
        target, value = unparen(target), unparen(value)
        destination, source = reg(target), reg(value)
        if destination:
            constant = scalar_field(value, instruction)
            if constant == fields['k1']:
                witnesses.append(('LOADK', destination))
            elif source:
                witnesses.append(('MOVE', destination, source))
            elif value[0] == 'nil':
                witnesses.append(('LOADNIL', destination))
            elif value[0] == 'un' and value[1] in ('not', '#') and reg(value[2]):
                witnesses.append(('NOT' if value[1] == 'not' else 'LEN', destination, reg(value[2])))
            elif value[0] == 'bin' and value[1] in arithmetic:
                left, right = reg(value[2]), reg(value[3])
                if left and right:
                    witnesses.append((arithmetic[value[1]], destination, left, right))
                elif left and scalar_field(value[3], instruction) == fields['k1']:
                    witnesses.append((arithmetic[value[1]] + 'K', destination, left))
                elif right and value[1] == '-' and scalar_field(value[2], instruction) == fields['k1']:
                    witnesses.append(('SUBRK', destination, right))
            elif value[0] == 'ifexp' and len(value[1]) == 1 and reg(value[1][0][0]) and reg(value[1][0][1]) == reg(value[1][0][0]) and fields['k1'] in reads:
                witnesses.append(('ORK', destination, reg(value[1][0][0])))
            elif value[0] == 'call' and len(value[2]) == 1 and scalar_field(value[2][0], instruction) == fields['aux']:
                witnesses.append(('NEWTABLE', destination))
            elif value[0] == 'index':
                base, key = indexed(value)
                table = reg(base)
                if table:
                    if reg(key):
                        witnesses.append(('GETTABLE', destination, table, reg(key)))
                    elif scalar_field(key, instruction) == fields['k1']:
                        witnesses.append(('GETFIELD', destination, table))
                    elif key[0] == 'bin' and key[1] == '+' and tonum(unparen(key[3])) == 1 and scalar_field(key[2], instruction):
                        witnesses.append(('GETTABLEN', destination, table, scalar_field(key[2], instruction)))
                elif base[0] == 'name' and scalar_field(key, instruction) == fields['k1']:
                    witnesses.append(('GETIMPORT', destination))
        elif target[0] == 'index' and source:
            base, key = indexed(target)
            table = reg(base)
            if table:
                if reg(key):
                    witnesses.append(('SETTABLE', table, reg(key), source))
                elif scalar_field(key, instruction) == fields['k1']:
                    witnesses.append(('SETFIELD', table, source))
                elif key[0] == 'bin' and key[1] == '+' and tonum(unparen(key[3])) == 1 and scalar_field(key[2], instruction):
                    witnesses.append(('SETTABLEN', table, scalar_field(key[2], instruction), source))
            elif base[0] == 'name' and scalar_field(key, instruction) == fields['k1']:
                witnesses.append(('SETGLOBAL', fields['k1'], source))
    witnesses = list(dict.fromkeys(witnesses))
    if len(witnesses) == 1:
        return witnesses[0], metadata
    if fields['k1'] in reads and fields.get('k2') in reads and fields.get('k3') in reads:
        destinations = {reg(target) for target, _ in assignments if reg(target)}
        if len(destinations) == 1:
            return ('GETIMPORT', destinations.pop()), metadata
    if any(node[0] == 'bin' and node[1] == '==' and tonum(unparen(node[3])) == -1 for node in all_nodes):
        return ('SETLIST', fields['C'], fields['A'], fields['B']), metadata
    return ('UNKNOWN',), metadata


def classify(body, fields, proto, instruction):
    inferred, metadata = classify_semantics(body, fields, proto, instruction)
    simple = {'MOVE', 'LOADNIL', 'LOADK', 'GETFIELD', 'SETFIELD', 'GETTABLE', 'SETTABLE', 'GETTABLEN', 'SETTABLEN', 'GETUPVAL', 'SETUPVAL', 'NOT', 'LEN', 'SUBRK'}
    simple.update(arithmetic.values())
    simple.update(name + 'K' for name in arithmetic.values())
    if inferred[0] in simple:
        tree = handler_ast(body)
        def strip_stubs(statements):
            result = []
            for statement in statements:
                if statement[0] == 'if' and statement[2] is not None and metadata.get('stubs'):
                    selectors = []
                    for condition, arm in statement[1]:
                        condition = unparen(condition)
                        if condition[0] != 'bin' or condition[1] != '==' or scalar_field(condition[2], instruction) != fields['C']:
                            break
                        selector = tonum(unparen(condition[3]))
                        if selector not in metadata['stubs'] or any(node[0] in ('callstat', 'mcall', 'return', 'while', 'repeat', 'fornum', 'forin') for node in nodes(arm)):
                            break
                        indexed, _, _ = effects(arm)
                        if len(indexed) != 1 or unparen(indexed[0][1])[0] != 'table':
                            break
                        selectors.append(selector)
                    if len(selectors) == len(statement[1]):
                        result.extend(strip_stubs(statement[2]))
                        continue
                result.append(statement)
            return result
        tree = strip_stubs(tree)
        if any(node[0] in ('if', 'while', 'repeat', 'fornum', 'forin', 'call', 'mcall', 'callstat', 'return') for node in nodes(tree)):
            return ('UNKNOWN',), metadata
        assignments, _, _ = effects(tree)
        if len(assignments) != 1:
            return ('UNKNOWN',), metadata
    return inferred, metadata


def build_classifier(path, fields, proto):
    text = path_value(path).read_text(encoding='latin-1')
    instruction = None
    for line in text.splitlines():
        if line.startswith('instruction variable: '):
            instruction = line.split(': ', 1)[1].strip()
            break
    result = dict(prefix=b'', prefix_inferred=False, stubs={}, pre_decrypt_single=set(), pre_decrypt_multi=set(), closure_ops=set(), closure_rules={}, loadn_rules={}, call_rules={}, op_map={})
    prefixes = set()
    for block in text.split('=== opcodes ')[1:]:
        header, _, body = block.partition('\n')
        opcodes = [int(value) for value in header.split(',') if value.strip().isdigit()]
        try:
            inferred, metadata = classify(body, fields, proto, instruction) if instruction else (('UNKNOWN',), {})
        except (valueerror, parseerror):
            inferred, metadata = ('UNKNOWN',), {}
        if 'prefix' in metadata:
            prefixes.add(metadata['prefix'])
        for opcode in opcodes:
            if opcode in result['op_map'] and result['op_map'][opcode] != inferred:
                raise valueerror('conflicting opcode handler groups')
            result['op_map'][opcode] = inferred
            for name, key in (('stubs', 'stubs'), ('closure_rules', 'closure'), ('loadn_rules', 'loadn'), ('call_rules', 'call')):
                if metadata.get(key):
                    result[name][opcode] = metadata[key]
            if inferred[0].startswith('CLOSURE'):
                result['closure_ops'].add(opcode)
            if inferred[0] in ('DECRYPT_SINGLE', 'DECRYPT_MULTI'):
                result['pre_decrypt_single' if inferred[0] == 'DECRYPT_SINGLE' else 'pre_decrypt_multi'].add(opcode)
    if len(prefixes) == 1:
        result.update(prefix=prefixes.pop(), prefix_inferred=True)
    return result
