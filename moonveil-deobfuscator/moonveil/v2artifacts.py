import re
from pathlib import Path as path_value
fixed_value = ('v2-proto.json', 'v2-payload.bin', 'v2-machine.txt', 'v2-candidate.lua', 'v2-cfg.json', 'v2-disassembly.txt', 'v2-cfg-candidate.lua')
pattern_value = re.compile('v2-keyed-\\d+-(?:proto\\.json|cfg\\.json|disassembly\\.txt|candidate\\.lua)')

def clean(output):
    output = path_value(output)
    for filename in fixed_value:
        (output / filename).unlink(missing_ok=True)
    for path in output.glob('v2-keyed-*'):
        if path.is_file() and pattern_value.fullmatch(path.name):
            path.unlink(missing_ok=True)
