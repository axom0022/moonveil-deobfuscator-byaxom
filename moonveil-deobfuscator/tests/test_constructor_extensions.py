from builtins import AssertionError as assertionerror, Exception as exception
import json, random, struct, tempfile, unittest
from pathlib import Path as path_value
from unittest.mock import patch
from moonveil.vm import bounded_interpreter, vmlimit
from moonveil.helperdecode import install as install_decoders, _xor, _string
from moonveil.readonlybuffer import install as install_buffer
from moonveil.stagedvm import code_tables, recover
from moonveil.v2cfg import snapshot, stepper_type, unsupported
from moonveil.vendor.moonveil_vm.lparse import parse
from moonveil.vendor.moonveil_vm.luai import scope_type, returnex, luatable, luaerror
from test_staged_replay import setup, base_value

def helper(it, source, scope=None):
    try:
        it.block(parse(source), scope or scope_type())
    except returnex as ex:
        return ex.v[0]
    raise assertionerror('helper source did not return a function')

def decoders():
    it, c = bounded_interpreter(steps=1000000)
    it.g_value.set(b'_G', it.g_value)
    xor = helper(it, _xor)
    sc = scope_type()
    sc.v['xor'] = xor
    decoder = helper(it, _string, sc)
    return (it, c, xor, decoder, sc)

class xorspecializationtests(unittest.TestCase):

    def test_unsigned_xor_matches_interpreted_template(self):
        slow, c, xor, decoder, sc = decoders()
        it, _, fast, _, _ = decoders()
        stats = install_decoders(it)
        pairs = [(0, 0), (0, 255), (255, 255), (4294967295, 123456789), (2147483648, 2147483647)]
        rng = random.Random(14)
        pairs += [(rng.randrange(2 ** 32), rng.randrange(2 ** 32)) for _ in range(24)]
        for a, b in pairs:
            self.assertEqual(slow.call(xor, [a, b]), it.call(fast, [a, b]))
        self.assertEqual(stats['xor_calls'], len(pairs))
        self.assertEqual(stats['recognized_xor_shapes'], 1)

    def test_string_xor_matches_slow_template(self):
        it, c, xor, decoder, sc = decoders()
        data = bytes(range(64))
        key = b'key'
        original = it.call(decoder, [data, key])
        stats = install_decoders(it)
        self.assertEqual(it.call(decoder, [data, key]), original)
        self.assertEqual(stats['string_xor_calls'], 1)

    def test_all_byte_values_roundtrip(self):
        it, c, xor, decoder, sc = decoders()
        stats = install_decoders(it)
        raw = bytes(range(256))
        key = b'\x00\xff\x80abc'
        encoded = it.call(decoder, [raw, key])[0]
        self.assertEqual(it.call(decoder, [encoded, key]), [raw])
        self.assertEqual(stats['string_xor_calls'], 2)

    def test_alpha_renamed_template(self):
        it, _, xor, decoder, sc = decoders()
        text = _xor.replace('f1', 'other').replace('p1', 'left').replace('p2', 'right')
        fn = helper(it, text)
        stats = install_decoders(it)
        self.assertEqual(it.call(fn, [71, 23]), [71 ^ 23])
        self.assertEqual(stats['xor_calls'], 1)

    def test_changed_operator_is_not_accelerated(self):
        it, _, xor, decoder, sc = decoders()
        fn = helper(it, _xor.replace('v4 ~= v2', 'v4 == v2'))
        stats = install_decoders(it)
        expected = it.call(fn, [7, 3])
        self.assertEqual(stats['xor_calls'], 0)
        self.assertNotEqual(expected, [7 ^ 3])

    def test_captured_helper_rebound_after_cache(self):
        it, c, xor, decoder, sc = decoders()
        stats = install_decoders(it)
        self.assertEqual(it.call(decoder, [b'ab', b'x']), [bytes((v ^ 120 for v in b'ab'))])
        sc.v['xor'] = lambda *v: [65]
        self.assertEqual(it.call(decoder, [b'ab', b'x']), [b'AA'])
        self.assertEqual(stats['string_xor_calls'], 1)

    def test_mutated_string_builtin_blocks_shortcut(self):
        it, c, xor, decoder, sc = decoders()
        stats = install_decoders(it)
        it.call(decoder, [b'ab', b'x'])
        it.g_value.get(b'string').set(b'char', lambda *v: [b'?'])
        self.assertEqual(it.call(decoder, [b'ab', b'x']), [b'??'])
        self.assertEqual(stats['string_xor_calls'], 1)

    def test_nonstandard_builtin_at_install_is_not_trusted(self):
        it, c, xor, decoder, sc = decoders()
        it.g_value.get(b'string').set(b'char', lambda *v: [b'?'])
        stats = install_decoders(it)
        self.assertEqual(it.call(decoder, [b'ab', b'x']), [b'??'])
        self.assertEqual(stats['string_xor_calls'], 0)

    def test_global_table_identity_guard(self):
        it, c, xor, decoder, sc = decoders()
        stats = install_decoders(it)
        other = luatable()
        lib = luatable()
        lib.set(b'char', lambda *v: [b'!'])
        lib.set(b'byte', it.g_value.get(b'string').get(b'byte'))
        other.set(b'string', lib)
        sc.v['_G'] = other
        self.assertEqual(it.call(decoder, [b'ab', b'x']), [b'!!'])
        self.assertEqual(stats['string_xor_calls'], 0)

    def test_shape_budget_falls_back(self):
        it, c, xor, decoder, sc = decoders()
        stats = install_decoders(it, max_shapes=0)
        self.assertEqual(it.call(xor, [7, 3]), [4])
        self.assertEqual(stats['xor_calls'], 0)

    def test_empty_key_behavior_not_replaced(self):
        it, c, xor, decoder, sc = decoders()
        stats = install_decoders(it)
        self.assertEqual(it.call(decoder, [b'', b'']), [b''])
        with self.assertRaises(exception):
            it.call(decoder, [b'x', b''])
        self.assertEqual(stats['string_xor_calls'], 0)

class readonlybuffertests(unittest.TestCase):

    def setup_fn(self):
        self.it, _ = bounded_interpreter()
        self.lib = install_buffer(self.it, max_bytes=32)

    def call(self, name, *args):
        return self.it.call(self.lib.get(name.encode()), list(args))

    def test_string_and_length(self):
        value = self.call('fromstring', b'abc\x00')[0]
        self.assertEqual(self.call('len', value), [4])
        self.assertEqual(self.call('tostring', value), [b'abc\x00'])
        self.assertEqual(self.call('readstring', value, 4, 0), [b''])

    def test_signed_unsigned_and_endianness(self):
        value = self.call('fromstring', b'\xff\xfe\xdc\xba\x98')[0]
        self.assertEqual(self.call('readi8', value, 0), [-1])
        self.assertEqual(self.call('readu8', value, 0), [255])
        self.assertEqual(self.call('readu16', value, 1), [56574])
        self.assertEqual(self.call('readi16', value, 1), [-8962])
        self.assertEqual(self.call('readu32', value, 1), [2562383102])
        self.assertEqual(self.call('readi32', value, 1), [2562383102 - 2 ** 32])

    def test_floats(self):
        value = self.call('fromstring', struct.pack('<fd', 1.5, -12.25))[0]
        self.assertEqual(self.call('readf32', value, 0), [1.5])
        self.assertEqual(self.call('readf64', value, 4), [-12.25])

    def test_offset_and_size_validation(self):
        value = self.call('fromstring', b'abc')[0]
        for bad in (-1, 0.5, float('nan'), float('inf'), True, b'0', 10 ** 1000):
            with self.subTest(bad=str(bad)[:25]), self.assertRaises(luaerror):
                self.call('readu8', value, bad)
        for offset, size in [(4, 0), (2, 2), (0, -1), (0, True), (0, 0.1)]:
            with self.assertRaises(luaerror):
                self.call('readstring', value, offset, size)

    def test_type_and_allocation_limits(self):
        for value in (b'a' * 33, 'abc', luatable()):
            with self.assertRaises(luaerror):
                self.call('fromstring', value)
        with self.assertRaises(luaerror):
            self.call('len', b'abc')

    def test_buffer_identity_and_immutability(self):
        a = self.call('fromstring', b'a')[0]
        b = self.call('fromstring', b'a')[0]
        self.assertNotEqual(a, b)
        with self.assertRaises(exception):
            a.data = b'b'
        self.assertIsNone(self.lib.get(b'writeu8'))
        self.assertIsNone(self.lib.get(b'create'))
    locals()['setUp'] = setup_fn

class constructorimagetests(unittest.TestCase):

    def row(self):
        row = luatable()
        for n in range(18):
            row.set(n, n)
        return row

    def test_textual_aux_tag(self):
        image = luatable()
        image.set(1, self.row())
        aux = luatable()
        aux.set(b'value', 9)
        image.set(2, aux)
        self.assertEqual(code_tables(image), [image])

    def test_nested_literal_discovered_but_not_materialized_as_fresh_table(self):
        it, sc, code, fn = setup('function() local regs={};local pc=1;while true do local ins=code[pc];regs[1]=ins.value;pc=2 end end')
        value = luatable()
        value.set(1, 7)
        code.get(1).set(b'value', value)
        step = stepper_type(it, snapshot(it, fn, [code]), [code])
        step.entry_body = fn.body
        with self.assertRaisesRegex(unsupported, 'shared instruction-image'):
            step.tree(1)
        image = luatable()
        row = self.row()
        row.set(3, value)
        image.set(1, row)
        self.assertEqual(code_tables(image), [image])

    def test_parent_prototypes_are_not_confused_with_code(self):
        array = luatable()
        for n in range(1, 3):
            proto = luatable()
            for k in range(4):
                proto.set(k, k)
            for k in range(4, 8):
                proto.set(k, luatable())
            array.set(n, proto)
        self.assertEqual(code_tables(array), [])

    def test_nested_behavioral_or_cyclic_data_rejected(self):
        for mode in ('metatable', 'cycle', 'function'):
            value = luatable()
            if mode == 'metatable':
                value.mt = luatable()
            elif mode == 'cycle':
                value.set(1, value)
            else:
                value.set(1, lambda: [])
            image = luatable()
            row = self.row()
            row.set(3, value)
            row.set(4, value)
            image.set(1, row)
            self.assertEqual(code_tables(image), [])

    def test_global_environment_aliases_require_identity(self):
        for name in ('_G', '_ENV'):
            it, sc, code, fn = setup(base_value.replace('local regs={};', 'local env=' + name + ';local regs={};'))
            it.g_value.set(name.encode(), it.g_value)
            snapshot(it, fn, [code])
            it.g_value.set(name.encode(), luatable())
            with self.assertRaisesRegex(unsupported, 'global before'):
                snapshot(it, fn, [code])

    def test_environment_alias_does_not_allow_application_access(self):
        it, sc, code, fn = setup(base_value.replace('local regs={};', 'local value=_G.game;local regs={};'))
        it.g_value.set(b'_G', it.g_value)
        with self.assertRaisesRegex(unsupported, 'application global access'):
            snapshot(it, fn, [code])

    def test_limit_retries_only_a_fully_structured_initializer(self):
        counter = {'remaining': 11999999, 'helper_specializations': {}}
        with tempfile.TemporaryDirectory() as d, patch('moonveil.stagedvm.construct', side_effect=[vmlimit('limit'), (object(), counter, object(), [])]) as constructor, patch('moonveil.cffsource.recover', return_value=('structured', {'dispatchers_structured': 1})), patch('moonveil.stagedvm.recover_cfg', return_value={'prototypes': []}), patch('moonveil.v2source.emit', return_value={'source': 'print("x")'}):
            report = recover('original', d)
        self.assertEqual(report['status'], 'source_candidate')
        self.assertEqual(constructor.call_args_list[1].args, ('structured',))
        self.assertIn(vmlimit.__name__, report['initial_constructor_blocked_by'])

    def test_rejected_structuring_does_not_retry(self):
        with tempfile.TemporaryDirectory() as d, patch('moonveil.stagedvm.construct', side_effect=vmlimit('limit')) as constructor, patch('moonveil.cffsource.recover', return_value=('bad', {'dispatchers_structured': 1, 'rejected_dispatchers': ['unsafe']})):
            report = recover('original', d)
        self.assertEqual(report['status'], 'blocked')
        self.assertEqual(constructor.call_count, 1)
if __name__ == '__main__':
    unittest.main()
