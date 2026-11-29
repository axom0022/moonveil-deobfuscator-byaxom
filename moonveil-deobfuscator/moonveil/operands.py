import re
ident_value = '[A-Za-z_]\\w*'

def field_aliases(body):
    aliases = {}
    for line in body.splitlines():
        m = re.fullmatch('\\s*(' + ident_value + '(?:\\s*,\\s*' + ident_value + ')*)\\s*=\\s*(.+?)\\s*', line)
        if not m:
            continue
        names = [x.strip() for x in m[1].split(',')]
        reads = [re.fullmatch('(' + ident_value + ')\\[(\\d+)\\]', x.strip()) for x in m[2].split(',')]
        if len(names) != len(reads) or not all(reads):
            continue
        if len({q[1] for q in reads}) != 1:
            continue
        for name, q in zip(names, reads):
            value = (q[1], q[2])
            if name in aliases and aliases[name] != value:
                aliases[name] = None
            else:
                aliases[name] = value
    return aliases

def infer_namecall(body):
    aliases = field_aliases(body)
    matches = []
    pat = '(?m)^\\s*(' + ident_value + ')\\[(' + ident_value + ')\\s*\\+\\s*1\\]\\s*=\\s*(' + ident_value + ')\\s*$\\s*^\\s*\\1\\[\\2\\]\\s*=\\s*\\3\\[(' + ident_value + ')\\]\\s*$'
    for m in re.finditer(pat, body):
        regs, dest, obj, key = m.groups()
        dst = aliases.get(dest)
        k = aliases.get(key)
        if not dst or not k or dst[0] != k[0]:
            continue
        obj_sources = re.findall('(?m)^\\s*' + re.escape(obj) + '\\s*=\\s*' + re.escape(regs) + '\\[(' + ident_value + ')\\]\\s*$', body)
        if len(obj_sources) != 1:
            continue
        src = aliases.get(obj_sources[0])
        if src and src[0] == dst[0]:
            matches.append(('NAMECALL', dst[1], src[1]))
    return matches[0] if len(set(matches)) == 1 else None

def infer_concat(body):
    aliases = field_aliases(body)
    matches = []
    pat = '(?m)^\\s*(' + ident_value + ')\\s*=\\s*(' + ident_value + ')\\[(' + ident_value + ')\\]\\s*$'
    for m in re.finditer(pat, body):
        acc, regs, first = m.groups()
        start = aliases.get(first)
        if not start:
            continue
        loops = []
        for line in body.splitlines():
            match = re.fullmatch('\\s*(' + ident_value + ')\\s*,\\s*(' + ident_value + ')\\s*,\\s*(' + ident_value + ')\\s*=\\s*([^,]+),([^,]+),([^,]+)\\s*', line)
            if not match:
                continue
            names = match.groups()[:3]
            values = [re.sub('\\s+', '', v) for v in match.groups()[3:]]
            if values.count('1') != 1 or values.count(first + '+1') != 1:
                continue
            si = values.index('1')
            ci = values.index(first + '+1')
            ei = 3 - si - ci
            if ei not in (0, 1, 2) or si == ci:
                continue
            if values[ei] not in aliases:
                continue
            loops.append((names[si], names[ci], names[ei], values[ei]))
        if len(loops) != 1:
            continue
        step, counter, endvar, last = loops[0]
        end = aliases.get(last)
        if not end or end[0] != start[0]:
            continue
        iterator = re.search('(?m)^\\s*(' + ident_value + ')\\s*=\\s*' + re.escape(counter) + '\\s*$', body)
        if not iterator:
            continue
        cat = '(?m)^\\s*' + re.escape(acc) + '\\s*=\\s*' + re.escape(acc) + '\\s*\\.\\.\\s*' + re.escape(regs) + '\\[' + re.escape(iterator[1]) + '\\]\\s*$'
        if not re.search(cat, body):
            continue
        outputs = re.findall('(?m)^\\s*' + re.escape(regs) + '\\[(' + ident_value + ')\\[(\\d+)\\]\\]\\s*=\\s*' + re.escape(acc) + '\\s*$', body)
        outputs = set(outputs)
        if len(outputs) != 1:
            continue
        ins, dst = outputs.pop()
        if ins == start[0]:
            matches.append(('CONCAT', dst, start[1], end[1]))
    return matches[0] if len(set(matches)) == 1 else None

def infer_loadb(body):
    pat = '(?m)^\\s*' + ident_value + '\\[(' + ident_value + ')\\[(\\d+)\\]\\]\\s*=\\s*\\1\\[(\\d+)\\]\\s*==\\s*1\\s*$'
    matches = list(re.finditer(pat, body))
    if len(matches) != 1:
        return None
    m = matches[0]
    ins, dst, value = m.groups()
    offsets = re.findall('(?m)^\\s*(' + ident_value + ')\\s*=\\s*\\1\\s*\\+\\s*' + re.escape(ins) + '\\[(\\d+)\\]\\s*$', body)
    if len(offsets) != 1:
        return None
    return ('LOADB', dst, value, offsets[0][1])

def infer_upvalue(body):
    matches = []
    bindings = re.findall('(?m)^\\s*(' + ident_value + ')\\s*=\\s*' + ident_value + '\\[(' + ident_value + ')\\[(\\d+)\\]\\s*\\+\\s*1\\]\\s*$', body)
    for cell, ins, u in bindings:
        cellref = re.escape(cell) + '\\[2\\]\\[' + re.escape(cell) + '\\[3\\]\\]'
        regref = ident_value + '\\[' + re.escape(ins) + '\\[(\\d+)\\]\\]'
        gets = re.findall('(?m)^\\s*' + regref + '\\s*=\\s*' + cellref + '\\s*$', body)
        sets = re.findall('(?m)^\\s*' + cellref + '\\s*=\\s*' + regref + '\\s*$', body)
        matches.extend((('GETUPVAL', a, u) for a in gets))
        matches.extend((('SETUPVAL', a, u) for a in sets))
    return matches[0] if len(matches) == 1 else None

def infer(body, kind):
    return {'CONCAT': infer_concat, 'NAMECALL': infer_namecall, 'LOADB': infer_loadb, 'GETUPVAL': infer_upvalue, 'SETUPVAL': infer_upvalue}[kind](body)
