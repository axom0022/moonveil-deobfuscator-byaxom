from builtins import Exception as exception
import hashlib, json
from pathlib import Path as path_value
from .v2cfg import stepper_type, snapshot, recover_cfg, render_cfg, needchoice, boundary, scripterror
from .v2keys import literal_returns
from .v2source import emit
from .vm import vmlimit, lua_table_to_json
short_attempt = 2000000
short_total = 16000000
extended_total = 100000000

def capture(it, entry, tables, cfg, output, counter, *, max_attempts=20):
    from .v2 import capture_values, code_tables
    from .vendor.moonveil_vm.luai import luatable
    output = path_value(output)
    result = {'status': 'not_applicable', 'recovery_complete': False, 'attempts': [], 'images': [], 'artifacts': [], 'host_api_calls_executed': 0, 'limitations': ['Literal key enumeration explores possible CFG returns, not actual environment semantics.', 'A nonempty structural decode is a key hypothesis, not proof of the intended environment or payload.', 'No constructed application entry or emitted source is executed by this stage.', 'Constructor attempts have separate short/extended budgets; probes and child CFG analyses are reported separately.']}
    keyset = set()
    provenance = []
    for proto in cfg.get('prototypes', []):
        if len(proto['instructions']) < 2:
            continue
        found = literal_returns(proto, max_states=6000, max_keys=32)
        keys = [bytes.fromhex(k) for k in found['keys'] if 8 <= len(bytes.fromhex(k)) <= 256]
        if keys:
            keyset.update(keys)
            provenance.append({'prototype': proto['id'], 'candidates': len(keys), 'incomplete': found['incomplete']})
    if not keyset:
        return result
    result['key_provenance'] = provenance
    root = cfg.get('prototypes', [{}])[0]
    blocked = [r['pc'] for r in root.get('instructions', []) if 'blocked_by' in r]
    if not blocked:
        return result
    snap = snapshot(it, entry, tables)
    result['status'] = 'key_hypotheses_only'
    jobs = []
    probe_steps = 0
    for pc in blocked[:4]:
        counter['remaining'] = short_attempt
        probe = stepper_type(it, snap, tables)
        probe.entry_body = entry.body
        try:
            probe.run(pc)
        except (exception, needchoice, boundary, scripterror):
            pass
        probe_steps += short_attempt - max(counter['remaining'], 0)
        registers = sorted(probe.register_reads)
        if len(registers) <= 3:
            jobs.extend(((pc, r, k) for r in registers for k in sorted(keyset, key=lambda v: (len(v), v))))
    result['probe_steps'] = probe_steps
    seen = set()
    retry = []
    used_total = 0
    child_steps = 0

    def attempt(job, limit, tier):
        nonlocal used_total, child_steps
        pc, register, key = job
        row = {'pc': pc, 'register': register, 'key_hex': key.hex(), 'tier': tier, 'operation_budget': limit}
        result['attempts'].append(row)
        counter['remaining'] = limit
        stepper = stepper_type(it, snap, tables)
        stepper.entry_body = entry.body
        stepper.operation_limit = limit
        try:
            stepper.run(pc, initial_registers={register: key})
            valid = []
            for name, child in stepper.closures:
                for value in capture_values(child):
                    if not isinstance(value, luatable):
                        continue
                    codes = code_tables(value)
                    if not codes:
                        continue
                    data = lua_table_to_json(value)
                    digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
                    if digest in seen:
                        continue
                    seen.add(digest)
                    valid.append((child, codes, data, digest))
            row['status'] = 'nonempty_image' if valid else 'no_nonempty_image'
        except (exception, needchoice, scripterror) as error:
            row['status'] = 'blocked'
            row['blocked_by'] = type(error).__name__ + ': ' + str(error)[:250]
            if isinstance(error, vmlimit) or 'operation limit' in str(error):
                retry.append(job)
            valid = []
        used = limit - max(counter['remaining'], 0)
        row['steps'] = used
        used_total += used
        for child, codes, data, digest in valid:
            index = len(result['images']) + 1
            prefix = 'v2-keyed-' + str(index)
            filename = prefix + '-proto.json'
            (output / filename).write_text(json.dumps(data, indent=2) + '\n')
            result['artifacts'].append(filename)
            counter['remaining'] = 12000000
            inner = recover_cfg(it, child, codes)
            steps = 12000000 - max(counter['remaining'], 0)
            child_steps += steps
            filename = prefix + '-cfg.json'
            (output / filename).write_text(json.dumps(inner, indent=2) + '\n')
            result['artifacts'].append(filename)
            filename = prefix + '-disassembly.txt'
            (output / filename).write_text(render_cfg(inner))
            result['artifacts'].append(filename)
            image = {'key_hex': key.hex(), 'prototype_sha256': digest, 'decoded_instructions': inner['decoded_instructions'], 'serialized_instructions': inner['total_serialized_instructions'], 'cfg_steps': steps, 'recovery_complete': False}
            try:
                source = emit(inner)
                text = source.pop('source')
                filename = prefix + '-candidate.lua'
                header = '-- KEY-HYPOTHESIS SOURCE CANDIDATE; NOT EQUIVALENCE-PROVEN.\n-- Key-dependent child only; environment-check bootstrap is not included.\n'
                (output / filename).write_text(header + text)
                result['artifacts'].append(filename)
                image['source'] = source
                result['status'] = 'keyed_source_candidate'
            except exception as error:
                image['source_blocked_by'] = type(error).__name__ + ': ' + str(error)[:300]
            result['images'].append(image)
            if result['status'] != 'keyed_source_candidate':
                result['status'] = 'keyed_cfg_partial'
        return used
    short_used = 0
    for job in jobs:
        if len(result['attempts']) >= max_attempts or short_used >= short_total:
            result['attempt_limit_reached'] = True
            break
        short_used += attempt(job, min(short_attempt, short_total - short_used), 'short')
    extended_used = 0
    if not result['images']:
        ordered = sorted(set(retry), key=lambda j: (len(j[2]) < 32, len(j[2]), j))
        for job in ordered:
            if len(result['attempts']) >= max_attempts or extended_used >= extended_total:
                break
            extended_used += attempt(job, extended_total - extended_used, 'extended')
            if result['images']:
                break
    result.update(key_attempt_steps=used_total, short_attempt_steps=short_used, extended_attempt_steps=extended_used, child_cfg_steps=child_steps, key_attempt_budget=short_total + extended_total)
    return result
