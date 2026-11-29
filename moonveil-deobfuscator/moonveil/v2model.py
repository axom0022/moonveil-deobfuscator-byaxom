from builtins import BaseException as baseexception, Exception as exception, StopIteration as stopiteration, ValueError as valueerror
import copy, hashlib, itertools, json, re
from pathlib import Path as path_value
from .vendor.moonveil_vm.luai import luatable, luafunction
from .vendor.moonveil_vm.lparse import parse
from .luatext import decode
from .v2cfg import stepper_type, snapshot, recover_cfg, render_cfg, unsupported, safe_globals
from .vm import lua_table_to_json
from .envmodel import environment_type

class captured_type(baseexception):
    pass

def xor_prefix(proto):
    rows = {r['pc']: r for r in proto['instructions']}
    pc = 1
    seen = set()
    values = []
    while pc not in seen and len(seen) < 32:
        seen.add(pc)
        flow = rows.get(pc, {}).get('flow', {})
        for text in flow.get('statements', []):
            if '_ENV[' in text:
                if "_ENV['debug']" not in text:
                    return None
                widths = {len(v) for v in values if 16 <= len(v) <= 128}
                if len(widths) != 1:
                    return None
                width = widths.pop()
                parts = [v for v in values if len(v) == width]
                if len(parts) != 3:
                    return None
                return bytes((a ^ b ^ c for a, b, c in zip(*parts)))
            for statement in parse(text):
                if statement[0] == 'assign':
                    for expr in statement[2]:
                        if expr[0] == 'str':
                            values.append(decode(expr[1]))
        if flow.get('kind') != 'next':
            return None
        pc = flow['target']
    return None

def capture(it, entry, tables, cfg, output, counter, *, attempt_steps=4000000, max_flags=3):
    from .v2 import capture_values, code_tables
    if not 0 <= max_flags <= 3 or not 1 <= attempt_steps <= 4000000:
        raise valueerror('environment model budget outside bounds')
    result = {'status': 'not_applicable', 'recovery_complete': False, 'attempts': [], 'images': [], 'artifacts': [], 'host_api_calls_executed': 0, 'payload_executed': False, 'limitations': ['The XOR prefix is a constructor key hypothesis, not a proof of successful debug checks.', 'Raycasts use a restricted axis-aligned anchored-block model, not Roblox physics.', 'Protected-call boolean outcomes are enumerated without invoking their application callbacks.', 'Unique structurally valid child recovery is not whole-input environment or VM equivalence.']}
    if not cfg.get('prototypes'):
        return result
    text = json.dumps(cfg)
    if not all((token in text for token in ('Raycast', 'IncludeInstances', 'WorldModel', 'ReplicatedStorage'))):
        return result
    candidates = []
    for proto in cfg['prototypes'][1:]:
        key = xor_prefix(proto)
        if key is not None:
            candidates.append((proto, key))
    if len(candidates) != 1:
        return result
    proto, key = candidates[0]
    bindings = [v['name'] for v in cfg.get('closure_bindings', []) if v['prototype'] == proto['id']]
    matches = [re.fullmatch('0\\.closure_(\\d+)_(\\d+)', v) for v in bindings]
    matches = [v for v in matches if v]
    if len(matches) != 1:
        return result
    pc, number = map(int, matches[0].groups())
    probe = stepper_type(it, snapshot(it, entry, tables), tables)
    probe.entry_body = entry.body
    try:
        probe.tree(pc)
    except exception:
        return result
    child = next((v for name, v in probe.all_closures if name == 'closure_' + str(pc) + '_' + str(number)), None)
    if child is None:
        return result
    try:
        keycode = snapshot(it, child, tables)['code']
    except exception:
        return result
    if len(keycode.h) != proto['total_instructions']:
        return result
    result.update(status='model_hypotheses_only', key_prototype=proto['id'], key_hex=key.hex(), key_method='xor_of_three_equal_width_pre_debug_literals', protected_call_flags=max_flags, operation_budget=attempt_steps * 2 ** max_flags)
    saved = {name: getattr(it, name) for name in ('call', 'index', 'setindex', 'getvar')}
    originals = dict(it.g_value.h)
    pcall = it.g_value.get(b'pcall')
    libraryids = {id(v) for v in it.g_value.h.values() if isinstance(v, luatable)} | {id(it.g_value)}
    mutable = {id(it.g_value.get(b'setmetatable'))} | {id(it.g_value.get(b'table').get(n)) for n in (b'insert', b'move', b'clear', b'sort', b'remove')}
    initialcounter = counter['remaining']
    total = 0
    cfgwork = 0
    images = {}
    try:
        for flags in itertools.product((False, True), repeat=max_flags):
            model = environment_type()
            it.g_value.h.clear()
            it.g_value.h.update(originals)
            it.g_value.h.update(model.globals)
            memo = {id(it): it, id(it.g_value): it.g_value}
            for v in originals.values():
                if isinstance(v, luatable):
                    memo[id(v)] = v
            current, currenttables, currentkey = copy.deepcopy((entry, tables, keycode), memo)
            tableids = {id(t) for t in currenttables}
            flagiter = iter(flags)
            usedflags = []
            found = []
            substitutions = []
            row = {'protected_call_outcomes': list(flags), 'status': 'blocked'}
            result['attempts'].append(row)
            counter['remaining'] = attempt_steps

            def codes(fn):
                return [t for v in capture_values(fn) if isinstance(v, luatable) for t in code_tables(v)]

            def call(fn, args):
                if id(fn) in mutable and any((id(v) in libraryids for v in args)):
                    raise unsupported('constructor model mutates global/library state')
                if fn is pcall and args and isinstance(args[0], luafunction) and (args[0].body == entry.body):
                    try:
                        value = next(flagiter)
                    except stopiteration:
                        raise unsupported('environment-model protected-call domain exhausted')
                    usedflags.append(value)
                    return [value]
                if isinstance(fn, luafunction) and fn is not current and (fn.body == entry.body):
                    imageset = codes(fn)
                    if not imageset:
                        raise unsupported('unidentified application closure invocation')
                    if any((t is currentkey for t in imageset)):
                        substitutions.append('xor_prefix')
                        return [key]
                    if any((id(t) not in tableids for t in imageset)):
                        raise unsupported('uncaptured application closure invocation')
                value = saved['call'](fn, args)
                if len(value) == 1 and isinstance(value[0], luafunction) and (value[0].body == entry.body):
                    imageset = codes(value[0])
                    if imageset and all((id(t) not in tableids for t in imageset)):
                        found.append((value[0], imageset))
                        raise captured_type()
                return value

            def index(obj, k):
                if obj is it.g_value:
                    if not isinstance(k, bytes) or (k.decode('ascii', errors='replace') not in safe_globals | {'_G', '_ENV'} and k not in model.globals):
                        raise unsupported('unmodeled constructor global access')
                return saved['index'](obj, k)

            def setindex(obj, k, value):
                if id(obj) in libraryids:
                    raise unsupported('constructor model mutates global/library state')
                return saved['setindex'](obj, k, value)

            def getvar(sc, name):
                if it.lookup(sc, name) is None:
                    return index(it.g_value, name.encode())
                return saved['getvar'](sc, name)
            try:
                it.call = call
                it.index = index
                it.setindex = setindex
                it.getvar = getvar
                try:
                    it.call(current, [])
                except captured_type:
                    pass
                if len(found) != 1 or substitutions != ['xor_prefix'] or len(usedflags) != max_flags:
                    raise unsupported('incomplete environment-model constructor path')
                inner, innertables = found[0]
                data = [lua_table_to_json(t) for t in innertables]
                digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
                images.setdefault(digest, (inner, innertables))
                row.update(status='nonempty_image', prototype_sha256=digest)
            except exception as error:
                row['blocked_by'] = type(error).__name__ + ': ' + str(error)[:250]
            finally:
                row.update(steps=attempt_steps - max(counter['remaining'], 0), used_protected_call_outcomes=usedflags, key_substitutions=len(substitutions), model_events=list(model.events))
                total += row['steps']
                for name, value in saved.items():
                    setattr(it, name, value)
        result['constructor_steps'] = total
        if len(images) != 1:
            result['blocked_by'] = 'environment model did not produce one unique child image'
            return result
        digest, (inner, innertables) = next(iter(images.items()))
        it.g_value.h.clear()
        it.g_value.h.update(originals)
        counter['remaining'] = 12000000
        try:
            innercfg = recover_cfg(it, inner, innertables)
        finally:
            cfgwork = 12000000 - max(counter['remaining'], 0)
        result['child_cfg_steps'] = cfgwork
        from .v2source import emit
        from .sourcecleanup import cleanup
        from .exportsource import render, banner
        lifted = emit(innercfg)
        source = lifted.pop('source')
        source, readability = cleanup(source, standard_globals=True)
        source = render(source)[0][len(banner):]
        prefix = 'v2-keyed-model'
        output = path_value(output)
        artifacts = {prefix + '-cfg.json': json.dumps(innercfg, indent=2) + '\n', prefix + '-disassembly.txt': render_cfg(innercfg), prefix + '-candidate.lua': source}
        for name, value in artifacts.items():
            (output / name).write_text(value)
        result['artifacts'] = list(artifacts)
        result['images'] = [{'prototype_sha256': digest, 'decoded_instructions': innercfg['decoded_instructions'], 'serialized_instructions': innercfg['total_serialized_instructions'], 'recovery_complete': False, 'source': lifted, 'readability': readability}]
        result['status'] = 'keyed_source_candidate'
    except exception as error:
        result['blocked_by'] = type(error).__name__ + ': ' + str(error)[:350]
    finally:
        for name, value in saved.items():
            setattr(it, name, value)
        it.g_value.h.clear()
        it.g_value.h.update(originals)
        counter['remaining'] = initialcounter - total - cfgwork
    return result
