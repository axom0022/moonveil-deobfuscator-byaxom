from .luatext import decode, escaped


def lua(value):
    return escaped(value)


def unlua(spelling):
    return decode(spelling)
