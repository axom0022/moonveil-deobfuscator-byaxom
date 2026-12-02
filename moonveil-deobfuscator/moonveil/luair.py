from .luafront import parse as parse_source


def lower_updates(tree):
    occupied = set()
    def collect(value):
        if isinstance(value, str):
            occupied.add(value)
        elif isinstance(value, (tuple, list)):
            for item in value:
                collect(item)
    collect(tree)
    sequence = [0]
    def fresh():
        while True:
            sequence[0] += 1
            name = '__mv_update_' + str(sequence[0])
            if name not in occupied:
                occupied.add(name)
                return name
    def visit(value):
        if isinstance(value, list):
            return [visit(item) for item in value]
        if not isinstance(value, tuple):
            return value
        if value and value[0] == 'update':
            target, operation, rhs = visit(value[1]), value[2], visit(value[3])
            if target[0] == 'name':
                return ('assign', [target], [('bin', operation, target, rhs)])
            obj, key, old = fresh(), fresh(), fresh()
            slot = ('index', ('name', obj), ('name', key))
            return ('do', [('local', [obj], [target[1]]), ('local', [key], [target[2]]), ('local', [old], [slot]), ('assign', [slot], [('bin', operation, ('name', old), rhs)])])
        return tuple(visit(item) for item in value)
    return visit(tree)


def parse(source):
    return lower_updates(parse_source(source))
