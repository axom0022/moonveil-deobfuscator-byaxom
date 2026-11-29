import argparse
from collections import Counter as counter_value
import json
from pathlib import Path as path_value
from tree_sitter import Language as language, Parser as parser_value
import tree_sitter_luau

def summarize(results, selection, destination):
    results = path_value(results)
    destination = path_value(destination)
    destination.mkdir(parents=True, exist_ok=True)
    summary = json.loads((results / 'summary.json').read_text())
    manifest = json.loads(path_value(selection).read_text())
    expected = {r['path']: r['sha256'] for r in manifest['files']}
    assert len(summary['files']) == len(expected)
    parser = parser_value(language(tree_sitter_luau.language()))
    checks = []
    versions = {}
    for row in summary['files']:
        rel = row['input_relative']
        assert row['sha256'] == expected.pop(rel)
        assert row['recovery_complete'] is False
        out = results / path_value(rel).with_suffix('')
        candidates = ['normalized.lua', 'recovered-candidate.lua', 'vm-candidate.lua', 'inner-candidate.lua', 'v2-candidate.lua', 'v2-cfg-candidate.lua']
        candidates.extend((p.name for p in sorted(out.glob('v2-keyed-*-candidate.lua'))))
        for name in candidates:
            path = out / name
            if path.exists():
                checks.append({'input': rel, 'artifact': name, 'syntax_valid': not parser.parse(path.read_bytes()).root_node.has_error})
        v = rel.split('/')[0]
        s = versions.setdefault(v, {'tested_inputs': 0, 'parsed_inputs': 0, 'results': {}, 'vm_stages': {}, 'complete_recoveries': 0})
        s['tested_inputs'] += 1
        s['parsed_inputs'] += bool(row.get('syntax', {}).get('parsed'))
        for key, value in [('results', row['status']), ('vm_stages', row.get('vm_stage', {}).get('status', 'missing'))]:
            s[key][value] = s[key].get(value, 0) + 1
    assert not expected
    compatibility = {'full_all_version_recovery': False, 'versions': versions, 'syntax_checks': checks, 'vm_stages': dict(counter_value((r.get('vm_stage', {}).get('status') for r in summary['files']))), 'staged_results': dict(counter_value((r.get('vm_stage', {}).get('staged', {}).get('status', 'not_attempted') for r in summary['files'])))}
    for name, data in [('summary.json', summary), ('selection.json', manifest), ('compatibility.json', compatibility)]:
        (destination / name).write_text(json.dumps(data, indent=2) + '\n')
    print(json.dumps({'inputs': len(summary['files']), 'counts': summary['counts'], 'vm_stages': compatibility['vm_stages'], 'syntax_checked': len(checks), 'syntax_invalid': sum((not c['syntax_valid'] for c in checks))}, indent=2))
    return compatibility
if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('results')
    p.add_argument('selection')
    p.add_argument('destination')
    a = p.parse_args()
    summarize(a.results, a.selection, a.destination)
