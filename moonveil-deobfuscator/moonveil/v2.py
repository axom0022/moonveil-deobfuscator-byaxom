from builtins import BaseException as baseexception, Exception as exception, ValueError as valueerror
import json
from pathlib import Path as path_value
import sys
from .vm import bounded_interpreter, vmlimit, lua_table_to_json
from .v2helpers import install
from .v2symbolic import compile_entry
v2_steps = 35000000

def dereference(cell):
    from .vendor.moonveil_vm.luai import luatable
    if not isinstance(cell, luatable):
        raise valueerror('not a capture cell')
    candidates = []
    fallback = []
    for link in cell.h.values():
        if not isinstance(link, luatable):
            continue
        for index in cell.h.values():
            if isinstance(index, bool) or not isinstance(index, (int, float)):
                continue
            value = link.get(index)
            if value is link:
                continue
            (candidates if index in link.h else fallback).append(value)
    options = candidates or fallback
    unique = {id(v): v for v in options}
    if len(unique) != 1:
        raise valueerror('ambiguous capture-cell layout')
    return next(iter(unique.values()))

def capture_values(entry):
    from .vendor.moonveil_vm.luai import luatable
    vectors = []
    for value in entry.sc.v.values():
        if not isinstance(value, luatable) or not value.h:
            continue
        if set(value.h) != set(range(1, len(value.h) + 1)):
            continue
        try:
            decoded = [dereference(value.h[k]) for k in range(1, len(value.h) + 1)]
        except valueerror:
            continue
        vectors.append(decoded)
    if len(vectors) != 1:
        raise valueerror('capture vector not structurally unique')
    return vectors[0]

def code_tables(value, seen=None, depth=0):
    from .vendor.moonveil_vm.luai import luatable
    if not isinstance(value, luatable):
        return []
    seen = set() if seen is None else seen
    if id(value) in seen:
        return []
    if depth > 100:
        raise vmlimit('prototype nesting limit')
    seen.add(id(value))
    items = list(value.h.values())
    if items and set(value.h) == set(range(1, len(items) + 1)) and all((isinstance(v, luatable) and 8 <= len(v.h) <= 32 and all((isinstance(k, (int, float)) for k in v.h)) and (not any((isinstance(x, luatable) for x in v.h.values()))) for v in items)):
        return [value]
    if len(seen) > 100000:
        raise vmlimit('prototype table count limit')
    found = []
    for child in items:
        found.extend(code_tables(child, seen, depth + 1))
    return found

def recover(source, output, *, _inspect=None):
    from .vendor.moonveil_vm import detect
    from .vendor.moonveil_vm.lparse import parse
    from .vendor.moonveil_vm.luai import scope_type, luafunction, luatable
    from .vendor.moonveil_vm.lemit import b_fn
    from tree_sitter import Language as language, Parser as parser_value
    import tree_sitter_luau
    output = path_value(output)
    output.mkdir(parents=True, exist_ok=True)
    from .v2artifacts import clean
    clean(output)
    report = {'status': 'blocked', 'family': '2.x-object', 'recovery_complete': False, 'native_runtime_used': False, 'host_api_calls_executed': 0, 'artifacts': [], 'limitations': ['Object construction/deserialization uses an incomplete bounded Python interpreter.', 'Symbolic specialization is limited to concrete dispatch and unused external call results.', 'No general application CFG, callback/closure, or variable-return lifting is implemented.', 'All-instruction visitation and valid syntax are not semantic-equivalence proofs.', 'Symbolic output assumes the standard Lua print function has zero return values; overridden print is not modeled.', 'Symbolic specialization uses an empty top-level argument list; argument-dependent paths are not generally recovered.']}
    old_recursion = sys.getrecursionlimit()
    it = None
    original_call = None
    try:
        if old_recursion < 4000:
            sys.setrecursionlimit(4000)
        tree = parse(source)
        if len(tree) != 1 or tree[0][0] != 'return' or len(tree[0][1]) != 1:
            raise valueerror('not a single-return object wrapper')
        call = tree[0][1][0]
        if call[0] != 'mcall' or detect.unparen(call[1])[0] != 'table':
            raise valueerror('not a literal-table method wrapper')
        it, counter = bounded_interpreter(steps=v2_steps)
        install(it)
        scope = scope_type()
        obj = it.ev(call[1], scope)
        args = it.args(call[3], scope)
        startup_name = args[1] if len(args) > 1 and isinstance(args[1], bytes) else call[2].encode()
        original_call = it.call

        class ready(baseexception):
            pass

        def stop_startup(fn, arguments):
            if fn is obj.get(startup_name):
                raise ready()
            return original_call(fn, arguments)
        if len(args) > 1 and isinstance(args[1], bytes):
            it.call = stop_startup
            try:
                it.call(obj.get(call[2].encode()), [obj] + args)
            except ready:
                pass
            finally:
                it.call = original_call
        startup = obj.get(startup_name)
        if not isinstance(startup, luafunction) or not startup.ps:
            raise valueerror('startup function unavailable')
        report['startup_method'] = startup_name.decode('ascii')
        local = scope_type(startup.sc)
        local.v[startup.ps[0]] = obj
        local.v['...'] = []
        entry_expression = None
        for statement in startup.body:
            if statement[0] == 'return':
                if len(statement[1]) != 1:
                    raise valueerror('multiple startup returns')
                expression = detect.unparen(statement[1][0])
                if expression[0] != 'call' or detect.unparen(expression[1])[0] != 'mcall':
                    raise valueerror('unrecognized entry invocation')
                entry_expression = detect.unparen(expression[1])
                break
            if statement[0] not in ('assign', 'local', 'localfunc'):
                raise valueerror('non-initializer startup statement')
            it.stat(statement, local)
        if entry_expression is None:
            raise valueerror('entry factory not found')
        report['entry_method'] = entry_expression[2]
        blobs = []

        def observe(fn, arguments):
            result = original_call(fn, arguments)
            if len(result) == 1 and isinstance(result[0], luafunction):
                for argument in arguments:
                    if isinstance(argument, bytes) and len(argument) >= 20:
                        blobs[:] = [argument]
            return result
        it.call = observe
        try:
            entry = it.ev(entry_expression, local)
        finally:
            it.call = original_call
        if not isinstance(entry, luafunction):
            raise valueerror('entry factory did not return a closure')
        report['status'] = 'entry_constructed'
        report['constructor_steps'] = v2_steps - counter['remaining']
        values = capture_values(entry)
        candidates = []
        for value in values:
            if isinstance(value, luatable):
                tables = code_tables(value)
                if tables:
                    candidates.append((value, tables))
        if len(candidates) != 1:
            raise valueerror('root prototype not structurally unique')
        proto, tables = candidates[0]
        data = lua_table_to_json(proto)
        (output / 'v2-proto.json').write_text(json.dumps(data, indent=2) + '\n')
        report['artifacts'].append('v2-proto.json')
        if blobs:
            (output / 'v2-payload.bin').write_bytes(blobs[-1])
            report['artifacts'].append('v2-payload.bin')
            report['payload_bytes'] = len(blobs[-1])
        report.update(status='prototype_recovered', instruction_tables=len(tables), instructions=sum((len(t.h) for t in tables)))
        functions = [v for v in values if isinstance(v, luafunction)]
        machine = '\n\n'.join(('-- CAPTURED VM HELPER ' + str(i) + '\n' + b_fn(v.body) for i, v in enumerate(functions, 1)))
        (output / 'v2-machine.txt').write_text(machine)
        report['artifacts'].append('v2-machine.txt')
        if _inspect is not None:
            _inspect(it, entry, proto, tables)
        symbolic = compile_entry(it, entry, tables)
        report['symbolic'] = symbolic
        candidate = symbolic.pop('source', None)
        if candidate is not None:
            valid = not parser_value(language(tree_sitter_luau.language())).parse(candidate.encode()).root_node.has_error
            symbolic['candidate_syntax_valid'] = valid
            if valid:
                header = '-- EXPERIMENTAL 2.x STRAIGHT-LINE CANDIDATE; NOT EQUIVALENCE-PROVEN.\n-- External operations were symbolically recorded, never called.\n'
                (output / 'v2-candidate.lua').write_text(header + candidate)
                report['artifacts'].append('v2-candidate.lua')
                report['status'] = 'straightline_candidate'
            else:
                report['blocked_by'] = 'candidate syntax check failed'
        else:
            report['blocked_by'] = symbolic.get('blocked_by')
        report['interpreter_steps'] = v2_steps - counter['remaining']
        from .v2cfg import recover_cfg, render_cfg
        counter['remaining'] = 12000000
        cfg = recover_cfg(it, entry, tables)
        (output / 'v2-cfg.json').write_text(json.dumps(cfg, indent=2) + '\n')
        (output / 'v2-disassembly.txt').write_text(render_cfg(cfg))
        report['artifacts'].extend(['v2-cfg.json', 'v2-disassembly.txt'])
        report['semantic_cfg'] = {k: v for k, v in cfg.items() if k not in ('prototypes', 'closure_bindings')}
        report['semantic_cfg']['steps'] = 12000000 - max(counter['remaining'], 0)
        from .v2source import emit as emit_cfg
        try:
            source_result = emit_cfg(cfg)
            text = source_result.pop('source')
            (output / 'v2-cfg-candidate.lua').write_text('-- CFG SOURCE CANDIDATE; NOT EQUIVALENCE-PROVEN.\n' + text)
            report['artifacts'].append('v2-cfg-candidate.lua')
            report['cfg_source'] = source_result
        except exception as error:
            report['cfg_source'] = {'status': 'blocked', 'blocked_by': type(error).__name__ + ': ' + str(error)[:300]}
        from .v2staged import capture as capture_keyed
        staged = capture_keyed(it, entry, tables, cfg, output, counter)
        if staged['status'] == 'not_applicable':
            from .v2model import capture as capture_modeled
            modeled = capture_modeled(it, entry, tables, cfg, output, counter)
            if modeled['status'] != 'not_applicable':
                staged = modeled
        report['keyed_stage'] = staged
        report['artifacts'].extend(staged['artifacts'])
        if staged['status'] == 'keyed_source_candidate':
            report['status'] = 'keyed_source_candidate'
    except exception as error:
        report['blocked_by'] = type(error).__name__ + ': ' + str(error)[:500]
    finally:
        if it is not None and original_call is not None:
            it.call = original_call
        if old_recursion < 4000:
            sys.setrecursionlimit(old_recursion)
    return report
