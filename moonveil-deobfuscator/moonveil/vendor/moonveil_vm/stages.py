from builtins import Exception as exception
import re, base64
from .lparse import parse
from .lemit import b_fn
from .passes import walk, fold
from . import resolve, detect
from .strdec import mk

def front(src):
    ast = parse(src)
    resolve.xors_value.clear()
    resolve.xors_value.update(detect.xor_aliases(ast))
    sd = detect.find_strdec(ast, resolve.xors_value)
    b64 = detect.find_b64(ast)
    if not sd or not b64:
        raise exception('string decoder or base64 function not found')
    ast = walk(ast, fold)
    ast, _ = resolve.resolve_block(ast, {})
    ast = walk(ast, fold)
    ast = walk(ast, mk(sd))
    return (ast, sd, b64)

def payload_of(ast, b64):
    text = b_fn([ast[-1]])
    m = re.search(re.escape(b64) + "\\('([A-Za-z0-9+/=]+)'\\)", text)
    if not m:
        raise exception('payload not found')
    return base64.b64decode(m.group(1) + '==')
