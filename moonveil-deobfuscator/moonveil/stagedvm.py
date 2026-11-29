from builtins import Exception as exception
import json, sys
from pathlib import Path as path_value
from .vm import bounded_interpreter, vmlimit
from .v2cfg import unsupported, recover_cfg, render_cfg
from .vendor.moonveil_vm.luai import scope_type, luatable, luafunction
from .vendor.moonveil_vm.lparse import parse
from .vendor.moonveil_vm.detect import unparen

def code_tables(value, seen=None, depth=0):
    if not isinstance(value, luatable):
        return []
    seen = set() if seen is None else seen
    if id(value) in seen:
        return []
    if depth > 100 or len(seen) > 100000:
        raise vmlimit('staged prototype traversal limit')
    seen.add(id(value))
    items = list(value.h.values())
    complete = set()
    active = set()
    budget = [50000]

    def data_value(value):
        if type(value) in (bytes, bool, int, float, type(None)):
            return True
        if not isinstance(value, luatable) or value.mt is not None or id(value) in active:
            return False
        if id(value) in complete:
            return True
        budget[0] -= len(value.h) + 1
        if budget[0] < 0:
            raise vmlimit('instruction constant traversal limit')
        active.add(id(value))
        valid = all((type(k) in (bytes, int, float) and data_value(v) for k, v in value.h.items()))
        active.remove(id(value))
        if valid:
            complete.add(id(value))
        return valid

    def data_row(row):
        if not isinstance(row, luatable) or row.mt is not None:
            return False
        if len(row.h) <= 1:
            return all((type(k) in (int, float) or k == b'value' for k in row.h)) and all((type(x) in (bytes, bool, int, float, type(None)) for x in row.h.values()))
        return 8 <= len(row.h) <= 32 and all((type(k) in (int, float) for k in row.h)) and all((data_value(x) for x in row.h.values()))
    if items and set(value.h) == set(range(1, len(items) + 1)) and all((data_row(row) for row in items)) and any((sum((type(x) in (bytes, bool, int, float, type(None)) for x in row.h.values())) >= 8 for row in items)):
        return [value]
    found = []
    for child in items:
        found.extend(code_tables(child, seen, depth + 1))
    return found

def construct(source, steps=12000000):
    from .v2helpers import install
    tree = parse(source)
    if not tree or tree[-1][0] != 'return' or len(tree[-1][1]) != 1:
        raise unsupported('no unique final staged entry call')
    outer = unparen(tree[-1][1][0])
    if outer[0] != 'call':
        raise unsupported('final staged entry is not a function call')
    it, counter = bounded_interpreter(steps=steps)
    install(it)
    from .readonlybuffer import install as install_buffer
    from .helperdecode import install as install_decoders
    install_buffer(it)
    counter['helper_specializations'] = install_decoders(it)
    scope = scope_type()
    it.g_value.set(b'_ENV', it.g_value)
    it.g_value.set(b'_G', it.g_value)

    def application_blocked(*args):
        raise unsupported('application call during staged construction')
    it.g_value.set(b'print', application_blocked)
    for statement in tree[:-1]:
        it.stat(statement, scope)
    if outer[2] and outer[2] != [('vararg',)]:
        raise unsupported('nonempty final staged application arguments')
    entry = it.ev(outer[1], scope)
    if not isinstance(entry, luafunction):
        raise unsupported('staged callee is not a Lua closure')
    tables = {}
    scope = entry.sc
    seen = set()
    while scope is not None:
        for value in scope.v.values():
            if isinstance(value, luatable) and value is not it.g_value:
                for image in code_tables(value, seen):
                    tables[id(image)] = image
        scope = scope.p
    if not tables:
        raise unsupported('no structurally valid staged instruction image')
    return (it, counter, entry, list(tables.values()))

def recover(source, output):
    output = path_value(output)
    report = {'status': 'blocked', 'recovery_complete': False, 'native_runtime_used': False, 'host_api_calls_executed': 0, 'artifacts': [], 'limitations': ['Construction/replay uses a bounded incomplete Python interpreter, not a native Lua/Luau runtime.', 'The final application entry is not invoked during construction. Top-level arguments are assumed empty.', 'Type-fact refinement is limited to closure-free generated semantic IR with captured standard type and no debug/frame reflection.', 'Only proven unreachable instruction rows may be omitted; reachable holes or unverified decoding dominance refuse emission.', 'A source candidate is not proof of intended payload, bootstrap equivalence, scheduling or host semantics.']}
    previous = sys.getrecursionlimit()
    try:
        if previous < 4000:
            sys.setrecursionlimit(4000)
        try:
            it, counter, entry, tables = construct(source)
        except (unsupported, vmlimit) as error:
            if not isinstance(error, vmlimit) and str(error) != 'no unique final staged entry call':
                raise
            report['initial_constructor_blocked_by'] = type(error).__name__ + ': ' + str(error)[:250]
            from .cffsource import recover as unflatten
            structured, details = unflatten(source)
            if not details['dispatchers_structured'] or details.get('rejected_dispatchers'):
                raise unsupported('staged initializer structuring is incomplete')
            report['initializer_structuring'] = details
            it, counter, entry, tables = construct(structured)
        report['constructor_steps'] = 12000000 - max(counter['remaining'], 0)
        report['constructor_helper_specializations'] = dict(counter.get('helper_specializations', {}))
        counter['remaining'] = 12000000
        cfg = recover_cfg(it, entry, tables)
        report['semantic_steps'] = 12000000 - max(counter['remaining'], 0)
        (output / 'staged-cfg.json').write_text(json.dumps(cfg, indent=2) + '\n')
        (output / 'staged-disassembly.txt').write_text(render_cfg(cfg))
        report['artifacts'] += ['staged-cfg.json', 'staged-disassembly.txt']
        report['semantic_cfg'] = {k: v for k, v in cfg.items() if k not in ('prototypes', 'closure_bindings')}
        from .v2source import emit
        try:
            lifted = emit(cfg)
        except unsupported as error:
            if str(error) != 'nested source emission requires closure/capture binding':
                raise
            from .closurecfg import recover as recover_callbacks, emit as emit_callbacks
            try:
                callback_cfg = recover_callbacks(it, entry, tables)
                lifted = emit_callbacks(callback_cfg)
            except exception as reason:
                report['lexical_capture_attempt'] = {'status': 'blocked', 'blocked_by': type(reason).__name__ + ': ' + str(reason)[:300]}
                raise error from reason
            cfg = callback_cfg
            report['lexical_capture_attempt'] = {'status': 'source_candidate', **cfg['lexical_capture_lifting']}
            report['semantic_steps'] = 12000000 - max(counter['remaining'], 0)
            report['semantic_cfg'] = {k: v for k, v in cfg.items() if k not in ('prototypes', 'closure_bindings')}
            (output / 'staged-cfg.json').write_text(json.dumps(cfg, indent=2) + '\n')
            (output / 'staged-disassembly.txt').write_text(render_cfg(cfg))
        text = lifted.pop('source')
        from .sourcecleanup import cleanup
        text, readability = cleanup(text, standard_globals=True)
        report['readability'] = readability
        from .exportsource import render
        render(text)
        (output / 'staged-candidate.lua').write_text('-- STAGED VM SOURCE CANDIDATE; NOT EQUIVALENCE-PROVEN.\n' + text)
        report['artifacts'].append('staged-candidate.lua')
        report['source'] = lifted
        report['status'] = 'source_candidate'
    except exception as error:
        report['blocked_by'] = type(error).__name__ + ': ' + str(error)[:400]
    finally:
        sys.setrecursionlimit(previous)
    return report
