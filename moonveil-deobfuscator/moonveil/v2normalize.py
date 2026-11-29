from builtins import Exception as exception
import hashlib, json, math
from .vm import vmlimit, lua_table_to_json

def propose(it, snap, tables, pc, overrides, entry_body=()):
    from .v2cfg import stepper_type, needchoice, scripterror, unsupported
    from .vendor.moonveil_vm.luai import luatable
    step = stepper_type(it, snap, tables, code_overrides=overrides, constant_rewrites=True)
    step.entry_body = entry_body
    try:
        flow = step.run(pc)
    except vmlimit:
        raise
    except (exception, needchoice, scripterror):
        return None
    if flow['kind'] != 'next' or flow.get('statements') or step.events or step.register_reads or step.closures:
        return None
    base = overrides.get(id(snap['code']), snap['code'])
    image = step.active_code
    if set(image.h) != set(base.h) or flow['target'] not in image.h:
        return None
    changed = []
    for index, row in image.h.items():
        if not isinstance(row, luatable) or row.mt is not None:
            return None
        for key, value in row.h.items():
            if type(key) not in (int, bytes) or not isinstance(value, (bytes, bool, int, float, type(None))):
                return None
            if isinstance(value, float) and (not math.isfinite(value)):
                return None
            if isinstance(value, bytes) and len(value) > 4000000:
                return None
        original = base.get(index)
        if not isinstance(original, luatable):
            return None
        if row.h != original.h:
            changed.append(index)
    target = flow['target']
    if target not in (pc + 1, pc + 2) or set(changed) != {pc, target}:
        return None

    def auxiliary(row):
        return isinstance(row, luatable) and row.mt is None and (len(row.h) <= 1) and all((type(k) in (int, float) or k == b'value' for k in row.h)) and all((type(v) in (bytes, bool, int, float, type(None)) for v in row.h.values()))
    if any((not auxiliary(base.get(k)) for k in range(pc + 1, target))):
        return None
    if step.instruction_reads - {pc, target}:
        return None
    updated = dict(overrides)
    updated[id(snap['code'])] = image
    check = stepper_type(it, snap, tables, code_overrides=updated, constant_rewrites=True)
    check.entry_body = entry_body
    try:
        again = check.run(pc)
    except vmlimit:
        raise
    except (exception, needchoice, scripterror):
        return None
    if again != flow or check.events or check.register_reads or check.closures:
        return None
    if any((check.active_code.get(k).h != row.h for k, row in image.h.items())):
        return None
    data = lua_table_to_json(image)
    record = {'pc': pc, 'targets': sorted(changed), 'next_pc': flow['target'], 'patch_sha256': hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest(), 'register_reads': 0, 'application_events': 0, 'symbolic_choices': 0, 'original_image_unchanged': True, 'dominance_verified': False, 'patches': {str(index): lua_table_to_json(image.get(index)) for index in changed}}
    return (image, flow, record)

def verify_dominance(instructions, records):
    edges = {}
    holes = set()

    def targets(flow):
        if flow['kind'] == 'next':
            return {flow['target']}
        if flow['kind'] == 'branch':
            return targets(flow['yes']) | targets(flow['no'])
        return set()
    for row in instructions:
        if 'flow' not in row:
            holes.add(row['pc'])
            edges[row['pc']] = set()
        else:
            edges[row['pc']] = targets(row['flow'])
    reachable = set()
    todo = [1]
    bad = False
    while todo:
        n = todo.pop()
        if n in reachable:
            continue
        if n not in edges:
            bad = True
            continue
        reachable.add(n)
        todo.extend(edges[n])
    if bad or holes & reachable:
        for record in records:
            record['dominance_blocked_by'] = 'CFG has a reachable hole or unknown target'
        return
    pred = {n: set() for n in reachable}
    for n in reachable:
        for t in edges[n]:
            if t in pred:
                pred[t].add(n)
    dom = {n: {1} if n == 1 else set(reachable) for n in reachable}
    for _ in range(len(reachable) * 2):
        changed = False
        for n in reachable - {1}:
            value = {n} | set.intersection(*(dom[p] for p in pred[n]))
            if value != dom[n]:
                dom[n] = value
                changed = True
        if not changed:
            break
    else:
        return
    for record in records:
        affected = set(record['targets'])
        observers = affected | {row['pc'] for row in instructions if affected.intersection(row.get('instruction_reads', []))}
        bypass = [t for t in sorted(observers) if t != record['pc'] and t in reachable and (record['pc'] not in dom[t])]
        record['dominance_verified'] = not bypass
        if bypass:
            record['bypass_targets'] = bypass
