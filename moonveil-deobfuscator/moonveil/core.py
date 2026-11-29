from builtins import ArithmeticError as arithmeticerror, AttributeError as attributeerror, Exception as exception, KeyError as keyerror, RecursionError as recursionerror, TypeError as typeerror, UnicodeDecodeError as unicodedecodeerror, ValueError as valueerror
import copy
import hashlib
import json
import re
from pathlib import Path as path_value
from luaparser import ast, astnodes as n_value
from .pure import evaluator, env_type, table_type, closure_type, multi_type, unsupported, stopcall, return_type, first, truth
version_value = '0.16.0'
from .syntax import parse as parse_luau, to_source as luau_source

def children(n):
    if not isinstance(n, n_value.Node):
        return
    for k, v in vars(n).items():
        if k.startswith('_') or k == 'comments':
            continue
        if isinstance(v, n_value.Node):
            yield (k, None, v)
        elif isinstance(v, list):
            for i, x in enumerate(v):
                if isinstance(x, n_value.Node):
                    yield (k, i, x)

def walk(n):
    yield n
    for _, _, c in children(n):
        yield from walk(c)

def quoted_spans(s):
    i = 0
    start = 0
    while i < len(s):
        end = None
        if s.startswith('--', i):
            m = re.match('\\[(=*)\\[', s[i + 2:])
            if m:
                close = ']' + m[1] + ']'
                j = s.find(close, i + 2 + len(m[0]))
                end = len(s) if j < 0 else j + len(close)
            else:
                j = s.find('\n', i)
                end = len(s) if j < 0 else j
        elif s[i] in '"\'':
            quote = s[i]
            j = i + 1
            while j < len(s):
                if s[j] == '\\':
                    j += 2
                    continue
                if s[j] == quote:
                    j += 1
                    break
                j += 1
            end = j
        elif s[i] == '[':
            m = re.match('\\[(=*)\\[', s[i:])
            if m:
                close = ']' + m[1] + ']'
                j = s.find(close, i + len(m[0]))
                end = len(s) if j < 0 else j + len(close)
        if end is not None:
            if i > start:
                yield (True, s[start:i])
            yield (False, s[i:end])
            i = end
            start = i
        else:
            i += 1
    if start < len(s):
        yield (True, s[start:])

def normalize(s):
    return ''.join((re.sub('(?<![\\w.])0[bB]([01_]+)', lambda m: str(int(m[1].replace('_', ''), 2)), v) if code else v for code, v in quoted_spans(s)))

def lua_string(data):
    raw = ''.join((chr(b) if 32 <= b < 127 and b not in (34, 92) else '\\"' if b == 34 else '\\\\' if b == 92 else '\\%03d' % b for b in data))
    return n_value.String(s=data, raw=raw, delimiter=n_value.StringDelimiter.DOUBLE_QUOTE)

def literal(n):
    if isinstance(n, (n_value.String, n_value.Number, n_value.TrueExpr, n_value.FalseExpr, n_value.Nil)):
        return True
    return type(n).__name__ == 'UMinusOp' and isinstance(n.operand, n_value.Number)

def serial(data):
    try:
        text = data.decode('utf-8')
    except unicodedecodeerror:
        text = None
    import base64
    return {'text': text, 'base64': base64.b64encode(data).decode(), 'length': len(data)}

def object_model(tree, ev):
    if len(tree.body.body) != 1 or not isinstance(tree.body.body[0], n_value.Return):
        raise unsupported('not a recognized table wrapper')
    vals = tree.body.body[0].values
    if len(vals) != 1 or not isinstance(vals[0], n_value.Invoke) or (not isinstance(vals[0].source, n_value.Table)):
        raise unsupported('not a recognized table wrapper')
    inv = vals[0]
    obj = table_type()
    i = 1
    for f in inv.source.fields:
        if f.key is None:
            k = i
            i += 1
        elif isinstance(f.key, n_value.Name):
            k = f.key.id
        else:
            k = first(ev.expr(f.key, ev.root))
        try:
            obj[k] = first(ev.expr(f.value, ev.root))
        except (unsupported, typeerror, valueerror, arithmeticerror):
            obj[k] = None
    if inv.args and isinstance(inv.args[0], n_value.Table):
        fn = obj.get(inv.func.id)
        if not isinstance(fn, closure_type):
            raise unsupported('missing permutation helper')
        args = [obj] + ev.exprs(inv.args, ev.root)
        ev.no_calls = True
        try:
            ev.call(fn, args)
        except stopcall:
            pass
        finally:
            ev.no_calls = False
        names = [f.value.s.decode() for f in inv.args[0].fields if isinstance(f.value, n_value.String)]
        if not names or not all((name in obj for name in names)):
            raise unsupported('incomplete field permutation')
    return (obj, inv)

def initialize_decoders(obj, tree, ev):
    keys = []
    for n in walk(tree):
        if not isinstance(n, n_value.Assign):
            continue
        for target, value in zip(n.targets, n.values):
            if not (isinstance(target, n_value.Index) and target.notation == n_value.IndexNotation.DOT and isinstance(target.value, n_value.Name) and isinstance(value, n_value.Invoke) and isinstance(value.source, n_value.Name)):
                continue
            if target.value.id == value.source.id and target.idx.id == value.func.id and (not value.args):
                if target.idx.id not in keys:
                    keys.append(target.idx.id)
    done = []
    for k in keys:
        fn = obj.get(k)
        if not isinstance(fn, closure_type):
            continue
        saved = ev.remaining
        ev.remaining = min(saved, 250000)
        try:
            value = first(ev.call(fn, [obj]))
            if isinstance(value, closure_type):
                obj[k] = value
                done.append(k)
        except (unsupported, typeerror, valueerror, arithmeticerror, keyerror, attributeerror, recursionerror):
            pass
        finally:
            ev.remaining = saved
    return done

def decode_calls(tree, obj, ev, max_calls=3000):
    results = []
    failures = {}
    attempts = 0
    roots = set()
    for node in tree.body.body:
        if isinstance(node, n_value.Return):
            for value in node.values:
                if isinstance(value, n_value.Invoke) and isinstance(value.source, n_value.Table):
                    roots.update((id(f.value) for f in value.source.fields if isinstance(f.value, n_value.AnonymousFunction)))

    def rewrite(n, context=None):
        nonlocal attempts
        if isinstance(n, n_value.AnonymousFunction):
            if id(n) in roots:
                context = n.args[0].id if n.args and isinstance(n.args[0], n_value.Name) else None
            elif any((isinstance(a, n_value.Name) and a.id == context for a in n.args)):
                context = None
        for k, i, c in list(children(n)):
            v = rewrite(c, context)
            if i is None:
                setattr(n, k, v)
            else:
                getattr(n, k)[i] = v
        method = None
        receiver = None
        if isinstance(n, n_value.Call) and isinstance(n.func, n_value.Index) and isinstance(n.func.value, n_value.Name) and (n.func.notation == n_value.IndexNotation.DOT):
            method = n.func.idx.id
            receiver = n.func.value.id
        elif isinstance(n, n_value.Invoke) and isinstance(n.source, n_value.Name):
            method = n.func.id
            receiver = n.source.id
        if method and receiver == context and (context is not None) and n.args and all((literal(a) for a in n.args)) and (method in obj) and (attempts < max_calls):
            attempts += 1
            env = env_type(ev.root)
            env.data[receiver] = obj
            saved = ev.remaining
            ev.remaining = 150000
            try:
                value = first(ev.expr(n, env))
                if isinstance(value, bytes) and len(value) <= 2000000:
                    results.append({'method': method, 'expression': ast.to_lua_source(n)[:500], **serial(value)})
                    return lua_string(value)
                if isinstance(value, (int, float)) and (not isinstance(value, bool)) and (abs(value) < 2 ** 53):
                    return n_value.Number(n=value)
            except (unsupported, typeerror, valueerror, arithmeticerror, keyerror, attributeerror, recursionerror) as e:
                msg = type(e).__name__ + ': ' + str(e)[:160]
                failures[msg] = failures.get(msg, 0) + 1
            finally:
                ev.remaining = saved
        if type(n).__name__ == 'OrLoOp' and isinstance(n.left, n_value.Index) and isinstance(n.right, (n_value.String, n_value.Number)):
            receivers = {context} if context is not None else set()
            for receiver in receivers:
                env = env_type(ev.root)
                env.data[receiver] = obj
                try:
                    v = first(ev.expr(n.left, env))
                    if v == (n.right.s if isinstance(n.right, n_value.String) else n.right.n):
                        return n.right
                except (unsupported, typeerror, valueerror, arithmeticerror, attributeerror):
                    pass
        return n
    return (rewrite(tree), results, failures, attempts)

def unfold(fn, max_steps=500):
    if any((getattr(n, '_luau_continue', False) or getattr(n, '_compound_op', None) for n in walk(fn))):
        return None
    stmts = fn.body.body
    loop_at = next((i for i, x in enumerate(stmts) if isinstance(x, (n_value.Repeat, n_value.While))), None)
    if loop_at is None or loop_at == 0:
        return None
    init = stmts[loop_at - 1]
    if not (isinstance(init, n_value.Assign) and len(init.targets) == len(init.values) == 1 and isinstance(init.targets[0], n_value.Name) and literal(init.values[0])):
        return None
    state = init.targets[0].id
    ev = evaluator(20000)
    env = env_type(ev.root)
    env.data[state] = first(ev.expr(init.values[0], env))
    out = copy.deepcopy(stmts[:loop_at - 1])
    ended = False

    def val(n):
        if any((isinstance(x, n_value.Name) and x.id != state for x in walk(n))):
            raise unsupported('data-dependent dispatcher')
        if any((isinstance(x, (n_value.Call, n_value.Invoke, n_value.Index)) for x in walk(n))):
            raise unsupported('nonconstant dispatcher')
        return first(ev.expr(n, env))

    def emit(block):
        nonlocal ended
        for st in block.body:
            if isinstance(st, (n_value.If, n_value.ElseIf)):
                b = st
                while b is not None:
                    if isinstance(b, n_value.Block):
                        emit(b)
                        break
                    if truth(val(b.test)):
                        emit(b.body)
                        break
                    b = b.orelse
            elif isinstance(st, n_value.Assign) and any((isinstance(t, n_value.Name) and t.id == state for t in st.targets)):
                if len(st.targets) != len(st.values):
                    raise unsupported('multiple returns in state assignment')
                keep = []
                new = None
                for target, value in zip(st.targets, st.values):
                    if isinstance(target, n_value.Name) and target.id == state:
                        new = val(value)
                    else:
                        if any((isinstance(x, n_value.Name) and x.id == state for x in walk(value))):
                            raise unsupported('state-dependent data')
                        keep.append((target, value))
                env.data[state] = new
                if keep:
                    newst = copy.deepcopy(st)
                    newst.targets = [copy.deepcopy(t) for t, v in keep]
                    newst.values = [copy.deepcopy(v) for t, v in keep]
                    out.append(newst)
            elif isinstance(st, n_value.Return):
                out.append(copy.deepcopy(st))
                ended = True
                return
            else:
                if any((isinstance(x, n_value.Name) and x.id == state for x in walk(st))):
                    raise unsupported('state escapes')
                if isinstance(st, (n_value.While, n_value.Repeat, n_value.Fornum, n_value.Forin, n_value.Break)):
                    raise unsupported('nested loop')
                out.append(copy.deepcopy(st))
            if ended:
                return
    seen = set()
    try:
        for _ in range(max_steps):
            v = env.data[state]
            if v in seen:
                return None
            seen.add(v)
            emit(stmts[loop_at].body)
            if ended:
                break
        else:
            return None
        if not ended:
            return None
    except (unsupported, typeerror, valueerror, arithmeticerror):
        return None
    out.extend(copy.deepcopy(stmts[loop_at + 1:]))
    result = copy.deepcopy(fn)
    result.body.body = out
    return result

def entry_candidate(obj, inv, tree):
    entry_name = None
    if inv.args and len(inv.args) > 1 and isinstance(inv.args[1], n_value.String):
        starter = obj.get(inv.args[1].s.decode())
        if isinstance(starter, closure_type):
            for n in starter.node.body.body:
                if isinstance(n, n_value.Return) and len(n.values) == 1:
                    call = n.values[0]
                    if isinstance(call, n_value.Call) and isinstance(call.func, n_value.Invoke) and (not call.func.args):
                        entry_name = call.func.func.id
    if not entry_name:
        return None
    entry = obj.get(entry_name)
    if not isinstance(entry, closure_type):
        return None
    returns = [n for n in entry.node.body.body if isinstance(n, n_value.Return)]
    if len(returns) != 1 or len(returns[0].values) != 1 or (not isinstance(returns[0].values[0], n_value.AnonymousFunction)):
        return None
    fn = unfold(returns[0].values[0])
    if fn is None:
        return None
    if entry.node.args and isinstance(entry.node.args[0], n_value.Name):
        receiver = entry.node.args[0].id
        if any((isinstance(n, n_value.Name) and n.id == receiver for n in walk(fn))):
            return None
    source = ast.to_lua_source(fn)
    return '-- Recovered entry candidate. Review before execution; not equivalence-proven.\nreturn (' + source + ')(...)\n'

def analyze(path, output, max_bytes=3000000, *, keep_analysis=False):
    path = path_value(path)
    output = path_value(output)
    output.mkdir(parents=True, exist_ok=True)
    from .exportsource import clear_export, export_recovered, discard_analysis, filename
    clear_export(path.name, output)
    from .v2artifacts import clean as clean_v2
    clean_v2(output)
    for name in ('staged-candidate.lua', 'staged-cfg.json', 'staged-disassembly.txt', 'normalized.lua', 'recovered-candidate.lua', 'strings.json', 'vm-payload.bin', 'vm-proto.json', 'vm-handlers.txt', 'vm-ir.json', 'vm-disassembly.txt', 'vm-candidate.lua', 'key-stage-payload.bin', 'key-stage-proto.json', 'key-stage-ir.json', 'key-stage-disassembly.txt', 'inner-payload.bin', 'inner-proto.json', 'inner-ir.json', 'inner-disassembly.txt', 'inner-candidate.lua', 'v2-proto.json', 'v2-payload.bin', 'v2-machine.txt', 'v2-candidate.lua'):
        (output / name).unlink(missing_ok=True)
    size = path.stat().st_size
    data = path.read_bytes() if size <= max_bytes else b''
    report = {'tool': 'moonveil-deobfuscator', 'tool_version': version_value, 'input': path.name, 'sha256': hashlib.sha256(data).hexdigest() if size <= max_bytes else None, 'status': 'unsupported', 'original_source_recovered': False, 'recovery_complete': False, 'vm_devirtualized': False, 'warnings': ['Original comments and identifier names cannot be reconstructed reliably.', 'Normalized output is an analysis intermediate, not proof of devirtualization.', 'No native Lua/Luau runtime or host APIs are used. Helpers and bounded initializer control flow are interpreted in a restricted subset.'], 'artifacts': []}
    report['deobfuscated_output'] = {'status': 'not_exported', 'filename': filename(path.name), 'recovery_complete': False, 'blocked_by': 'Recovery has not produced a readable source candidate.'}
    report['analysis_retained'] = keep_analysis
    source = data.decode('utf-8', errors='replace')
    m = re.search('MoonVeil(?:\\s+Obfuscator)?\\s+(v?\\d+(?:\\.\\d+)+(?:-beta)?)', source[:500], re.I)
    report['detected_version'] = m[1] if m else None
    if size > max_bytes:
        report['error'] = 'input exceeds byte limit'
        (output / 'report.json').write_text(json.dumps(report, indent=2))
        return report
    try:
        tree = parse_luau(source)
        report['syntax'] = {'continue_statements': getattr(tree, '_continue_count', 0), 'compound_assignments': getattr(tree, '_compound_count', 0), 'if_expressions': getattr(tree, '_ifexpr_count', 0), 'parsed': True}
    except exception as e:
        report['error'] = 'parser: ' + str(e)[:500]
        (output / 'report.json').write_text(json.dumps(report, indent=2))
        return report
    from .exportsource import export_noop
    noop = export_noop(path.name, data, output)
    if noop is not None:
        report.update(status='no_executable_input', recovery_complete=True, deobfuscated_output=noop, artifacts=[noop['filename']], warnings=['Original input contains no executable code; output is intentionally banner-only.', 'Verified no-op handling is separate from readable-payload recovery and VM devirtualization.'])
        (output / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
        return report
    ev = evaluator(400000)
    obj = None
    inv = None
    try:
        obj, inv = object_model(tree, ev)
        report['wrapper_fields_resolved'] = len([k for k in obj if isinstance(k, str)])
        report['decoder_builders_initialized'] = initialize_decoders(obj, tree, ev)
        tree, strings, failures, attempts = decode_calls(tree, obj, ev)
        report.update({'decoder_attempts': attempts, 'decoder_failures': failures, 'decoded_calls': len(strings)})
        if strings:
            (output / 'strings.json').write_text(json.dumps(strings, indent=2, ensure_ascii=True) + '\n')
            report['artifacts'].append('strings.json')
            report['status'] = 'partial'
        candidate = entry_candidate(obj, inv, tree)
        if candidate:
            (output / 'recovered-candidate.lua').write_text(candidate)
            report['artifacts'].append('recovered-candidate.lua')
            report['status'] = 'entry_candidate'
            report['warnings'].append('An entry candidate was extracted; runtime equivalence has not been established.')
    except (unsupported, typeerror, valueerror, arithmeticerror, keyerror, attributeerror, recursionerror) as e:
        report['limitation'] = type(e).__name__ + ': ' + str(e)[:300]
        if obj is None:
            from .legacy import recover
            try:
                tree, strings, details = recover(tree)
                report.update(details)
                if strings:
                    (output / 'strings.json').write_text(json.dumps(strings, indent=2, ensure_ascii=True) + '\n')
                    report['artifacts'].append('strings.json')
                    report['status'] = 'partial'
            except (unsupported, typeerror, valueerror, arithmeticerror, keyerror, attributeerror, recursionerror) as legacy_error:
                report['legacy_error'] = str(legacy_error)[:300]
    report['recovery_complete'] = False
    report['vm_devirtualized'] = False
    try:
        normalized = '-- ANALYSIS INTERMEDIATE: may still contain the MoonVeil VM.\n' + luau_source(tree) + '\n'
        (output / 'normalized.lua').write_text(normalized)
        report['artifacts'].append('normalized.lua')
    except exception as e:
        report['format_error'] = str(e)[:200]
    if (report.get('detected_version') or '').startswith('v1.'):
        from .vm import recover as recover_vm
        report['vm_stage'] = recover_vm(source, output)
        vm_artifacts = report['vm_stage'].get('artifacts', [])
        report['artifacts'].extend(vm_artifacts)
        if vm_artifacts and report['status'] == 'unsupported':
            report['status'] = 'partial'
    elif (report.get('detected_version') or '').startswith('2.'):
        from .v2 import recover as recover_v2
        report['vm_stage'] = recover_v2(source, output)
        vm_artifacts = report['vm_stage'].get('artifacts', [])
        report['artifacts'].extend(vm_artifacts)
        if vm_artifacts and report['status'] == 'unsupported':
            report['status'] = 'partial'
    else:
        report['vm_stage'] = {'status': 'unsupported_family', 'recovery_complete': False, 'blocked_by': 'No VM lifter for this wrapper family; decoder output is partial only.'}
    if (report.get('detected_version') or '').startswith('v1.') and (not any(output.glob('*candidate.lua'))) and (output / 'normalized.lua').exists():
        from .cffsource import candidate as recover_control_flow
        try:
            text, details = recover_control_flow((output / 'normalized.lua').read_text())
            (output / 'recovered-candidate.lua').write_text('-- STATIC CONTROL-FLOW SOURCE CANDIDATE; NOT EQUIVALENCE-PROVEN.\n' + text)
            report['artifacts'].append('recovered-candidate.lua')
            report['control_flow_recovery'] = {'status': 'source_candidate', **details}
            report['status'] = 'partial'
        except exception as error:
            report['control_flow_recovery'] = {'status': 'blocked', 'recovery_complete': False, 'blocked_by': type(error).__name__ + ': ' + str(error)[:400]}
    if (report.get('detected_version') or '').startswith('v1.') and (not any(output.glob('*candidate.lua'))):
        from .stagedvm import recover as recover_staged
        report['staged_vm_recovery'] = recover_staged(source, output)
        report['artifacts'].extend(report['staged_vm_recovery'].get('artifacts', []))
        if report['staged_vm_recovery']['status'] == 'source_candidate':
            report['status'] = 'partial'
    from .sourcecleanup import clean_directory
    report['source_cleanup'] = clean_directory(output)
    exported = export_recovered(path.name, output, output)
    report['deobfuscated_output'] = exported
    analysis_artifacts = list(dict.fromkeys(report['artifacts']))
    report['analysis_artifacts'] = analysis_artifacts
    if not keep_analysis:
        discard_analysis(output, analysis_artifacts)
        report['artifacts'] = []

        def mark_diagnostics(node):
            if isinstance(node, dict):
                if isinstance(node.get('artifacts'), list):
                    node['analysis_artifacts'] = node['artifacts']
                    node['artifacts'] = []
                for value in node.values():
                    mark_diagnostics(value)
            elif isinstance(node, list):
                for value in node:
                    mark_diagnostics(value)
        mark_diagnostics(report.get('vm_stage', {}))
        mark_diagnostics(report.get('staged_vm_recovery', {}))
    if exported['status'] == 'exported_candidate':
        report['artifacts'].append(exported['filename'])
    if report['status'] == 'unsupported':
        report['warnings'].append('No verified decoder transform was applied to this variant. Formatting alone is not recovery.')
    if report['status'] != 'entry_candidate':
        report['warnings'].append('Complete VM/control-flow reconstruction is not established for this input.')
    (output / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
    return report
