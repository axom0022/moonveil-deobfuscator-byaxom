from builtins import ValueError as valueerror
import base64
import binascii
from .luair import parse
from .luaopt import walk, fold
from .luadecoder import mk
from . import vmrecognize


def front(source):
    from .vmmemo import specialized
    original = parse(source)
    aliases = vmrecognize.xor_aliases(original)
    decoder = vmrecognize.find_strdec(original, aliases)
    alphabet = vmrecognize.find_b64(original)
    if decoder is None or alphabet is None:
        raise valueerror('decoder recognition missing or ambiguous')
    constants = walk(original, fold)
    resolved = specialized(constants, aliases)
    normalized = walk(resolved, fold)
    return walk(normalized, mk(decoder)), decoder, alphabet


def payload_of(statements, decoder, max_bytes=4000000):
    if not statements:
        raise valueerror('payload call not found')
    candidates = set()
    for node in vmrecognize.nodes(statements[-1]):
        if node[0] != 'call' or vmrecognize.unparen(node[1]) != ('name', decoder) or len(node[2]) != 1:
            continue
        encoded = vmrecognize.string_value(node[2][0])
        if encoded is None:
            continue
        if len(encoded) > 4 * ((max_bytes + 2) // 3):
            raise valueerror('encoded payload exceeds limit')
        try:
            decoded = base64.b64decode(encoded + b'=' * (-len(encoded) % 4), validate=True)
        except binascii.Error as error:
            raise valueerror('invalid base64 payload') from error
        if len(decoded) > max_bytes:
            raise valueerror('decoded payload exceeds limit')
        candidates.add(decoded)
    if len(candidates) != 1:
        raise valueerror('payload call missing or ambiguous')
    return candidates.pop()
