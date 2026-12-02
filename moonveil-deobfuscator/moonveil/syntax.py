from builtins import ValueError as valueerror
import sys
from .luafront import reader
from . import luaast


def parse(source):
    previous = sys.getrecursionlimit()
    try:
        if previous < 4000:
            sys.setrecursionlimit(4000)
        parser = reader(source, max_depth=450)
        result = luaast.chunk(luaast.from_block(parser.block()))
        result._continue_count = parser.counts['continue']
        result._compound_count = parser.counts['update']
        result._ifexpr_count = parser.counts['ifexp']
        return result
    finally:
        sys.setrecursionlimit(previous)


def to_source(tree):
    from .pretty import block, expr
    previous = sys.getrecursionlimit()
    try:
        if previous < 4000:
            sys.setrecursionlimit(4000)
        if isinstance(tree, luaast.chunk):
            return block(luaast.to_block(tree.body)).rstrip()
        if isinstance(tree, luaast.block):
            return block(luaast.to_block(tree)).rstrip()
        try:
            statement = luaast.to_statement(tree)
        except valueerror:
            return expr(luaast.to_expression(tree))
        return block([statement]).rstrip()
    finally:
        sys.setrecursionlimit(previous)


def to_lua_source(tree):
    return to_source(tree)
