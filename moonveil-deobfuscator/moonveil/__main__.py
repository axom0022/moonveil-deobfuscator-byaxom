from builtins import Exception as exception, RuntimeError as runtimeerror
import argparse
import concurrent.futures
import json
import os
from pathlib import Path as path_value
import subprocess
import sys

def worker(args):
    from .core import analyze
    report = analyze(args.input, args.output, args.max_bytes, keep_analysis=args.keep_analysis)
    print(json.dumps(report))
    return 0

def main():
    parser = argparse.ArgumentParser(description='MoonVeil partial static recovery. Never promises universal source recovery.')
    parser.add_argument('input', help='Lua file or directory (recursively scanned)')
    parser.add_argument('-o', '--output', default='moonveil-results', help='output directory')
    parser.add_argument('--timeout', type=float, default=90, help='wall-clock seconds per input, including parsing (default 90)')
    parser.add_argument('--workers', type=int, default=1, help='parallel file workers (1-4; parsing uses substantial memory)')
    parser.add_argument('--max-bytes', type=int, default=3000000, help='maximum input size (default 3 MB)')
    parser.add_argument('--require-full', action='store_true', help='exit 3 unless every input is fully recovered; partial output never passes this gate')
    parser.add_argument('--keep-analysis', action='store_true', help='retain diagnostic VM intermediates separately from the branded .deobf.txt source')
    parser.add_argument('--_worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args._worker:
        return worker(args)
    root = path_value(args.input).resolve()
    dest = path_value(args.output).resolve()
    if not root.exists():
        parser.error('input does not exist')
    if args.timeout <= 0 or not 1 <= args.workers <= 4 or args.max_bytes <= 0:
        parser.error('invalid resource limit')
    if root.is_dir() and (dest == root or root in dest.parents):
        parser.error('place output outside the input directory to prevent reprocessing generated files')
    files = sorted(root.rglob('*.lua')) if root.is_dir() else [root]
    if not files:
        parser.error('no .lua inputs found')
    dest.mkdir(parents=True, exist_ok=True)

    def process(file):
        rel = file.relative_to(root) if root.is_dir() else path_value(file.name)
        out = dest / rel.with_suffix('')
        out.mkdir(parents=True, exist_ok=True)
        from .exportsource import clear_export, discard_analysis
        clear_export(file.name, out)
        from .v2artifacts import clean as clean_v2
        clean_v2(out)
        for artifact in ('normalized.lua', 'strings.json', 'recovered-candidate.lua', 'report.json', 'vm-payload.bin', 'vm-proto.json', 'vm-handlers.txt', 'vm-ir.json', 'vm-disassembly.txt', 'vm-candidate.lua', 'key-stage-payload.bin', 'key-stage-proto.json', 'key-stage-ir.json', 'key-stage-disassembly.txt', 'inner-payload.bin', 'inner-proto.json', 'inner-ir.json', 'inner-disassembly.txt', 'inner-candidate.lua', 'v2-proto.json', 'v2-payload.bin', 'v2-machine.txt', 'v2-candidate.lua'):
            (out / artifact).unlink(missing_ok=True)
        cmd = [sys.executable, '-m', 'moonveil', str(file), '-o', str(out), '--max-bytes', str(args.max_bytes), '--_worker']
        if args.keep_analysis:
            cmd.append('--keep-analysis')
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=args.timeout)
            if p.returncode != 0:
                raise runtimeerror((p.stderr or p.stdout)[-1000:])
            r = json.loads(p.stdout.strip().splitlines()[-1])
        except subprocess.TimeoutExpired:
            r = {'status': 'timeout', 'original_source_recovered': False, 'error': 'per-file wall-clock timeout'}
        except exception as e:
            r = {'status': 'error', 'original_source_recovered': False, 'error': str(e)[:1000]}
        if r['status'] in ('timeout', 'error'):
            clear_export(file.name, out)
            if not args.keep_analysis:
                discard_analysis(out)
            r['recovery_complete'] = False
            r['analysis_retained'] = args.keep_analysis
            r['deobfuscated_output'] = {'status': 'not_exported', 'filename': file.name + '.deobf.txt', 'recovery_complete': False, 'blocked_by': r.get('error', 'worker failed')}
        r['input_relative'] = str(rel)
        (out / 'report.json').write_text(json.dumps(r, indent=2) + '\n')
        print(f"{r['status']:16} {rel}  ({r.get('decoded_calls', 0)} decoded string calls)", flush=True)
        return r
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        reports = list(pool.map(process, files))
    counts = {}
    for r in reports:
        counts[r['status']] = counts.get(r['status'], 0) + 1
    exported = sum((r.get('deobfuscated_output', {}).get('status') == 'exported_candidate' for r in reports))
    noops = sum((r.get('deobfuscated_output', {}).get('status') == 'exported_noop' for r in reports))
    (dest / 'summary.json').write_text(json.dumps({'counts': counts, 'source_exports': exported, 'verified_noops': noops, 'handled_inputs': exported + noops, 'inputs': len(reports), 'all_inputs_fully_recovered': all((r.get('recovery_complete') is True for r in reports)), 'files': reports}, indent=2) + '\n')
    print('\nSummary: ' + ', '.join((f'{k}={v}' for k, v in sorted(counts.items()))))
    print(f'Readable source candidates: {exported}/{len(reports)} (not a full-recovery claim)')
    if noops:
        print(f'Verified empty/comment-only inputs: {noops} (separate from readable candidates)')
    print('Results: ' + str(dest))
    if args.require_full and (not all((r.get('recovery_complete') is True for r in reports))):
        print('Full-recovery gate FAILED: at least one input remains incomplete.')
        return 3
    return 2 if any((r['status'] in ('unsupported', 'timeout', 'error') or r.get('deobfuscated_output', {}).get('status') not in ('exported_candidate', 'exported_noop') for r in reports)) else 0
if __name__ == '__main__':
    sys.exit(main())
