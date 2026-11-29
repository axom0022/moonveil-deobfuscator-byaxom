import math
from .vendor.moonveil_vm.luai import luatable
from .v2cfg import unsupported

def table(**fields):
    result = luatable()
    for key, value in fields.items():
        result.set(key.encode(), value)
    return result

class environment_type:

    def __init__(self):
        self.events = []
        self.objects = []
        self.dead = set()
        self.services = {}
        self.globals = {b'Instance': table(new=self.new), b'game': table(GetService=self.service), b'Vector3': table(new=self.vector), b'CFrame': table(new=self.frame), b'RaycastParams': table(new=lambda: [table()])}

    def vector(self, *args):
        if len(args) not in (0, 3):
            raise unsupported('model vector requires three scalar coordinates')
        values = args or (0, 0, 0)
        if any((type(v) not in (int, float) or not math.isfinite(v) for v in values)):
            raise unsupported('nonfinite model coordinate')
        return [table(X=values[0], Y=values[1], Z=values[2])]

    def frame(self, *args):
        return self.vector(*args)

    def new(self, kind):
        if kind == b'WorldModel':
            world = table(Raycast=self.raycast, Destroy=self.destroy)
            self.objects.append(world)
            return [world]
        if kind == b'Part':
            part = table()
            self.objects.append(part)
            return [part]
        raise unsupported('unmodeled instance class')

    def service(self, game, name):
        if name != b'ReplicatedStorage':
            raise unsupported('unmodeled service')
        if name not in self.services:
            self.services[name] = table()
        return [self.services[name]]

    def destroy(self, obj):
        if obj not in self.objects:
            raise unsupported('unmodeled destroy target')
        self.dead.add(id(obj))
        self.events.append({'kind': 'destroy'})
        return []

    def raycast(self, world, origin, direction, params):
        if world not in self.objects or id(world) in self.dead:
            raise unsupported('invalid model world')
        if type(params) is not luatable or set(params.h) != {b'IncludeInstances'}:
            raise unsupported('unmodeled raycast parameters')
        objects = params.get(b'IncludeInstances')
        if type(objects) is not luatable or set(objects.h) != set(range(1, len(objects.h) + 1)):
            raise unsupported('unmodeled inclusion filter')
        for value in (origin, direction):
            if type(value) is not luatable or set(value.h) != {b'X', b'Y', b'Z'}:
                raise unsupported('unmodeled ray coordinates')
        best = None
        for part in objects.h.values():
            if part not in self.objects or id(part) in self.dead or part.get(b'Parent') is not world:
                raise unsupported('unmodeled ray target')
            if set(part.h) != {b'Anchored', b'CanCollide', b'Size', b'CFrame', b'Parent'} or part.get(b'Anchored') is not True or part.get(b'CanCollide') is not False:
                raise unsupported('unmodeled block properties')
            center = part.get(b'CFrame')
            size = part.get(b'Size')
            if any((type(v) is not luatable or set(v.h) != {b'X', b'Y', b'Z'} for v in (center, size))):
                raise unsupported('unmodeled block transform')
            low = 0.0
            high = 1.0
            for axis in (b'X', b'Y', b'Z'):
                a = origin.get(axis)
                v = direction.get(axis)
                c = center.get(axis)
                s = size.get(axis)
                if any((type(n) not in (int, float) or not math.isfinite(n) for n in (a, v, c, s))) or s <= 0:
                    raise unsupported('invalid model block extent')
                lo = c - s / 2
                hi = c + s / 2
                if v == 0:
                    if not lo <= a <= hi:
                        low = 2.0
                        break
                else:
                    t1 = (lo - a) / v
                    t2 = (hi - a) / v
                    low = max(low, min(t1, t2))
                    high = min(high, max(t1, t2))
            if low <= high and (best is None or low < best):
                best = low
        if best is None:
            self.events.append({'kind': 'raycast', 'hit': False})
            return [None]
        position = self.vector(*[origin.get(k) + direction.get(k) * best for k in (b'X', b'Y', b'Z')])[0]
        self.events.append({'kind': 'raycast', 'hit': True, 'position': {k.decode(): v for k, v in position.h.items()}})
        return [table(Position=position)]
