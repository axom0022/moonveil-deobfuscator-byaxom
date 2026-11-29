from builtins import Exception as exception, SystemExit as systemexit, UnicodeError as unicodeerror, ValueError as valueerror
import hashlib, json, re
from pathlib import Path as path_value
from .sourcecleanup import cleanup, walk, names, resolver_type
from .vendor.moonveil_vm.lparse import parse
from .luatext import decode
from .pretty import block
banner = '--[[\n\ndeobfuscated by Axomic moonveil deobfuscator\n\nour yt channel : https://youtube.com/@axos0022\n\nour discord server : https://discord.gg/Sps39CydcZ\n\n]]\n\n'
fixed_value = ('inner-candidate.lua', 'v2-cfg-candidate.lua', 'v2-candidate.lua', 'vm-candidate.lua', 'recovered-candidate.lua', 'staged-candidate.lua')

def filename(input_name):
    if not input_name or path_value(input_name).name != input_name or '/' in input_name or ('\\' in input_name) or (input_name in ('.', '..')):
        raise valueerror('input name must be a plain filename')
    return input_name + '.deobf.txt'

def validate_locals(tree):
    for n in walk(tree):
        if not n:
            continue
        if n[0] == 'local':
            if any((not re.fullmatch('[vf][1-9][0-9]*', x) for x in n[1])):
                raise valueerror('local identifiers do not satisfy v1/f1 style')
        elif n[0] == 'localfunc':
            if not re.fullmatch('f[1-9][0-9]*', n[1]):
                raise valueerror('function binding does not satisfy f1 style')
        elif n[0] == 'function':
            if any((not re.fullmatch('p[1-9][0-9]*', x) for x in n[1])):
                raise valueerror('parameter identifiers do not satisfy p1 style')
        elif n[0] == 'fornum':
            if not re.fullmatch('v[1-9][0-9]*', n[1]):
                raise valueerror('loop variable does not satisfy v1 style')
        elif n[0] == 'forin':
            if any((not re.fullmatch('v[1-9][0-9]*', x) for x in n[1])):
                raise valueerror('loop bindings do not satisfy v1 style')

def check_source(text):
    from tree_sitter import Language as language, Parser as parser_value
    import tree_sitter_luau
    root = parser_value(language(tree_sitter_luau.language())).parse(text.encode()).root_node
    if root.has_error:
        raise valueerror('export failed independent Lua syntax check')
    comments = []
    pending = [root]
    while pending:
        n = pending.pop()
        if n.type == 'comment':
            comments.append(n)
        pending.extend(n.children)
    if len(comments) != 1 or text.encode()[comments[0].start_byte:comments[0].end_byte].decode() != banner.rstrip():
        raise valueerror('export must contain exactly the requested banner comment')

def render(source):
    if source.lstrip().startswith('-- ANALYSIS INTERMEDIATE'):
        raise valueerror('analysis intermediate is not recovered source')
    cleaned, stats = cleanup(source)
    tree = parse(cleaned)
    if not tree:
        raise valueerror('no recovered executable statements')
    validate_locals(tree)
    resolver = resolver_type(tree)
    resolved = resolver.block(tree, {})
    free = names(resolved) - set(resolver.bindings)
    from collections import Counter as counter_value
    reads = counter_value((n[1] for n in walk(resolved) if n and n[0] == 'name'))
    for statement in walk(resolved):
        if statement and statement[0] == 'assign':
            for target in statement[1]:
                if target[0] == 'name':
                    reads[target[1]] -= 1
    free = {n for n in free if reads[n]}
    if any((re.fullmatch('u[0-9]+|closure_[0-9_]+|__mv_binding_[0-9_]+|__moonveil_adapter_.*', n) or n in ('R', 'U', 'top', 'varargs') for n in free)):
        raise valueerror('unresolved VM frame/capture/closure references remain')
    for n in walk(tree):
        if n and n[0] in ('goto', 'label'):
            raise valueerror('unstructured VM control flow remains')
        if isinstance(n, tuple) and n and (n[0] == 'str'):
            data = decode(n[1])
            if len(data) >= 512:
                raise valueerror('large opaque literal requires review; protected-stage output not exported')
    body = block(tree)
    text = banner + body
    check_source(text)
    return (text, {'syntax_valid': True, 'single_banner_only': True, 'local_names_valid': True, 'cleanup': stats, 'recovery_complete': False, 'equivalence_proven': False, 'limitations': ['Readability checks do not prove full or intended-payload recovery.', 'Global/API field and method identifiers are preserved.', 'Candidate, key, environment, and omitted-bootstrap limitations remain in the recovery report.']})

def export_noop(input_name, data, output):
    try:
        source = data.decode('utf-8', 'strict')
    except unicodeerror:
        return None
    from tree_sitter import Language as language, Parser as parser_value
    import tree_sitter_luau
    root = parser_value(language(tree_sitter_luau.language())).parse(data).root_node
    if root.has_error or any((n.type != 'comment' for n in root.named_children)):
        return None
    try:
        tree = parse(source)
    except exception:
        return None
    if any((s[0] != 'nop' for s in tree)):
        return None
    output = path_value(output)
    output.mkdir(parents=True, exist_ok=True)
    target = output / filename(input_name)
    check_source(banner)
    temporary = target.with_name(target.name + '.tmp')
    temporary.write_text(banner)
    temporary.replace(target)
    return {'status': 'exported_noop', 'input': input_name, 'filename': target.name, 'sha256': hashlib.sha256(banner.encode()).hexdigest(), 'input_sha256': hashlib.sha256(data).hexdigest(), 'input_bytes': len(data), 'input_kind': 'comment_only' if source.strip() else 'empty', 'syntax_valid': True, 'single_banner_only': True, 'local_names_valid': True, 'recovery_complete': True, 'equivalence_proven': True, 'verification': 'Original bytes contain only valid comments/whitespace; independent parsers find no executable statements.', 'limitations': ['No obfuscated executable payload exists in this input. This is not VM devirtualization or an additional readable-payload candidate.']}

def clear_export(input_name, output):
    target = path_value(output) / filename(input_name)
    target.unlink(missing_ok=True)
    target.with_name(target.name + '.tmp').unlink(missing_ok=True)

def discard_analysis(output, artifacts=None):
    from .v2artifacts import clean as clean_v2
    output = path_value(output)
    if artifacts is None:
        clean_v2(output)
        artifacts = ('staged-candidate.lua', 'staged-cfg.json', 'staged-disassembly.txt', 'normalized.lua', 'recovered-candidate.lua', 'strings.json', 'vm-payload.bin', 'vm-proto.json', 'vm-handlers.txt', 'vm-ir.json', 'vm-disassembly.txt', 'vm-candidate.lua', 'key-stage-payload.bin', 'key-stage-proto.json', 'key-stage-ir.json', 'key-stage-disassembly.txt', 'inner-payload.bin', 'inner-proto.json', 'inner-ir.json', 'inner-disassembly.txt', 'inner-candidate.lua')
    for name in artifacts:
        if isinstance(name, str) and path_value(name).name == name and (not name.endswith('.deobf.txt')) and (name != 'report.json'):
            (output / name).unlink(missing_ok=True)

def export_recovered(input_name, analysis, output):
    analysis = path_value(analysis)
    output = path_value(output)
    output.mkdir(parents=True, exist_ok=True)
    destination = output / filename(input_name)
    clear_export(input_name, output)
    result = {'status': 'not_exported', 'input': input_name, 'filename': destination.name, 'recovery_complete': False, 'equivalence_proven': False, 'rejected_candidates': []}
    paths = []
    for name in fixed_value[:2]:
        if (analysis / name).is_file():
            paths.append(analysis / name)
    keyed = sorted(analysis.glob('v2-keyed-*-candidate.lua'))
    if len(keyed) > 1:
        hashes = {hashlib.sha256(p.read_bytes()).hexdigest() for p in keyed}
        if len(hashes) > 1:
            result['rejected_candidates'].append({'candidate': 'v2-keyed-*-candidate.lua', 'reason': 'multiple differing key-hypothesis sources require review'})
            keyed = []
    paths.extend(keyed)
    paths.extend((analysis / name for name in fixed_value[2:] if (analysis / name).is_file()))
    for path in paths:
        try:
            text, checks = render(path.read_text())
            temporary = destination.with_name(destination.name + '.tmp')
            temporary.write_text(text)
            temporary.replace(destination)
            result.update(status='exported_candidate', selected_candidate=path.name, sha256=hashlib.sha256(text.encode()).hexdigest(), **checks)
            result['original_candidate_headers'] = [line for line in path.read_text().splitlines() if line.startswith('--')]
            return result
        except exception as error:
            result['rejected_candidates'].append({'candidate': path.name, 'reason': type(error).__name__ + ': ' + str(error)[:300]})
    result['blocked_by'] = 'No source candidate passed the readability/style gate; no fake deobfuscated script was emitted.'
    return result

def main():
    import argparse
    parser = argparse.ArgumentParser(description='Export readable recovered candidates as branded <input filename>.deobf.txt files.')
    parser.add_argument('input', help='recovery result/candidate tree containing summary.json or manifest.json')
    parser.add_argument('-o', '--output', required=True, help='new destination directory outside the input tree')
    parser.add_argument('--input-name', help='original input filename when exporting one candidate folder')
    args = parser.parse_args()
    root = path_value(args.input).resolve()
    dest = path_value(args.output).resolve()
    if not root.is_dir():
        parser.error('input must be an existing directory')
    if dest.exists() or dest == root or root in dest.parents:
        parser.error('output must be a new directory outside the input tree')
    if args.input_name:
        jobs = [(args.input_name, root, path_value('.'))]
    else:
        if (root / 'summary.json').exists():
            entries = json.loads((root / 'summary.json').read_text())['files']
            key = 'input_relative'
        elif (root / 'manifest.json').exists():
            entries = json.loads((root / 'manifest.json').read_text())['inputs']
            key = 'input'
        else:
            parser.error('supply summary.json, manifest.json, or --input-name')
        jobs = []
        for row in entries:
            rel = path_value(row[key])
            if rel.is_absolute() or '..' in rel.parts:
                parser.error('manifest input paths must be safe relative paths')
            jobs.append((rel.name, root / rel.with_suffix(''), rel.parent))
    dest.mkdir(parents=True)
    results = []
    for name, folder, parent in jobs:
        row = export_recovered(name, folder, dest / parent)
        row['input_relative'] = str(parent / name)
        results.append(row)
    report = {'exported': sum((r['status'] == 'exported_candidate' for r in results)), 'inputs': len(results), 'files': results, 'all_versions_fully_recovered': False, 'note': 'Source files contain only the requested banner comment. Missing/incomplete recoveries produce JSON reasons, not fake source.'}
    (dest / 'export-report.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({'inputs': len(results), 'exported': report['exported'], 'output': str(dest)}))
    return 0 if report['exported'] == len(results) else 3
if __name__ == '__main__':
    raise systemexit(main())
