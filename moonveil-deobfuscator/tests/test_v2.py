from builtins import Exception as exception, ValueError as valueerror
import tempfile
import unittest
from pathlib import Path as path_value
from moonveil.vm import bounded_interpreter
from moonveil.v2 import dereference, code_tables, recover
from moonveil.v2helpers import install
from moonveil.v2symbolic import compile_entry, symbol
from moonveil.vendor.moonveil_vm.luai import luatable, scope_type
from moonveil.vendor.moonveil_vm.lparse import parse
from moonveil.fastdecode import bits_value, byte_value

class v2helpertests(unittest.TestCase):

    def setup_fn(self):
        self.it, _ = bounded_interpreter()
        install(self.it)

    def function(self, source, scope=None):
        return self.it.ev(parse('return ' + source)[0][1][0], scope or scope_type())

    def test_exact_base64_callbacks(self):
        first = self.function(bits_value)
        gsub = self.it.g_value.get(b'string').get(b'gsub')
        bits, count = self.it.call(gsub, [b'SGk=', b'.', first])
        self.assertEqual(bits, b'010010000110100100')
        self.assertEqual(count, 4)
        sc = scope_type()
        sc.v['char'] = self.it.g_value.get(b'string').get(b'char')
        second = self.function(byte_value, sc)
        self.assertEqual(self.it.call(gsub, [bits, b'%d%d%d?%d?%d?%d?%d?%d?', second]), [b'Hi', 3])

    def test_literal_filter(self):
        self.assertEqual(self.it.call(self.it.g_value.get(b'string').get(b'gsub'), [b'S G!k=', b'[^ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=]', b'']), [b'SGk=', 2])

    def test_dot_group_callback(self):
        fn = self.function('function(s) return s:sub(2,3) end')
        self.assertEqual(self.it.call(self.it.g_value.get(b'string').get(b'gsub'), [b'abcdefx', b'...', fn]), [b'bcefx', 2])

    def test_unsupported_pattern_rejected(self):
        with self.assertRaises(exception):
            self.it.call(self.it.g_value.get(b'string').get(b'gsub'), [b'abc', b'.*', b''])
    locals()['setUp'] = setup_fn

class v2structuretests(unittest.TestCase):

    def test_capture_styles(self):
        for link, tag, data in [(2, 1, 3), (1, 3, 2)]:
            cell = luatable()
            value = luatable()
            cell.set(link, cell)
            cell.set(tag, data)
            cell.set(data, value)
            self.assertIs(dereference(cell), value)

    def test_numeric_capture(self):
        cell = luatable()
        cell.set(2, cell)
        cell.set(1, 3)
        cell.set(3, 99)
        self.assertEqual(dereference(cell), 99)

    def test_nil_capture(self):
        cell = luatable()
        cell.set(2, cell)
        cell.set(1, 3)
        self.assertIsNone(dereference(cell))

    def test_ambiguous_capture_refused(self):
        cell = luatable()
        cell.set(2, cell)
        cell.set(1, 3)
        cell.set(3, 1)
        with self.assertRaises(valueerror):
            dereference(cell)

    def test_instruction_table_shape(self):
        root = luatable()
        code = luatable()
        instruction = luatable()
        for i in range(10):
            instruction.set(100 + i, i)
        code.set(1, instruction)
        root.set(999, code)
        self.assertEqual(code_tables(root), [code])

    def test_no_wrapper_is_not_recovered(self):
        with tempfile.TemporaryDirectory() as d:
            stale = path_value(d) / 'v2-candidate.lua'
            stale.write_text('old result')
            result = recover('return 1', d)
            self.assertFalse(stale.exists())
            self.assertFalse(result['recovery_complete'])
            self.assertEqual(result['status'], 'blocked')

class v2symbolictests(unittest.TestCase):

    def compile(self, body):
        it, _ = bounded_interpreter()
        sc = scope_type()
        sc.v['env'] = it.g_value
        table = luatable()
        table.set(1, luatable())
        sc.v['code'] = table
        entry = it.ev(parse('return function() local instruction=code[1]; ' + body + ' end')[0][1][0], sc)
        before = it.call
        result = compile_entry(it, entry, [table])
        self.assertIs(it.call, before)
        return result

    def test_external_call_is_emitted_not_run(self):
        result = self.compile('env.print("hello")')
        self.assertEqual(result['status'], 'straightline_candidate')
        self.assertIn("print('hello')", result['source'])
        self.assertEqual(result['host_api_calls_executed'], 0)

    def test_symbolic_branch_stops(self):
        result = self.compile('if env.game then env.print("yes") end')
        self.assertEqual(result['status'], 'blocked')
        self.assertNotIn('source', result)

    def test_symbolic_comparison_stops(self):
        self.assertEqual(self.compile('if env.game == nil then env.print("yes") end')['status'], 'blocked')

    def test_symbolic_boolean_stops(self):
        self.assertEqual(self.compile('local v=env.game or 1; env.print(v)')['status'], 'blocked')

    def test_symbolic_repeat_stops(self):
        self.assertEqual(self.compile('repeat local a=1 until env.game')['status'], 'blocked')

    def test_symbolic_while_stops(self):
        self.assertEqual(self.compile('while env.game do break end')['status'], 'blocked')

    def test_call_result_consumption_stops(self):
        self.assertEqual(self.compile('local v=env.request(); env.print(v)')['status'], 'blocked')

    def test_generic_iterator_stops(self):
        self.assertEqual(self.compile('for k,v in env.iterator do break end')['status'], 'blocked')

    def test_native_type_on_symbol_stops(self):
        self.assertEqual(self.compile('local v=type(env.game); env.print(v)')['status'], 'blocked')

    def test_external_return_count_not_assumed(self):
        self.assertEqual(self.compile('local n=select("#",env.f()); if n == 1 then env.print("one") end')['status'], 'blocked')

    def test_packed_external_count_not_assumed(self):
        self.assertEqual(self.compile('local p=table.pack(env.f()); if p.n == 1 then env.print("one") end')['status'], 'blocked')

class v2sampletests(unittest.TestCase):

    def sample(self, version, name):
        import os
        root = os.environ.get('MOONVEIL_SAMPLES')
        if not root:
            self.skipTest('set MOONVEIL_SAMPLES for corpus integration')
        path = path_value(root) / version / name
        if not path.exists():
            self.skipTest('selected sample absent from integration subset')
        return path

    def test_selected_26_straightline(self):
        path = self.sample('2.0.26', '1c063e429950c5ff.lua')
        with tempfile.TemporaryDirectory() as d:
            result = recover(path.read_text(), d)
            self.assertEqual(result['status'], 'straightline_candidate')
            self.assertEqual(result['instructions'], 4)
            self.assertTrue(all((c['all_visited'] for c in result['symbolic']['coverage'])))
            self.assertEqual(result['host_api_calls_executed'], 0)
            self.assertFalse(result['recovery_complete'])
            self.assertIn('hi, this is skid vm no antitamper/safeEnv', (path_value(d) / 'v2-candidate.lua').read_text())

    def test_selected_beta5_prototype(self):
        path = self.sample('2.0.5-beta', 'd08ee75ae80afabc.lua')
        with tempfile.TemporaryDirectory() as d:
            result = recover(path.read_text(), d)
            self.assertEqual(result['status'], 'keyed_source_candidate')
            self.assertEqual(result['instructions'], 279)
            self.assertFalse(result['recovery_complete'])
            self.assertEqual(result['semantic_cfg']['decoded_instructions'], 278)
            self.assertEqual(result['keyed_stage']['images'][0]['decoded_instructions'], 41)
            self.assertFalse((path_value(d) / 'v2-candidate.lua').exists())
            self.assertTrue((path_value(d) / 'v2-keyed-1-candidate.lua').exists())
if __name__ == '__main__':
    unittest.main()
