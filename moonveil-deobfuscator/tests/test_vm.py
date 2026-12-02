from builtins import ValueError as valueerror
import tempfile
import unittest
from pathlib import Path as path_value
from moonveil.vm import repair_proto_layout, bounded_interpreter, lzss, vmlimit, recover
from moonveil import vmclassify as classifier
from moonveil import vmimage as vmdecode
from moonveil import luastring as strdec
from moonveil.luair import parse
from moonveil.luaruntime import scope_type

class vmtests(unittest.TestCase):

    def test_empty_child_table_is_not_code(self):
        target = {'10': {'1': {'opfield': 2}, '2': {}}, '20': {}, '30': 0, '40': 8, '50': 1, '60': ''}
        fields = {'op': 'opfield'}
        keys = {'code': '20', 'nparams': '30', 'nslots': '40', 'nups': '50', 'name': '60'}
        result = repair_proto_layout(target, fields, keys)
        self.assertEqual(result['code'], '10')
        self.assertEqual(result['children'], '20')

    def test_ambiguous_code_table_refused(self):
        target = {'10': {'1': {'op': 2}}, '20': {'1': {'op': 2}}}
        with self.assertRaises(valueerror):
            repair_proto_layout(target, {'op': 'op'}, {})

    def test_explicit_profile_cannot_use_hardcoded_opcode(self):
        fields = {'op': 'op', 'A': 'a', 'B': 'b', 'C': 'c', 'sD': 'd', 'k1': 'k'}
        result = vmdecode.norm({'op': 48, 'pc': 1}, {}, fields, {}, {'op_map': {}})
        self.assertEqual(result['op'], 'UNKNOWN')

    def test_empty_closure_rules_are_not_replaced(self):
        result = vmdecode.capture_pass([{'op': 160}], {'children': {}}, {'op': 'op'}, {'children': 'children', 'nups': 'ups'}, {'closure_rules': {}})
        self.assertEqual(result, set())

    def test_unclassified_handler_is_unknown_not_nop(self):
        names = ['A', 'B', 'C', 'k1', 'k2', 'k3', 'sD', 'D', 'sE', 'aux', 'f1', 'kind']
        fields = {k: str(i + 100) for i, k in enumerate(names)}
        with tempfile.TemporaryDirectory() as d:
            p = path_value(d) / 'handlers.txt'
            p.write_text('=== opcodes 42\nmystery_operation()\n')
            profile = classifier.build_classifier(str(p), fields, {'nups': '999'})
            self.assertEqual(profile['op_map'][42][0], 'UNKNOWN')
            self.assertFalse(profile['prefix_inferred'])

    def test_byte_escapes_unambiguous(self):
        raw = bytes([0, 49, 1, 50, 51, 255, 52])
        self.assertEqual(strdec.unlua(strdec.lua(raw)), raw)

    def test_deserializer_loop_budget(self):
        it, _ = bounded_interpreter(steps=20)
        with self.assertRaises(vmlimit):
            it.stat(parse('while true do end')[0], scope_type())

    def test_native_host_globals_absent(self):
        it, _ = bounded_interpreter()
        for name in (b'os', b'io', b'load', b'loadstring', b'require'):
            self.assertIsNone(it.g_value.get(name))

    def test_allocation_limit(self):
        it, _ = bounded_interpreter()
        with self.assertRaises(vmlimit):
            it.call(it.g_value.get(b'string').get(b'rep'), [b'x', 999999999])

    def test_lz_literals_and_limit(self):
        self.assertEqual(lzss(b'\xffabcdefgh'), b'abcdefgh')
        with self.assertRaises(vmlimit):
            lzss(b'\xffabcdefgh', max_bytes=3)

    def test_no_blob_not_a_complete_recovery(self):
        with tempfile.TemporaryDirectory() as d:
            result = recover('return 1', d)
            self.assertEqual(result['status'], 'not_applicable')
            self.assertFalse(result['recovery_complete'])
if __name__ == '__main__':
    unittest.main()
