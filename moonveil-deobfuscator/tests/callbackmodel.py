from builtins import Exception as exception, ValueError as valueerror
from pathlib import Path as path_value
import json, sys, hashlib
from moonveil.stagedvm import construct
from moonveil.cffsource import recover as structure
from moonveil.vendor.moonveil_vm.luai import luatable, scope_type, returnex, luafunction
from moonveil.vendor.moonveil_vm.lparse import parse
from moonveil.vm import bounded_interpreter
from moonveil.v2helpers import install
from moonveil.luatext import decode
from moonveil.vendor.moonveil_vm.strdec import lua

class host_type(luatable):

    def __init__(self, path):
        super().__init__()
        self.path = path

class model_type:

    def __init__(self, it, keyboard=True, descendant=True, character=True, knob=10):
        self.it = it
        self.keyboard = keyboard
        self.descendant = descendant
        self.character = character
        self.knob = knob
        self.objects = {}
        self.events = []
        self.callbacks = []
        self.number = 0
        self.oldindex = it.index
        self.oldset = it.setindex
        self.oldcall = it.call
        self.pairs = it.g_value.get(b'pairs')
        it.index = self.index
        it.setindex = self.set
        it.call = self.call
        it.g_value.get(b'math').set(b'clamp', lambda value, low, high: [min(max(value, low), high)])
        for name in ('game', 'workspace', 'Instance', 'UDim2', 'UDim', 'Vector2', 'Vector3', 'Color3', 'Font', 'Enum', 'Rect', 'CFrame', 'task'):
            it.g_value.set(name.encode(), self.host(name))

    def call(self, fn, args):
        if fn is self.pairs and args and (type(args[0]) is luatable) and (args[0].mt is not None) and (args[0].mt.get(b'__mode') in (b'v', b'vs')):
            state = args[0]
            keys = list(state.h)

            def advance(table, key):
                assert table is state and (not set(table.h) - set(keys))
                for k in keys[0 if key is None else keys.index(key) + 1:]:
                    if k in table.h:
                        return [k, table.get(k)]
                return [None]
            return [advance, state, None]
        return self.oldcall(fn, args)

    def host(self, path):
        if path not in self.objects:
            self.objects[path] = host_type(path)
        return self.objects[path]

    def norm(self, v):
        if isinstance(v, host_type):
            return ['host', v.path]
        if isinstance(v, luafunction):
            return ['callback']
        if isinstance(v, bytes):
            return ['bytes', v.hex()]
        if type(v) in (int, float):
            return float(v)
        if v is None or type(v) is bool:
            return v
        raise valueerror('unknown host model value ' + str(type(v)))

    def method(self, obj, name, args):
        self.events.append(['call', obj.path, name, [self.norm(a) for a in args]])
        if name == 'GetService':
            return [self.host('service.' + args[0].decode())]
        if name in ('WaitForChild', 'FindFirstChild'):
            return [self.host(obj.path + '.' + args[0].decode())]
        if name == 'IsDescendantOf':
            return [self.descendant]
        if name == 'GetPropertyChangedSignal':
            return [self.host(obj.path + '.Changed.' + args[0].decode())]
        if name == 'Connect':
            self.callbacks.append((obj.path, args[0]))
            return [self.host(obj.path + '.Connection')]
        if name == 'wait' and obj.path == 'task':
            return []
        if name in ('new', 'fromRGB', 'fromScale', 'fromOffset'):
            if obj.path == 'Vector3':
                return [sum(args)]
            if obj.path == 'Instance':
                self.number += 1
                return [self.host('instance' + str(self.number) + '.' + args[0].decode())]
            path = obj.path + '.' + name + '(' + json.dumps([self.norm(a) for a in args], separators=(',', ':')) + ')'
            value = self.host(path)
            if obj.path == 'UDim2' and name == 'new':
                for axis, (scale, offset) in zip(('X', 'Y'), (args[:2], args[2:])):
                    unit = self.host(path + '.' + axis)
                    unit.set(b'Scale', scale)
                    unit.set(b'Offset', offset)
                    value.set(axis.encode(), unit)
            return [value]
        raise valueerror('unsupported model method ' + name)

    def index(self, obj, key):
        if not isinstance(obj, host_type):
            return self.oldindex(obj, key)
        name = key.decode()
        self.events.append(['get', obj.path, name])
        if key in obj.h:
            return obj.get(key)
        if name in ('GetService', 'WaitForChild', 'FindFirstChild', 'IsDescendantOf', 'GetPropertyChangedSignal', 'Connect'):

            def method(*args):
                assert args and args[0] is obj
                return self.method(obj, name, list(args[1:]))
            return method
        if name in ('new', 'fromRGB', 'fromScale', 'fromOffset') or (name == 'wait' and obj.path == 'task'):
            return lambda *args: self.method(obj, name, list(args))
        if name == 'KeyboardEnabled':
            return self.keyboard
        if name == 'LookVector':
            return 2
        if name == 'Position' and obj.path == 'workspace.Football':
            return 20
        if name == 'Character' and (not self.character):
            return None
        if name == 'X' and obj.path.endswith('.AbsolutePosition'):
            parent = self.host(obj.path[:-len('.AbsolutePosition')])
            return self.knob if parent.get(b'Name') == b'SliderKnob' else 10
        if name == 'X' and obj.path.endswith('.AbsoluteSize'):
            return 100
        return self.host(obj.path + '.' + name)

    def set(self, obj, key, value):
        if isinstance(obj, host_type):
            self.events.append(['set', obj.path, key.decode(), self.norm(value)])
            obj.set(key, value)
            return
        return self.oldset(obj, key, value)

    def fire(self, suffix, args=()):
        matches = [fn for path, fn in self.callbacks if path.endswith(suffix)]
        assert len(matches) == 1, (suffix, [path for path, fn in self.callbacks])
        return self.it.call(matches[0], list(args))

    def stimulus(self):
        keyboard = self.host('input.keyboard')
        keyboard.set(b'UserInputType', self.host('Enum.UserInputType.Keyboard'))
        keyboard.set(b'KeyCode', self.host('Enum.KeyCode.F'))
        for suffix, args in [('.InputBegan', (keyboard, True)), ('.MouseButton1Click', ()), ('.RenderStepped', ()), ('.Changed.Position', ()), ('.RenderStepped', ()), ('.InputBegan', (keyboard, False)), ('.RenderStepped', ()), ('.MouseButton1Click', ()), ('.RenderStepped', ())]:
            self.events.append(['fire', suffix, [self.norm(a) for a in args]])
            try:
                self.fire(suffix, args)
            except exception:
                print('MODEL FAILED', suffix, 'TAIL', self.events[-15:], flush=True)
                raise

def normalized(node):
    if isinstance(node, tuple):
        if node and node[0] == 'str':
            return ('str', lua(decode(node[1])))
        return tuple((normalized(v) for v in node))
    if isinstance(node, list):
        return [normalized(v) for v in node]
    return node

def run(source, candidate, options=None):
    options = {} if options is None else options
    if candidate:
        it, c = bounded_interpreter(steps=12000000)
        install(it)
        model = model_type(it, **options)
        try:
            it.block(normalized(parse(source)), scope_type())
        except returnex:
            pass
    else:
        text, _ = structure(source)
        it, c, entry, tables = construct(text)
        c['remaining'] = 12000000
        model = model_type(it, **options)
        it.call(entry, [])
    initial = len(model.events)
    model.stimulus()
    return (model.events, initial, 12000000 - c['remaining'])
