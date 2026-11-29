from builtins import Exception as exception

class structureerror(exception):
    pass
exit = '$exit'

def structure(graph, entry, *, terminal_exits=False):

    def successors(node):
        kind = node['kind']
        if kind == 'next':
            return [node['target']]
        if kind == 'branch':
            return [node['yes'], node['no']]
        return [exit]
    edges = {n: successors(node) for n, node in graph.items()}
    edges[exit] = []
    reachable = set()
    todo = [entry]
    while todo:
        n = todo.pop()
        if n in reachable:
            continue
        if n not in edges:
            raise structureerror('edge to unknown block ' + str(n))
        reachable.add(n)
        todo.extend(edges[n])
    if len(reachable) > 6000:
        raise structureerror('CFG structuring node limit')
    predecessors = {n: set() for n in reachable}
    for n in reachable:
        for target in edges[n]:
            predecessors[target].add(n)
    dom = {n: {entry} if n == entry else set(reachable) for n in reachable}
    for _ in range(len(reachable) * 2):
        changed = False
        for n in reachable - {entry}:
            new = {n} | set.intersection(*(dom[p] for p in predecessors[n]))
            if dom[n] != new:
                dom[n] = new
                changed = True
        if not changed:
            break
    else:
        raise structureerror('dominator iteration limit')
    loops = {}
    for n in reachable:
        for target in edges[n]:
            if target not in dom[n]:
                continue
            members = {target, n}
            todo = [n] if n != target else []
            while todo:
                v = todo.pop()
                for p in predecessors[v]:
                    if p not in members:
                        members.add(p)
                        todo.append(p)
            loops.setdefault(target, set()).update(members)
    can_exit = {exit}
    todo = [exit]
    while todo:
        n = todo.pop()
        for p in predecessors.get(n, ()):
            if p not in can_exit:
                can_exit.add(p)
                todo.append(p)
    if reachable - can_exit:
        raise structureerror('nonterminating SCC requires explicit loop treatment')
    post = {n: {exit} if n == exit else set(reachable) for n in reachable}
    for _ in range(len(reachable) * 2):
        changed = False
        for n in reachable - {exit}:
            new = {n} | set.intersection(*(post[t] for t in edges[n]))
            if new != post[n]:
                post[n] = new
                changed = True
        if not changed:
            break
    else:
        raise structureerror('postdominator iteration limit')
    ipost = {}
    for n in reachable - {exit}:
        candidates = post[n] - {n}
        closest = [p for p in candidates if all((q == p or p not in post[q] for q in candidates))]
        if len(closest) != 1:
            raise structureerror('nonunique immediate postdominator')
        ipost[n] = closest[0]
    emitted = [0]

    def region(start, stop, allowed, active=(), seen=None, enter=False):
        seen = set() if seen is None else set(seen)
        out = []
        first = True

        def append(lines):
            emitted[0] += len(lines)
            if emitted[0] > 40000:
                raise structureerror('structured output size limit')
            out.extend(lines)
        while start != exit:
            if start not in allowed:
                if active:
                    head, exitnode = active[-1]
                    if start == exitnode:
                        append(['break'])
                        return out
                raise structureerror('edge escapes structured region')
            if start == stop:
                return out
            if active and start == active[-1][0] and (not (first and enter)):
                append(['continue'])
                return out
            if start in seen:
                raise structureerror('unstructured cycle or overlapping region')
            seen.add(start)
            first = False
            if start in loops and all((start != h for h, x in active)):
                members = loops[start]
                exits = {t for n in members for t in edges[n] if t not in members}
                extra = set()
                normal = set(exits)
                if terminal_exits and len(exits) > 1:

                    def returning(n, seen):
                        if n in seen or n in members or n == exit:
                            return None
                        node = graph[n]
                        if node['kind'] in ('return', 'error'):
                            return {n} if node.get('terminal', '').strip() else None
                        result = {n}
                        for target in edges[n]:
                            sub = returning(target, seen | {n})
                            if sub is None:
                                return None
                            result.update(sub)
                        return result
                    for target in exits:
                        sub = returning(target, set())
                        if sub is not None:
                            normal.remove(target)
                            extra.update(sub)
                if len(normal) > 1 or (not normal and (not extra)):
                    raise structureerror('multi-exit natural loop ' + str(start) + ': ' + str(sorted(exits)))
                end = next(iter(normal)) if normal else exit
                append(['while true do'])
                body = region(start, None, members | extra, active + ((start, end),), enter=True)
                append(['  ' + line for line in body])
                append(['end'])
                start = end
                continue
            node = graph[start]
            append(node.get('statements', []))
            kind = node['kind']
            if kind == 'next':
                start = node['target']
                continue
            if kind in ('return', 'error'):
                append([node['terminal']])
                return out
            if kind != 'branch':
                raise structureerror('unknown terminator')
            merge = ipost[start]
            append(['if ' + node['condition'] + ' then'])
            if merge not in allowed and active:
                yes = region(node['yes'], None, allowed, active, seen)
                no = region(node['no'], None, allowed, active, seen)
                append(['  ' + line for line in yes])
                append(['else'])
                append(['  ' + line for line in no])
                append(['end'])
                return out
            yes = region(node['yes'], merge, allowed, active, seen)
            no = region(node['no'], merge, allowed, active, seen)
            append(['  ' + line for line in yes])
            append(['else'])
            append(['  ' + line for line in no])
            append(['end'])
            start = merge
        return out
    lines = region(entry, exit, reachable)
    return '\n'.join(lines) + '\n'
