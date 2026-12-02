import tempfile
import unittest
from pathlib import Path as path_value
from moonveil import syntax as ast
from moonveil.core import normalize, lua_string, unfold, analyze
from moonveil.pure import evaluator, env_type, unsupported, limit_type, first

class recoverytests(unittest.TestCase):

    def evaluate(self, source, budget=20000):
        ev = evaluator(budget)
        block = ast.parse(source).body
        from moonveil.pure import return_type
        try:
            ev.block(block, env_type(ev.root))
        except return_type as r:
            return r.values

    def test_binary_only_in_code(self):
        s = 'local a=0b101 -- 0b111\nlocal b="0b10" local c=[=[0b11]=]'
        self.assertEqual(normalize(s), 'local a=5 -- 0b111\nlocal b="0b10" local c=[=[0b11]=]')

    def test_escaped_quote_and_comment(self):
        s = 'local x="a\\"0b11" --[=[0b10]=]\nreturn 0b11'
        self.assertTrue(normalize(s).endswith('return 3'))
        self.assertIn('a\\"0b11', normalize(s))

    def test_bytes_roundtrip(self):
        data = bytes(range(256)) + b'12'
        source = 'return ' + ast.to_lua_source(lua_string(data))
        self.assertEqual(self.evaluate(source), [data])

    def test_constant_function_control_flow(self):
        self.assertEqual(self.evaluate('local function f(x) local y=0 while x>0 do y=y+x x=x-1 end return y end return f(5)'), [15])

    def test_string_byte_multireturn(self):
        self.assertEqual(self.evaluate('return string.byte("abc",1,3)'), [97, 98, 99])

    def test_bit32(self):
        self.assertEqual(self.evaluate('return bit32.bxor(255,15),bit32.bnot(0),bit32.rshift(256,4)'), [240, 4294967295, 16])

    def test_reverse_xor(self):
        self.assertEqual(self.evaluate('local x="abc" local k="zy" local o="" for i=1,#x do o=o..string.char(bit32.bxor(string.byte(x,i),string.byte(k,#k-((i-1)%#k)))) end return o'), [bytes([97 ^ 121, 98 ^ 122, 99 ^ 121])])

    def test_no_host_globals(self):
        for expression in ('os.execute("echo nope")', 'io.open("/etc/passwd")', 'load("return 1")()', 'require("socket")', 'print("payload")'):
            with self.assertRaises(unsupported):
                self.evaluate('return ' + expression)

    def test_loop_budget(self):
        with self.assertRaises(limit_type):
            self.evaluate('while true do end', 100)

    def test_string_budget(self):
        with self.assertRaises(limit_type):
            self.evaluate('return string.rep("x",99999999)')

    def test_unflatten_constant_path(self):
        fn = ast.parse('return function(...) local s,x s=1 repeat if s==1 then s,x=2,"hello" else print(x) return end until false end').body.body[0].values[0]
        out = unfold(fn)
        self.assertIsNotNone(out)
        self.assertNotIn('repeat', ast.to_lua_source(out))
        self.assertIn('print(x)', ast.to_lua_source(out))

    def test_unflatten_refuses_data_branch(self):
        fn = ast.parse('return function(x) local s s=1 repeat if x then s=2 else return end until false end').body.body[0].values[0]
        self.assertIsNone(unfold(fn))

    def test_unflatten_refuses_cycle(self):
        fn = ast.parse('return function() local s s=1 repeat s=1 until false end').body.body[0].values[0]
        self.assertIsNone(unfold(fn))

    def test_unknown_version_is_not_success(self):
        with tempfile.TemporaryDirectory() as d:
            p = path_value(d) / 'input.lua'
            p.write_text('-- MoonVeil Obfuscator v1.4.5\nprint("hi")')
            r = analyze(p, path_value(d) / 'result')
            self.assertEqual(r['status'], 'unsupported')
            self.assertFalse(r['original_source_recovered'])
            self.assertEqual(r['detected_version'], 'v1.4.5')

    def test_input_limit(self):
        with tempfile.TemporaryDirectory() as d:
            p = path_value(d) / 'input.lua'
            p.write_text('return 123')
            r = analyze(p, path_value(d) / 'result', max_bytes=1)
            self.assertIn('exceeds', r['error'])

    def test_payload_not_called(self):
        with tempfile.TemporaryDirectory() as d:
            p = path_value(d) / 'input.lua'
            p.write_text('return ({run=function(self) return os.execute("never") end}):run()')
            r = analyze(p, path_value(d) / 'result')
            self.assertEqual(r['status'], 'unsupported')

    def test_stale_candidate_deleted(self):
        with tempfile.TemporaryDirectory() as d:
            p = path_value(d) / 'input.lua'
            p.write_text('return 1')
            out = path_value(d) / 'result'
            out.mkdir()
            (out / 'recovered-candidate.lua').write_text('stale')
            analyze(p, out)
            self.assertFalse((out / 'recovered-candidate.lua').exists())
if __name__ == '__main__':
    unittest.main()
