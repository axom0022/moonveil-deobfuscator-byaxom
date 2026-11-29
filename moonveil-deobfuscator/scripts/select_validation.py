from builtins import OSError as oserror, ValueError as valueerror
import argparse
import hashlib
import json
from pathlib import Path as path_value
import shutil
import subprocess

def select(source, destination, per_version=2):
    source = path_value(source).resolve()
    destination = path_value(destination).resolve()
    if not source.is_dir():
        raise valueerror('MoonVeil directory not found')
    if destination.exists():
        raise valueerror('destination must not exist')
    if per_version < 1:
        raise valueerror('per-version must be positive')
    if source == destination or source in destination.parents:
        raise valueerror('destination must be outside source')
    manifest = {'requested_per_version': per_version, 'selection': 'First distinct-content Lua files in lexicographic filename order; no duplicate substitution.', 'versions': {}, 'files': []}
    try:
        manifest['repository_commit'] = subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True, stderr=subprocess.DEVNULL).strip()
    except (oserror, subprocess.CalledProcessError):
        manifest['repository_commit'] = None
    destination.mkdir(parents=True)
    for version in sorted(source.iterdir()):
        if not version.is_dir():
            continue
        files = sorted(version.glob('*.lua'))
        chosen = []
        hashes = set()
        for path in files:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            if digest in hashes:
                continue
            hashes.add(digest)
            if len(chosen) < per_version:
                chosen.append((path, digest))
        info = {'available_files': len(files), 'distinct_contents': len(hashes), 'selected': len(chosen), 'shortfall': max(0, per_version - len(chosen))}
        manifest['versions'][version.name] = info
        for path, digest in chosen:
            rel = path_value(version.name) / path.name
            target = destination / rel
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(path, target)
            manifest['files'].append({'path': str(rel), 'sha256': digest, 'bytes': path.stat().st_size})
    (destination / 'selection.json').write_text(json.dumps(manifest, indent=2) + '\n')
    return manifest

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('moonveil_directory', type=path_value)
    p.add_argument('destination', type=path_value)
    p.add_argument('--per-version', type=int, default=2)
    a = p.parse_args()
    try:
        m = select(a.moonveil_directory, a.destination, a.per_version)
    except valueerror as e:
        p.error(str(e))
    print(f"Copied {len(m['files'])} distinct samples from {len(m['versions'])} version folders")
    for v, info in m['versions'].items():
        if info['shortfall']:
            print(f"SHORTFALL {v}: {info['selected']}/{a.per_version} distinct samples available")
if __name__ == '__main__':
    main()
