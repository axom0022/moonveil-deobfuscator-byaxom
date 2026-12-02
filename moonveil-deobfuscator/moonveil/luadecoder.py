from builtins import ValueError as valueerror
from .luastring import lua, unlua


def xdec(data, key):
    if not isinstance(data, bytes) or not isinstance(key, bytes) or not key:
        raise valueerror('byte decoder requires data and a nonempty key')
    return bytes(value ^ key[index % len(key)] for index, value in enumerate(data))


def mk(name):
    def fold(node):
        if not isinstance(node, tuple) or len(node) != 3 or node[0] != 'call' or node[1] != ('name', name):
            return node
        arguments = node[2]
        if len(arguments) != 2 or any(argument[0] != 'str' for argument in arguments):
            return node
        data, key = [unlua(argument[1]) for argument in arguments]
        return ('str', lua(xdec(data, key)))
    return fold
