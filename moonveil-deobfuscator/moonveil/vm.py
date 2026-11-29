from builtins import Exception as exception, ValueError as valueerror
import copy
import json
from pathlib import Path as path_value
import re
import sys
vm_steps = 8000000

class vmlimit(exception):
    pass

def repair_proto_layout(target, fields, keys):
    keys = dict(keys)
    op = fields.get('op')
    candidates = []
    for key, value in target.items():
        if not isinstance(value, dict) or not value:
            continue
        nonempty = [q for q in value.values() if q]
        if nonempty and all((isinstance(q, dict) and op in q for q in nonempty)):
            candidates.append(key)
    if len(candidates) != 1:
        raise valueerror('instruction table not structurally unique')
    keys['code'] = candidates[0]
    other = [k for k, v in target.items() if isinstance(v, dict) and k != keys['code']]
    if len(other) != 1:
        raise valueerror('child-prototype table not structurally unique')
    keys['children'] = other[0]
    required = {'code', 'children', 'nparams', 'nslots', 'nups', 'name'}
    if not required <= keys.keys():
        raise valueerror('incomplete prototype layout')
    if len(set(keys.values())) != len(required):
        raise valueerror('overlapping prototype fields')
    return keys

def bounded_interpreter(steps=vm_steps, max_bytes=4000000):
    from .vendor.moonveil_vm.luai import make_interp, luatable
    it = make_interp()
    counter = {'remaining': steps}

    def wrap(fn):

        def call(*args, **kwargs):
            counter['remaining'] -= 1
            if counter['remaining'] < 0:
                raise vmlimit('deserializer step limit')
            value = fn(*args, **kwargs)
            if isinstance(value, bytes) and len(value) > max_bytes:
                raise vmlimit('deserializer string limit')
            if isinstance(value, luatable) and len(value.h) > 200000:
                raise vmlimit('deserializer table limit')
            return value
        return call
    for name in ('ev', 'evm', 'stat', 'call', 'block'):
        setattr(it, name, wrap(getattr(it, name)))
    string = it.g_value.get(b'string')
    table = it.g_value.get(b'table')
    from .packing import unpack as bounded_unpack
    from .pure import unsupported
    from .vendor.moonveil_vm.luai import luaerror

    def unpack(fmt, data, pos=1):
        try:
            return bounded_unpack(fmt, data, pos)
        except unsupported as error:
            raise luaerror(str(error).encode()) from error
    string.set(b'unpack', unpack)
    from .packing import pack as bounded_pack

    def pack(fmt, *values):
        try:
            return [bounded_pack(fmt, *values, max_bytes=max_bytes)]
        except unsupported as error:
            raise luaerror(str(error).encode()) from error
    string.set(b'pack', pack)
    old_rep = string.get(b'rep')

    def rep(s, n):
        if int(n) < 0 or len(s) * int(n) > max_bytes:
            raise vmlimit('string.rep allocation limit')
        return old_rep(s, n)
    string.set(b'rep', rep)
    old_create = table.get(b'create')

    def create(n, v=None):
        if not 0 <= int(n) <= 200000:
            raise vmlimit('table.create allocation limit')
        return old_create(n, v)
    table.set(b'create', create)
    old_move = table.get(b'move')

    def move(a, f, e, t, b=None):
        if int(e) - int(f) > 200000:
            raise vmlimit('table.move allocation limit')
        return old_move(a, f, e, t, b)
    table.set(b'move', move)
    return (it, counter)

def lua_table_to_json(value, limit=1000000):
    from .vendor.moonveil_vm.luai import luatable
    remaining = [limit]
    active = set()

    def convert(v):
        remaining[0] -= 1
        if remaining[0] < 0:
            raise vmlimit('prototype serialization node limit')
        if isinstance(v, luatable):
            if id(v) in active:
                raise valueerror('cycle in serialized prototype')
            active.add(id(v))
            out = {str(k): convert(x) for k, x in v.h.items()}
            active.remove(id(v))
            return out
        if isinstance(v, bytes):
            return v.hex()
        if v is None or isinstance(v, (bool, int, float, str)):
            return v
        raise valueerror('non-data value in serialized prototype')
    return convert(value)

def lzss(data, max_bytes=4000000):
    window = b''
    out = bytearray()
    i = 0
    while i < len(data):
        flags = data[i]
        i += 1
        for _ in range(8):
            part = None
            if flags & 1:
                if i < len(data):
                    part = data[i:i + 1]
                    i += 1
            elif i + 1 < len(data):
                token = int.from_bytes(data[i:i + 2], 'big')
                i += 2
                first = len(window) - (token >> 5)
                n = (token & 31) + 3
                part = window[max(first, 1) - 1:max(first, 1) - 1 + n] if first >= 1 else window[:max(first + n - 1, 0)]
            flags >>= 1
            if part is not None:
                out.extend(part)
                if len(out) > max_bytes:
                    raise vmlimit('LZSS output limit')
                window = (window + part)[-2048:]
    return bytes(out)

def recover(source, output):
    output = path_value(output)
    info = {'status': 'not_applicable', 'recovery_complete': False, 'outer_vm_decoded': False, 'native_runtime_used': False, 'final_entry_evaluated': False, 'artifacts': [], 'limitations': ['Decoder/handler recognition and prototype metadata inference are heuristic.', 'Root upvalue bindings are not generally recovered; staged images are attempted only for a narrow loader/key-check shape.', 'Zero unknown instructions or valid syntax is not proof of semantic equivalence.']}
    if not re.search('[\'\\"][A-Za-z0-9+/=]{200,}[\'\\"]', source):
        return info
    previous = sys.getrecursionlimit()
    try:
        if previous < 4000:
            sys.setrecursionlimit(4000)
        from .vendor.moonveil_vm import stages, detect, vmhandlers, layout, classifier, vmdecode, lift, structure
        from .vendor.moonveil_vm.lemit import b_fn
        from .vendor.moonveil_vm.luai import scope_type, luatable
        from tree_sitter import Language as language, Parser as parser_value
        import tree_sitter_luau
        info['status'] = 'blocked'
        tree, string_decoder, b64 = stages.front(source)
        des = detect.find_deserializer(tree)
        info.update(string_decoder=string_decoder, base64_decoder=b64, deserializer=des)
        if not des:
            raise valueerror('deserializer not recognized')
        raw = stages.payload_of(tree, b64)
        if len(raw) > 4000000:
            raise vmlimit('payload byte limit')
        vm_alias = detect.find_interpreter_alias(tree)
        text = b_fn([tree[-1]])
        before = re.search('([A-Za-z_]\\w*)\\(' + re.escape(b64) + "\\('", text)
        compression = bool(before and before[1] != vm_alias)
        data = lzss(raw) if compression else raw
        info.update(payload_bytes=len(data), compression_layer=compression, vm_alias=vm_alias)
        it, counter = bounded_interpreter()
        scope = scope_type()
        skipped = []
        for i, statement in enumerate(tree):
            if statement[0] not in ('local', 'localfunc', 'assign'):
                continue
            try:
                it.stat(statement, scope)
            except vmlimit:
                raise
            except exception as error:
                skipped.append({'statement': i, 'error': type(error).__name__ + ': ' + str(error)[:160]})
        info['initializer_errors'] = skipped
        deserializer = scope.v.get(des)
        if deserializer is None:
            raise valueerror('deserializer binding unavailable')
        result = it.call(deserializer, [data])
        if len(result) != 1 or not isinstance(result[0], luatable):
            raise valueerror('deserializer did not return a prototype table')
        target = lua_table_to_json(result[0])
        info['interpreter_steps'] = vm_steps - counter['remaining']
        (output / 'vm-payload.bin').write_bytes(data)
        (output / 'vm-proto.json').write_text(json.dumps(target, separators=(',', ':')) + '\n')
        info['artifacts'].extend(['vm-payload.bin', 'vm-proto.json'])
        info['status'] = 'payload_recovered'
        handlers = output / 'vm-handlers.txt'
        info['handler_groups'] = vmhandlers.dump_all(tree, str(handlers))
        info['artifacts'].append('vm-handlers.txt')
        fields, keys = layout.extract_layout(tree, target, handlers.read_text(encoding='latin-1'))
        keys = repair_proto_layout(target, fields, keys)
        info.update(instruction_fields=fields, prototype_fields=keys)
        profile = classifier.build_classifier(str(handlers), fields, keys)
        from .operand_profile import refine
        profile = refine(profile, handlers.read_text(encoding='latin-1'))
        info['operand_corrections'] = profile['operand_corrections']
        info['prefix_inferred'] = profile.get('prefix_inferred', False)
        decrypt_ops = set(profile.get('pre_decrypt_single', ())) | set(profile.get('pre_decrypt_multi', ()))

        def all_raw_ops(p):
            ops = {q.get(fields['op']) for q in p[keys['code']].values() if isinstance(q, dict)}
            for child in p[keys['children']].values():
                if isinstance(child, dict):
                    ops.update(all_raw_ops(child))
            return ops
        raw_ops = all_raw_ops(target)
        if decrypt_ops & raw_ops and (not profile.get('prefix_inferred')):
            raise valueerror('encrypted instructions present but XOR prefix was not inferred')
        root = vmdecode.decode_proto(copy.deepcopy(target), fields, keys, profile)
        bad, unknown = vmdecode.validate(root)
        from .ircheck import validate as check_operands
        operand_errors = check_operands(root)
        info['operand_errors'] = operand_errors

        def totals(p):
            n = 1
            instructions = len(p['code'])
            for child in p['children'].values():
                a, b = totals(child)
                n += a
                instructions += b
            return (n, instructions)
        protos, instructions = totals(root)
        info.update(status='outer_ir', outer_vm_decoded=True, prototypes=protos, instructions=instructions, bad_jump_targets=len(bad), unknown_instructions=len(unknown), root_upvalues=root.get('nups'))
        (output / 'vm-ir.json').write_text(json.dumps(root, indent=2) + '\n')
        (output / 'vm-disassembly.txt').write_text('\n'.join(vmdecode.disasm(root)) + '\n')
        info['artifacts'].extend(['vm-ir.json', 'vm-disassembly.txt'])
        if bad or unknown or operand_errors:
            info['blocked_by'] = 'unresolved instruction semantics, jump targets, or operand bounds'
            return info
        lift.stats_value.update(functions=0, gotos=0, instructions=0)
        lift.cache_value.clear()
        lifted = lift.lift(root)
        candidate, labels = structure.fix(lifted)
        info.update(unstructured_labels=labels, lifter_stats=dict(lift.stats_value))
        syntax = not parser_value(language(tree_sitter_luau.language())).parse(candidate.encode()).root_node.has_error
        info['candidate_syntax_valid'] = syntax
        if not syntax:
            info['blocked_by'] = 'lifted output is not syntactically valid Luau'
            return info
        header = '-- OUTER-VM CANDIDATE ONLY: not complete or equivalence-proven.\n-- May require unresolved root upvalues or contain another protected stage.\n'
        (output / 'vm-candidate.lua').write_text(header + candidate)
        info['artifacts'].append('vm-candidate.lua')
        info['status'] = 'outer_candidate'
        from .staged import capture as capture_staged
        staged = capture_staged(tree, it, scope, b64, des, vm_alias, root, fields, keys, profile, output)
        info['staged'] = staged
        info['artifacts'].extend(staged.get('artifacts', []))
        if staged.get('status') != 'not_applicable':
            info['final_entry_evaluated'] = True
            info['limitations'].append('Staged extraction interprets the outer loader and substitutes an assumption-labeled environment-check key; it never executes the final payload.')
        info['interpreter_steps'] = vm_steps - counter['remaining']
    except exception as error:
        info['blocked_by'] = type(error).__name__ + ': ' + str(error)[:500]
    finally:
        if previous < 4000:
            sys.setrecursionlimit(previous)
    return info
