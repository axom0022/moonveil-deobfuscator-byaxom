from builtins import ValueError as valueerror
from bisect import bisect_left
from copy import deepcopy
import json


roles = {
    'MOVE': 'a b', 'LOADNIL': 'a', 'GETUPVAL': 'a u', 'SETUPVAL': 'a u',
    'GETTABLE': 'a t k', 'SETTABLE': 't k v', 'GETFIELD': 'a t',
    'SETFIELD': 't v', 'GETTABLEN': 'a t n', 'SETTABLEN': 't n v',
    'NAMECALL': 'a o', 'RETURN': 'a n', 'GETVARARGS': 'a n',
    'NEWTABLE': 'a', 'SETLIST': 't src n', 'CONCAT': 'a first last',
    'NOT': 'a b', 'LEN': 'a b', 'CLOSEUPVALS': 'a',
    'JUMPIF': 'a', 'JUMPIFNOT': 'a', 'FORGPREP': 'a', 'FORGLOOP': 'a nvars',
    'FORNPREP': 'a', 'FORNLOOP': 'a', 'JUMPIFEQ': 'a', 'JUMPIFNOTEQ': 'a',
    'JUMPIFLT': 'a', 'JUMPIFNOTLT': 'a', 'JUMPIFLE': 'a', 'JUMPIFNOTLE': 'a',
    'JUMPEQK': 'a', 'JUMPEQB': 'a', 'JUMPNIL': 'a', 'LOADK': 'a',
    'GETIMPORT': 'a', 'SETGLOBAL': '_ v', 'ORK': 'a b', 'SUBRK': 'a b',
    'JUMP': '', 'NOP': '',
}
for operation in ('ADD', 'SUB', 'MUL', 'DIV', 'MOD', 'POW'):
    roles[operation] = 'a b c'
    roles[operation + 'K'] = 'a b'


class imageerror(valueerror):
    pass


def s16(value):
    return ((int(value or 0) + 32768) % 65536) - 32768


def get(row, role, fields):
    return row.get(fields[role], 0) or 0


def xor_decrypt(data, key, prefix=b''):
    key = prefix + key
    if not key:
        raise imageerror('empty string decryption key')
    return bytes(value ^ key[index % len(key)] for index, value in enumerate(data))


def norm(row, proto, fld, proto_keys, profile=None):
    opcode = get(row, 'op', fld)
    result = {'pc': row['pc']}
    instruction = (profile or {}).get('op_map', {}).get(opcode, ('UNKNOWN',))
    operation = instruction[0]
    result['op'] = operation
    def read(role):
        return get(row, role, fld)
    def constant(role='k1'):
        return row.get(fld[role])
    if operation == 'UNKNOWN':
        result['raw'] = opcode
        return result
    if operation.startswith('CLOSURE'):
        rule = profile.get('closure_rules', {}).get(opcode)
        if rule is None or 'child_key' not in row:
            raise imageerror('closure instruction lacks capture evidence')
        result.update(op='CLOSURE', a=read('A') ^ rule.get('a_xor', 0), child=row['child_key'], caps=row.get('caps', []))
        return result
    if operation == 'LOADN':
        offset_mask, destination_mask = profile.get('loadn_rules', {}).get(opcode, (0, 0))
        result.update(a=read('A') ^ destination_mask, value=s16(read('D') ^ offset_mask))
        return result
    if operation == 'CALL':
        encoding = profile.get('call_rules', {}).get(opcode, [])
        if encoding and len(encoding) != 3:
            raise imageerror('invalid call operand encoding')
        values = [row.get(str(field), 0) ^ mask for field, mask in encoding] if encoding else [read(role) for role in ('A', 'B', 'C')]
        result.update(a=values[0], nargs=values[1] - 1, nres=values[2] - 1)
        return result
    if operation == 'LOADB':
        if len(instruction) != 4:
            raise imageerror('invalid boolean operand evidence')
        result.update(a=row.get(instruction[1], 0), value=row.get(instruction[2], 0) == 1, target=row['pc'] + 1 + s16(row.get(instruction[3], 0)))
        return result
    schema = roles.get(operation)
    if schema is None:
        return dict(pc=row['pc'], op='UNKNOWN', raw=opcode)
    schema = schema.split()
    if len(instruction) - 1 < len(schema):
        raise imageerror('instruction operand evidence is incomplete: ' + operation)
    for role, field in zip(schema, instruction[1:]):
        if role != '_':
            result[role] = row.get(field, 0)
    if operation in ('GETTABLEN', 'SETTABLEN'):
        result['n'] += 1
    elif operation in ('RETURN', 'GETVARARGS', 'SETLIST'):
        result['n'] -= 1
    if operation in ('LOADK', 'GETFIELD', 'SETFIELD', 'NAMECALL', 'SETGLOBAL', 'ORK', 'SUBRK') or operation.endswith('K'):
        result['k'] = constant()
    if operation == 'GETIMPORT':
        count = max(1, min(3, read('kind')))
        result['path'] = [constant(role) for role in ('k1', 'k2', 'k3')[:count]]
    if operation == 'NEWTABLE':
        result['size'] = read('aux')
    elif operation == 'SETLIST':
        result['start'] = read('aux')
    if operation.startswith('JUMP') or operation in ('FORGPREP', 'FORGLOOP', 'FORNPREP', 'FORNLOOP'):
        result['target'] = row['pc'] + 1 + read('sD')
    if operation in ('JUMPIFEQ', 'JUMPIFNOTEQ', 'JUMPIFLT', 'JUMPIFNOTLT', 'JUMPIFLE', 'JUMPIFNOTLE'):
        result['b'] = read('aux')
    if operation in ('JUMPEQK', 'JUMPEQB', 'JUMPNIL'):
        result['neg'] = bool(read('f1'))
        if operation != 'JUMPNIL':
            result['k'] = constant()
    return result


def capture_pass(raw, proto, fld, proto_keys, profile=None):
    removed = set()
    rules = (profile or {}).get('closure_rules', {})
    children = proto.get(proto_keys['children'], {})
    for index, row in enumerate(raw):
        rule = rules.get(get(row, 'op', fld))
        if rule is None:
            continue
        if index in removed:
            continue
        kind = rule.get('type')
        if kind not in ('D', 'K'):
            raise imageerror('unknown closure child encoding')
        child_index = s16(get(row, 'D', fld) ^ rule.get('d_xor', 0)) if kind == 'D' else get(row, 'k1', fld)
        key = str(child_index + 1)
        child = children.get(key)
        if not isinstance(child, dict):
            raise imageerror('closure references missing child')
        count = child.get(proto_keys['nups'])
        if type(count) is not int or not 0 <= count <= 256 or index + count >= len(raw):
            raise imageerror('closure capture span invalid')
        captures = []
        for offset in range(1, count + 1):
            position = index + offset
            if position in removed or raw[position]['pc'] != row['pc'] + offset:
                raise imageerror('closure capture rows overlap or are not contiguous')
            capture = raw[position]
            captures.append((get(capture, 'A', fld), get(capture, 'B', fld)))
            removed.add(position)
        row.update(child_key=key, caps=captures)
    return removed


def remap_targets(code, raw_end=None):
    addresses = sorted(row['pc'] for row in code)
    terminal = addresses[-1] + 1 if addresses else 0
    for row in code:
        if 'target' not in row:
            continue
        destination = row['target']
        row['raw_target'] = destination
        if type(destination) is not int or raw_end is not None and not 1 <= destination <= raw_end:
            row['target_out_of_range'] = True
            continue
        position = bisect_left(addresses, destination)
        row['target'] = addresses[position] if position < len(addresses) else terminal


def prepare(raw, fields, profile):
    removed = set()
    single = profile.get('pre_decrypt_single', set())
    multiple = profile.get('pre_decrypt_multi', set())
    for index, row in enumerate(raw):
        opcode = get(row, 'op', fields)
        if opcode in single or opcode in multiple:
            if index + 1 >= len(raw):
                raise imageerror('decrypt instruction has no next row: ' + str(row['pc']) + ' -> ' + str(raw[index + 1]['pc'] if index + 1 < len(raw) else None))
            if not profile.get('prefix_inferred', False):
                raise imageerror('decryption prefix not established')
            count = 1 if opcode in single else max(1, get(row, 'kind', fields))
            if not 1 <= count <= 3:
                raise imageerror('invalid constant decryption width')
            following = raw[index + 1]
            for role in ('k1', 'k2', 'k3')[:count]:
                field = fields[role]
                ciphertext, key = following.get(field), row.get(field)
                if not isinstance(ciphertext, str) or not isinstance(key, str):
                    raise imageerror('encrypted constants must be hex byte strings')
                following[field] = xor_decrypt(bytes.fromhex(ciphertext), bytes.fromhex(key), profile['prefix']).decode('latin-1')
            if opcode in single:
                following['dec'] = True
            removed.add(index)
        encoding = profile.get('stubs', {}).get(opcode, {}).get(get(row, 'C', fields))
        if encoding is not None:
            replacement, first_mask, second_mask = encoding
            row[fields['op']] = replacement
            row[fields['A']] = get(row, 'A', fields) ^ first_mask
            row[fields['B']] = get(row, 'B', fields) ^ second_mask
            row[fields['C']] = 0
    return removed


def decode_proto(proto, fld, proto_keys, profile=None, *, max_nodes=500000, max_depth=150):
    if profile is None:
        raise imageerror('explicit instruction profile required')
    remaining = [max_nodes]
    active = set()
    def decode(current, depth):
        remaining[0] -= 1
        if remaining[0] < 0 or depth > max_depth or id(current) in active:
            raise imageerror('prototype image budget or cycle')
        active.add(id(current))
        try:
            rows = current[proto_keys['code']]
            addresses = sorted(rows, key=int)
            if any(int(key) < 1 for key in addresses):
                raise imageerror('instruction addresses must be positive')
            raw = [dict(deepcopy(rows[key]), pc=int(key)) for key in addresses if rows[key]]
            remaining[0] -= len(raw)
            if remaining[0] < 0:
                raise imageerror('instruction image budget')
            removed = prepare(raw, fld, profile)
            removed.update(capture_pass(raw, current, fld, proto_keys, profile))
            instructions = [norm(row, current, fld, proto_keys, profile) for index, row in enumerate(raw) if index not in removed]
            instructions = [row for row in instructions if row['op'] != 'NOP']
            remap_targets(instructions, max((row['pc'] for row in raw), default=0) + 1)
            result = {role: current.get(proto_keys[role], '' if role == 'name' else 0) for role in ('name', 'nparams', 'nslots', 'nups')}
            result['code'] = instructions
            result['children'] = {key: decode(value, depth + 1) for key, value in current[proto_keys['children']].items()}
            return result
        finally:
            active.remove(id(current))
    return decode(proto, 0)


def validate(root, path='0'):
    bad, unknown = [], []
    pending = [(path, root)]
    while pending:
        name, prototype = pending.pop()
        addresses = {row['pc'] for row in prototype['code']}
        destinations = addresses | {max(addresses, default=0) + 1}
        for row in prototype['code']:
            if row.get('target_out_of_range') or 'target' in row and row['target'] not in destinations:
                bad.append((name, row['pc'], row['op'], row.get('target')))
            if row['op'] == 'UNKNOWN':
                unknown.append((name, row['pc'], row.get('raw')))
        pending.extend((name + '.' + str(key), child) for key, child in prototype['children'].items())
    return bad, unknown


def disasm(root):
    lines = []
    pending = [('0', 0, root)]
    while pending:
        path, depth, prototype = pending.pop()
        pad = '  ' * depth
        lines.append(pad + 'proto ' + path + ': params=' + str(prototype['nparams']) + ' slots=' + str(prototype['nslots']) + ' ups=' + str(prototype['nups']) + ' instrs=' + str(len(prototype['code'])) + ' children=' + str(len(prototype['children'])))
        for row in prototype['code']:
            lines.append(pad + '  ' + format(row['pc'], '04d') + '  ' + row['op'] + ' ' + ' '.join(key + '=' + repr(value) for key, value in row.items() if key not in ('pc', 'op')))
        pending.extend((path + '.' + str(key), depth + 1, value) for key, value in reversed(list(prototype['children'].items())))
    return lines


def load(path):
    with open(path) as stream:
        return json.load(stream)
