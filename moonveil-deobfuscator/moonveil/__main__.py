from builtins import Exception as exception, RuntimeError as runtimeerror
import argparse
import concurrent.futures
import json
import os
from pathlib import Path as path_value
import subprocess
import sys
import tempfile


def worker(args):
    from .core import analyze
    report = analyze(args.input, args.output, args.max_bytes)
    print(json.dumps(report))
    return 0


def destinations(parser, root, files, output):
    from .exportsource import filename
    if output is None:
        targets = [file.with_name(filename(file.name)) for file in files]
    else:
        destination = path_value(output).resolve()
        if root.is_dir() and not destination.is_dir():
            parser.error('for multiple inputs, -o must name an existing directory')
        if destination.is_dir():
            targets = [destination / filename(file.name) for file in files]
        else:
            targets = [destination]
    inputs = {os.path.normcase(str(file.resolve())) for file in files}
    seen = set()
    for target in targets:
        name = os.path.normcase(str(target.resolve()))
        if name in inputs:
            parser.error('output must not overwrite an input script')
        if name in seen:
            parser.error('output filenames collide; omit -o to write beside each input')
        if not target.parent.is_dir():
            parser.error('output parent directory must already exist; no folders are created')
        if target.exists() and not target.is_file():
            parser.error('output path is not a regular file')
        seen.add(name)
    return list(zip(files, targets))


def main():
    parser = argparse.ArgumentParser(description='MoonVeil readable payload recovery. Writes only the deobfuscated file; equivalence is not certified.')
    parser.add_argument('input', help='Lua file or directory (recursively scanned)')
    parser.add_argument('-o', '--output', help='output file for one input, or an existing directory; default: beside each input')
    parser.add_argument('--timeout', type=float, default=90, help='wall-clock seconds per input (default 90)')
    parser.add_argument('--workers', type=int, default=1, help='parallel file workers (1-4)')
    parser.add_argument('--max-bytes', type=int, default=3000000, help='maximum input size (default 3 MB)')
    parser.add_argument('--require-full', action='store_true', help='exit 3 unless every input is fully recovered; candidates do not certify equivalence')
    parser.add_argument('--_worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args._worker:
        if args.output is None:
            parser.error('internal worker requires an output directory')
        return worker(args)
    root = path_value(args.input).resolve()
    if not root.exists() or not (root.is_file() or root.is_dir()):
        parser.error('input must be an existing file or directory')
    if args.timeout <= 0 or not 1 <= args.workers <= 4 or args.max_bytes <= 0:
        parser.error('invalid resource limit')
    files = sorted(root.rglob('*.lua')) if root.is_dir() else [root]
    if not files:
        parser.error('no .lua inputs found')
    jobs = destinations(parser, root, files, args.output)

    def process(job):
        file, target = job
        try:
            with tempfile.TemporaryDirectory(prefix='moonveil-') as scratch:
                cmd = [sys.executable, '-m', 'moonveil', str(file), '-o', scratch, '--max-bytes', str(args.max_bytes), '--_worker']
                completed = subprocess.run(cmd, capture_output=True, text=True, timeout=args.timeout)
                if completed.returncode != 0:
                    raise runtimeerror((completed.stderr or completed.stdout)[-1000:])
                report = json.loads(completed.stdout.strip().splitlines()[-1])
                if not isinstance(report, dict):
                    raise runtimeerror('worker returned an invalid result')
                exported = report.get('deobfuscated_output', {}).get('status')
                if exported in ('exported_candidate', 'exported_noop'):
                    candidate = path_value(scratch) / (file.name + '.deobf.txt')
                    if not candidate.is_file():
                        raise runtimeerror('worker did not produce its deobfuscated file')
                    handle, name = tempfile.mkstemp(prefix='.' + target.name + '.', suffix='.tmp', dir=target.parent)
                    temporary = path_value(name)
                    try:
                        with os.fdopen(handle, 'wb') as stream:
                            stream.write(candidate.read_bytes())
                        os.replace(temporary, target)
                    finally:
                        temporary.unlink(missing_ok=True)
                    print('Wrote ' + str(target), flush=True)
                else:
                    print('No readable output: ' + str(file) + ' (' + report.get('status', 'blocked') + ')', flush=True)
                return report
        except subprocess.TimeoutExpired:
            report = {'status': 'timeout', 'recovery_complete': False, 'error': 'per-file wall-clock timeout'}
        except exception as error:
            report = {'status': 'error', 'recovery_complete': False, 'error': str(error)[:1000]}
        print('No readable output: ' + str(file) + ' (' + report['status'] + ')', flush=True)
        return report

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        reports = list(pool.map(process, jobs))
    written = sum(report.get('deobfuscated_output', {}).get('status') in ('exported_candidate', 'exported_noop') for report in reports)
    print('Files written: ' + str(written) + '/' + str(len(reports)))
    if args.require_full and not all(report.get('recovery_complete') is True for report in reports):
        print('Full-recovery gate FAILED: at least one input remains incomplete.')
        return 3
    return 0 if written == len(reports) else 2


if __name__ == '__main__':
    sys.exit(main())
