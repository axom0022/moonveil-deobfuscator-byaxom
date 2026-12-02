import struct
import unittest
from moonveil import syntax as ast
from moonveil.syntax import parse, to_source
from moonveil.pure import evaluator, env_type, return_type, unsupported
from moonveil.packing import unpack

class luautests(unittest.TestCase):

    def run_lua(self, source):
        ev = evaluator(50000)
        try:
            ev.block(parse(source).body, env_type(ev.root))
        except return_type as r:
            return r.values

    def test_continue_for(self):
        self.assertEqual(self.run_lua('local s=0 for i=1,5 do if i==3 then continue end s=s+i end return s'), [12])

    def test_continue_while(self):
        self.assertEqual(self.run_lua('local i,s=0,0 while i<5 do i=i+1 if i==3 then continue end s=s+i end return s'), [12])

    def test_continue_repeat_condition_still_runs(self):
        self.assertEqual(self.run_lua('local i=0 repeat i=i+1 continue until i==3 return i'), [3])

    def test_continue_nested(self):
        self.assertEqual(self.run_lua('local n=0 for i=1,3 do for j=1,3 do if j==2 then continue end n=n+1 end end return n'), [6])

    def test_continue_roundtrip(self):
        source = 'while true do if x then continue else break end end -- continue\nlocal a="continue"'
        tree = parse(source)
        result = to_source(tree)
        self.assertEqual(tree._continue_count, 1)
        self.assertIn('continue', result)
        self.assertNotIn('__moonveil_luau_continue__', result)
        self.assertEqual(parse(result)._continue_count, 1)

    def test_marker_collision(self):
        source = 'local __moonveil_luau_continue__=1 while true do continue end'
        result = to_source(parse(source))
        self.assertIn('local __moonveil_luau_continue__ = 1', result)

    def test_continue_identifier_call_and_field(self):
        source = 'continue() local t={continue=1} t.continue()'
        tree = parse(source)
        self.assertEqual(tree._continue_count, 0)

    def test_compound_math(self):
        self.assertEqual(self.run_lua('local x=2 x+=3 x*=4 x-=1 x/=2 x%=4 return x'), [1.5])

    def test_compound_concat(self):
        self.assertEqual(self.run_lua('local s="a" s..="b" return s'), [b'ab'])

    def test_compound_index_evaluated_once(self):
        self.assertEqual(self.run_lua('local n=0 local t={10} local function f() n=n+1 return 1 end t[f()]+=2 return n,t[1]'), [1, 12])

    def test_compound_roundtrip(self):
        s = 'local t={1} t[1]+=3 local x="a" x..="b"'
        tree = parse(s)
        self.assertEqual(tree._compound_count, 2)
        out = to_source(tree)
        self.assertIn('t[1] += 3', out)
        self.assertIn('x ..= "b"', out)
        self.assertEqual(parse(out)._compound_count, 2)

    def test_compound_in_strings_not_adapted(self):
        self.assertEqual(parse('return "x+=1" -- x+=1')._compound_count, 0)

    def test_compound_nested_rhs_function(self):
        s = 'local x=1 x+=(function() local y=2 y+=1 return y end)() return x'
        self.assertEqual(parse(s)._compound_count, 2)
        self.assertEqual(self.run_lua(s), [4])

    def test_continue_with_comment(self):
        self.assertEqual(self.run_lua('local n=0 repeat n+=1 continue -- skip\n until n==2 return n'), [2])

    def test_if_expression_lazy(self):
        self.assertEqual(self.run_lua('return if true then 7 else os.execute("never")'), [7])
        self.assertEqual(self.run_lua('return if false then os.execute("never") else 8'), [8])

    def test_if_expression_false_value(self):
        self.assertEqual(self.run_lua('return if true then false else 9'), [False])

    def test_if_expression_elseif(self):
        self.assertEqual(self.run_lua('return if false then 1 elseif true then 2 else 3'), [2])

    def test_if_expression_nested_and_single_return(self):
        self.assertEqual(self.run_lua('local function f() return 1,2 end return if true then f() else 3'), [1])
        self.assertEqual(self.run_lua('return if true then if false then 1 else 2 else 3'), [2])

    def test_if_expression_roundtrip(self):
        source = 'local x=if y then false elseif z then 4 else 8'
        tree = parse(source)
        self.assertEqual(tree._ifexpr_count, 1)
        result = to_source(tree)
        self.assertNotIn('__moonveil_adapter_', result)
        self.assertIn('(if ', result)
        parse(result)

    def test_contextual_continue_local(self):
        self.assertEqual(self.run_lua('local continue=2 return continue'), [2])

    def test_unpack_endian_and_nextpos(self):
        self.assertEqual(unpack(b'>I2i2', b'\x124\xff\xfe'), [4660, -2, 5])

    def test_unpack_little_double_and_offset(self):
        self.assertEqual(unpack(b'<d', b'xx' + struct.pack('<d', 1.25), 3), [1.25, 11])

    def test_unpack_strings(self):
        self.assertEqual(unpack(b'c2zs1', b'ABhi\x00\x03xyz'), [b'AB', b'hi', b'xyz', 10])

    def test_unpack_negative_position(self):
        self.assertEqual(unpack(b'B', b'abc', -1), [99, 4])

    def test_unpack_reject_alignment(self):
        with self.assertRaises(unsupported):
            unpack(b'!8I4', b'\x00' * 8)

    def test_unpack_short_input(self):
        with self.assertRaises(unsupported):
            unpack(b'I4', b'\x00')

    def test_unpack_via_helper(self):
        self.assertEqual(self.run_lua('return string.unpack(">I2", "\\001\\002")'), [258, 3])

    def test_btest(self):
        self.assertEqual(self.run_lua('return bit32.btest(2,3),bit32.btest(2,1)'), [True, False])

    def test_gsub_base64_filter(self):
        self.assertEqual(self.run_lua('return string.gsub("YW Jj!!", "[^ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=]", "")'), [b'YWJj', 3])

    def test_gsub_digit_chunks(self):
        self.assertEqual(self.run_lua('return string.gsub("1010101010", "%d%d%d?%d?%d?%d?%d?%d?", function(s) return "X" end)'), [b'XX', 2])

    def test_gsub_dot_matches_binary_newline(self):
        self.assertEqual(self.run_lua('return string.gsub("a\\010b", ".", function(s) return "x" end)'), [b'xxx', 3])

    def test_getfenv_only_pure_globals(self):
        self.assertEqual(self.run_lua('local g=getfenv() return g.os,g.io,g.load,g.string.byte("A")'), [None, None, None, 65])
if __name__ == '__main__':
    unittest.main()
