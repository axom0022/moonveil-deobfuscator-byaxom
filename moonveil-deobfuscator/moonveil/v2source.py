import re
from .vendor.moonveil_vm.lparse import parse
from .vendor.moonveil_vm.lemit import b_fn, e_fn
from .vendor.moonveil_vm import structure
from .v2cfg import unsupported

def emit(cfg):
    if cfg.get('discovery_errors'):
        raise unsupported('prototype discovery errors')
    if len(cfg.get('prototypes', [])) != 1:
        raise unsupported('nested source emission requires closure/capture binding')
    proto = cfg['prototypes'][0]
    if any((not r.get('dominance_verified') for r in proto.get('normalization', []))):
        raise unsupported('constant decoding stub dominance is unproven')
    from copy import deepcopy
    proto = deepcopy(proto)
    by_pc = {row['pc']: row for row in proto['instructions']}
    reachable = set()
    todo = [1]

    def successors(flow):
        if flow['kind'] == 'next':
            return [flow['target']]
        if flow['kind'] == 'branch':
            return successors(flow['yes']) + successors(flow['no'])
        return []
    while todo:
        pc = todo.pop()
        if pc in reachable:
            continue
        if pc not in by_pc or 'flow' not in by_pc[pc]:
            raise unsupported('semantic CFG has reachable blocked instructions')
        reachable.add(pc)
        todo.extend(successors(by_pc[pc]['flow']))
    if any((row.get('contextual_types') and (not row.get('contextual_types_verified')) for row in proto['instructions'])):
        raise unsupported('contextual register type facts are unverified')
    proto['instructions'] = [row for row in proto['instructions'] if row['pc'] in reachable]
    from .sourcecleanup import walk, scalar

    def flow_nodes(node):
        yield node
        if node['kind'] == 'branch':
            yield from flow_nodes(node['yes'])
            yield from flow_nodes(node['no'])
    parsed = [parse(text) for row in proto['instructions'] for node in flow_nodes(row['flow']) for text in node.get('statements', [])]
    reads = sum((n == ('name', 'top') for b in parsed for n in walk(b))) - sum((t == ('name', 'top') for b in parsed for s in walk(b) if s and s[0] == 'assign' for t in s[1]))
    expressions = [node.get('condition', '') + ' ' + ', '.join(node.get('values', []) + node.get('arguments', [])) for row in proto['instructions'] for node in flow_nodes(row['flow'])]
    if reads == 0 and (not any((re.search('\\btop\\b', text) for text in expressions))):
        for row in proto['instructions']:
            for node in flow_nodes(row['flow']):
                node['statements'] = [text for text in node.get('statements', []) if not (len(parse(text)) == 1 and parse(text)[0][0] == 'assign' and (parse(text)[0][1] == [('name', 'top')]) and all((scalar(v)[0] for v in parse(text)[0][2])))]
    regs = set()
    targets = set()
    pcs = {row['pc'] for row in proto['instructions']}
    lines = []

    def rename(n, pc):
        if isinstance(n, tuple):
            if n and n[0] == 'local':
                return ('local', [rename(('name', v), pc)[1] for v in n[1]], rename(n[2], pc))
            if n and n[0] == 'index' and (n[1] == ('name', 'R')) and (n[2][0] == 'num'):
                k = int(n[2][1])
                if k < 0 or k > 1000:
                    raise unsupported('register index outside source emission bounds')
                regs.add(k)
                return ('name', 'r' + str(k))
            if n and n[0] == 'name':
                name = n[1]
                if name in ('R', 'U', 'top', 'varargs'):
                    raise unsupported('dynamic frame/capture reference: ' + name)
                if name.startswith('closure_'):
                    raise unsupported('unbound application closure')
                if re.fullmatch('_(?:t|ret|seq|table|iter)\\d+(?:_\\d+)?', name):
                    return ('name', 'p' + str(pc) + name)
            return tuple((rename(v, pc) for v in n))
        if isinstance(n, list):
            return [rename(v, pc) for v in n]
        return n

    def statement(text, pc, indent):
        if text.startswith('--'):
            raise unsupported('unlifted closure marker')
        return b_fn(rename(parse(text), pc), indent).rstrip('\n')

    def expr(text, pc):
        return e_fn(rename(parse('return ' + text)[0][1][0], pc))

    def flow(node, pc, indent=0):
        pad = '  ' * indent
        for text in node.get('statements', []):
            lines.append(statement(text, pc, indent))
        kind = node['kind']
        if kind == 'branch':
            lines.append(pad + 'if ' + expr(node['condition'], pc) + ' then')
            flow(node['yes'], pc, indent + 1)
            lines.append(pad + 'else')
            flow(node['no'], pc, indent + 1)
            lines.append(pad + 'end')
        elif kind == 'next':
            target = node['target']
            if target not in pcs:
                raise unsupported('CFG edge outside decoded instruction range')
            targets.add(target)
            lines.append(pad + 'goto L' + str(target))
        elif kind == 'return':
            lines.append(pad + 'return ' + ', '.join((expr(v, pc) for v in node['values'])))
        elif kind == 'error':
            lines.append(pad + 'error(' + ', '.join((expr(v, pc) for v in node['arguments'])) + ')')
        else:
            raise unsupported('unknown CFG edge type')
    for row in proto['instructions']:
        lines.append('::L' + str(row['pc']) + '::')
        flow(row['flow'], row['pc'])
    prelude = 'local _ENV = getfenv and getfenv() or _ENV\n'
    if regs:
        prelude += 'local ' + ', '.join(('r' + str(i) for i in sorted(regs))) + '\n'
    from .v2structure import structure as structure_cfg
    graph = {}

    def block(node, pc, name):
        current = {'kind': node['kind'], 'statements': [statement(s, pc, 0) for s in node.get('statements', [])]}
        graph[name] = current
        if node['kind'] == 'branch':
            current.update(condition=expr(node['condition'], pc), yes=name + 'y', no=name + 'n')
            block(node['yes'], pc, name + 'y')
            block(node['no'], pc, name + 'n')
        elif node['kind'] == 'next':
            current['target'] = 'L' + str(node['target'])
        elif node['kind'] == 'error':
            current['terminal'] = 'error(' + ', '.join((expr(s, pc) for s in node['arguments'])) + ')'
        else:
            current['terminal'] = 'return ' + ', '.join((expr(s, pc) for s in node['values']))
    for row in proto['instructions']:
        block(row['flow'], row['pc'], 'L' + str(row['pc']))
    from .v2const import optimize
    optimization = optimize(graph, 'L1')

    def follow(name):
        seen = set()
        while name in graph and graph[name]['kind'] == 'next' and (not graph[name]['statements']) and (name not in seen):
            seen.add(name)
            name = graph[name]['target']
        return name
    for node in graph.values():
        if node['kind'] == 'next':
            node['target'] = follow(node['target'])
        elif node['kind'] == 'branch':
            node['yes'] = follow(node['yes'])
            node['no'] = follow(node['no'])
    text = prelude + structure_cfg(graph, follow('L1'))
    remaining = 0
    from .v2cleanup import clean
    text, cleanups = clean(text)
    from tree_sitter import Language as language, Parser as parser_value
    import tree_sitter_luau
    if parser_value(language(tree_sitter_luau.language())).parse(text.encode()).root_node.has_error:
        raise unsupported('structured source syntax check failed')
    return {'source': text, 'status': 'cfg_source_candidate', 'recovery_complete': False, 'instructions': len(pcs), 'syntax_valid': True, 'unstructured_labels': remaining, 'scalar_propagation': optimization, 'local_cleanups': cleanups, 'limitations': ['Environment binding and native builtins follow Lua/Luau assumptions.', 'Per-instruction frame inference and source structuring remain unverified.']}
