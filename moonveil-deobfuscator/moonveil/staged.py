from builtins import BaseException as baseexception, Exception as exception, ValueError as valueerror
import base64
import copy
import json
from pathlib import Path as path_value
from .ircheck import validate as operand_errors

class stagestop(baseexception):
    pass

def environment_key(root):
    if root.get('nparams') != 0 or root.get('nups') != 0:
        return None
    code = root['code']
    by_pc = {c['pc']: i for i, c in enumerate(code)}
    if not code or code[-1]['op'] != 'RETURN' or code[-1].get('n') != 1:
        return None
    output = code[-1]['a']
    regs = {}
    seen = set()
    branches = set()
    concats = 0
    i = 0
    debug = object()
    unknown = object()
    for _ in range(1000):
        if i >= len(code) or i in seen:
            return None
        seen.add(i)
        c = code[i]
        op = c['op']
        next_i = i + 1
        if op == 'GETIMPORT':
            path = c.get('path')
            if path not in (['game'], ['Enum'], ['debug']):
                return None
            branches.add(path[0])
            regs[c['a']] = debug if path == ['debug'] else None
        elif op == 'LOADK':
            k = c.get('k')
            regs[c['a']] = k.encode('latin-1') if isinstance(k, str) else k
        elif op == 'LOADN':
            regs[c['a']] = c['value']
        elif op == 'LOADNIL':
            regs[c['a']] = None
        elif op == 'MOVE':
            regs[c['a']] = regs.get(c['b'], unknown)
        elif op == 'CONCAT':
            values = [regs.get(j, unknown) for j in range(c['first'], c['last'] + 1)]
            if not values or not all((isinstance(v, bytes) for v in values)):
                return None
            value = b''.join(values)
            if len(value) > 4096:
                return None
            regs[c['a']] = value
            concats += 1
        elif op in ('JUMPIF', 'JUMPIFNOT'):
            v = regs.get(c['a'], unknown)
            if v is unknown or v is debug:
                return None
            truth = v is not None and v is not False
            if truth == (op == 'JUMPIF'):
                next_i = by_pc.get(c['target'])
                if next_i is None:
                    return None
        elif op == 'JUMP':
            next_i = by_pc.get(c['target'])
            if next_i is None:
                return None
        elif op == 'CLOSURE':
            regs[c['a']] = unknown
        elif op == 'GETFIELD':
            if regs.get(c['t']) is not debug or c.get('k') not in ('traceback', 'info'):
                return None
            key = regs.get(output)
            if branches != {'game', 'Enum', 'debug'} or concats < 2 or (not isinstance(key, bytes)) or (not key):
                return None
            return key
        else:
            return None
        i = next_i
    return None

def capture(tree, it, scope, b64, des, alias, outer, fields, keys, profile, output):
    from .vendor.moonveil_vm import vmdecode, lift, structure
    from .vendor.moonveil_vm.luai import luatable, returnex
    from .vm import lua_table_to_json, vmlimit
    from tree_sitter import Language as language, Parser as parser_value
    import tree_sitter_luau
    output = path_value(output)
    result = {'status': 'not_applicable', 'recovery_complete': False, 'artifacts': [], 'native_runtime_used': False, 'payload_executed': False, 'environment_assumptions': ['game and Enum are absent while deriving the key prefix.', 'Remaining debug-based environment checks are assumed to pass; this is not proven.', 'A structurally valid decrypted image does not prove recovered-source equivalence.']}
    allowed = {'GETUPVAL', 'LOADK', 'MOVE', 'CALL', 'NEWTABLE', 'GETVARARGS', 'RETURN'}
    if outer['children'] or not 1 <= outer.get('nups', 0) <= 8 or len(outer['code']) > 80:
        return result
    if any((c['op'] not in allowed for c in outer['code'])):
        return result
    constructor = scope.v.get(alias)
    deserializer = scope.v.get(des)
    if constructor is None or deserializer is None:
        return result
    result['status'] = 'blocked'
    result['constructors_seen'] = 0
    original_call = it.call
    old_b64 = scope.v.get(b64)
    captured = []
    key_holder = []

    def decode(data):
        proto = original_call(deserializer, [data])
        if len(proto) != 1 or not isinstance(proto[0], luatable):
            raise valueerror('stage deserializer returned non-prototype')
        table = lua_table_to_json(proto[0])
        root = vmdecode.decode_proto(copy.deepcopy(table), fields, keys, profile)
        return (table, root)

    def save(name, data, table, root):
        files = {name + '-payload.bin': data, name + '-proto.json': (json.dumps(table, separators=(',', ':')) + '\n').encode(), name + '-ir.json': (json.dumps(root, indent=2) + '\n').encode(), name + '-disassembly.txt': ('\n'.join(vmdecode.disasm(root)) + '\n').encode()}
        for filename, content in files.items():
            (output / filename).write_bytes(content)
            result['artifacts'].append(filename)

    def trap(f, args):
        if f is not constructor:
            return original_call(f, args)
        result['constructors_seen'] += 1
        n = result['constructors_seen']
        if not args or not isinstance(args[0], bytes):
            raise valueerror('non-byte staged constructor argument')
        if len(args[0]) > 4000000:
            raise vmlimit('staged input byte limit')
        if n == 1:
            return original_call(f, args)
        if n == 2:
            table, root = decode(args[0])
            save('key-stage', args[0], table, root)
            bad, unknown = vmdecode.validate(root)
            if bad or unknown or operand_errors(root):
                raise valueerror('key-stage IR failed structural gates')
            key = environment_key(root)
            if key is None:
                raise valueerror('constant environment-key prefix not recognized')
            key_holder.append(key)
            result['key_hypothesis_bytes'] = len(key)
            return [lambda *a: [key]]
        if n == 3:
            captured.append(args[0])
            raise stagestop()
        raise valueerror('unexpected additional VM constructor')
    try:
        scope.v[b64] = lambda data: [base64.b64decode(data)]
        it.call = trap
        try:
            it.stat(tree[-1], scope)
        except stagestop:
            pass
        except returnex:
            raise valueerror('entry returned without final-image interception')
        if not captured or not key_holder:
            raise valueerror('decrypted inner image not captured')
        it.call = original_call
        table, root = decode(captured[0])
        save('inner', captured[0], table, root)
        bad, unknown = vmdecode.validate(root)
        errors = operand_errors(root)

        def counts(p):
            child = [counts(c) for c in p['children'].values()]
            return (1 + sum((x[0] for x in child)), len(p['code']) + sum((x[1] for x in child)))
        protos, instructions = counts(root)
        result.update(status='inner_ir', payload_bytes=len(captured[0]), prototypes=protos, instructions=instructions, unknown_instructions=len(unknown), bad_jump_targets=len(bad), operand_errors=errors, root_upvalues=root.get('nups'))
        if bad or unknown or errors or root.get('nups'):
            result['blocked_by'] = 'inner image has unresolved semantics, operands, jumps or captures'
            return result
        lift.stats_value.update(functions=0, gotos=0, instructions=0)
        lift.cache_value.clear()
        code, labels = structure.fix(lift.lift(root))
        syntax = not parser_value(language(tree_sitter_luau.language())).parse(code.encode()).root_node.has_error
        result.update(candidate_syntax_valid=syntax, unstructured_labels=labels)
        if syntax and (not labels):
            filename = 'inner-candidate.lua'
            header = '-- EXPERIMENTAL INNER CANDIDATE: NOT EQUIVALENCE-PROVEN.\n-- Decryption assumes nil game/Enum and passing debug environment checks.\n-- External URLs are original payload data; not fetched during recovery.\n'
            (output / filename).write_text(header + code)
            result['artifacts'].append(filename)
            result['status'] = 'inner_candidate'
        else:
            result['blocked_by'] = 'inner candidate syntax or structure check failed'
    except exception as error:
        result['blocked_by'] = type(error).__name__ + ': ' + str(error)[:500]
    finally:
        it.call = original_call
        scope.v[b64] = old_b64
    return result
