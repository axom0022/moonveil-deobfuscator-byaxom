from .operands import infer

def refine(profile, text):
    changes = []
    for block in text.split('=== opcodes ')[1:]:
        header, body = block.split('\n', 1)
        ops = [int(s) for s in header.strip().split(',')]
        for op in ops:
            previous = profile['op_map'].get(op, ('UNKNOWN',))
            bool_rule = infer(body, 'LOADB')
            if bool_rule:
                inferred = bool_rule
            elif previous[0] in ('NAMECALL', 'CONCAT', 'LOADB', 'GETUPVAL', 'SETUPVAL'):
                inferred = infer(body, previous[0]) or ('UNKNOWN',)
            else:
                continue
            if inferred != previous:
                changes.append({'opcode': op, 'previous': previous, 'inferred': inferred})
            profile['op_map'][op] = inferred
    profile['operand_corrections'] = changes
    return profile
