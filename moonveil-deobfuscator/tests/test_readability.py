from builtins import ValueError as valueerror
import unittest, os
from pathlib import Path as path_value
from moonveil.luatext import decode, quote
from moonveil.sourcecleanup import cleanup
from moonveil.vendor.moonveil_vm.lparse import parse
from moonveil.vendor.moonveil_vm.lemit import b_fn
from moonveil.vendor.moonveil_vm.strdec import lua
from moonveil.vendor.moonveil_vm.luai import scope_type, returnex
from moonveil.vm import bounded_interpreter
header_value = '-- KEY-HYPOTHESIS SOURCE CANDIDATE; NOT EQUIVALENCE-PROVEN.\n'
env_value = 'local _ENV = getfenv and getfenv() or _ENV; '

def evaluate(source):

    def normalize(n):
        if isinstance(n, tuple):
            if n and n[0] == 'str':
                return ('str', lua(decode(n[1])))
            return tuple((normalize(x) for x in n))
        if isinstance(n, list):
            return [normalize(x) for x in n]
        return n
    it, _ = bounded_interpreter(steps=1000000)
    events = []

    def record(*args):
        events.append(args)
        return []
    it.g_value.set(b'print', record)
    try:
        it.block(normalize(parse(source)), scope_type())
        result = []
    except returnex as r:
        result = r.v
    return (result, events)

class utf8literaltests(unittest.TestCase):

    def test_polish_decimal_bytes_are_readable(self):
        src = 'print("B\\197\\130\\196\\133d po\\197\\130\\196\\133czenia")'
        out, stats = cleanup(src)
        self.assertIn('Błąd połączenia', out)
        self.assertNotIn('\\197', out)
        self.assertEqual(evaluate(src), evaluate(out))

    def test_raw_utf8_is_not_reencoded_as_latin1(self):
        out, _ = cleanup("return 'Zażółć gęślą jaźń'")
        self.assertEqual(evaluate(out)[0], ['Zażółć gęślą jaźń'.encode()])

    def test_binary_non_utf8_keeps_escapes(self):
        data = b'\xff\x80\x00abc'
        self.assertEqual(decode(quote(data)), data)
        self.assertNotIn('�', quote(data))
        self.assertIn('\\255', quote(data))

    def test_bidi_and_control_characters_stay_escaped(self):
        data = 'a\u202eb\x00'.encode()
        out = quote(data)
        self.assertNotIn('\u202e', out)
        self.assertEqual(decode(out), data)

    def test_quotes_backslashes_and_digits_roundtrip(self):
        for data in (b"'\\\n\r\t\x00123", '日本語😀'.encode(), b'\x01' + b'234'):
            with self.subTest(data=data):
                self.assertEqual(decode(quote(data)), data)

    def test_escape_forms(self):
        self.assertEqual(decode('"\\x42\\197\\130\\u{105}"'), 'Błą'.encode())
        self.assertEqual(decode('"a\\z  \n b"'), b'ab')

    def test_long_string_newline_rules(self):
        self.assertEqual(decode('[=[\nhello\r\nworld]=]'), b'hello\nworld')

    def test_non_ascii_field_key_is_not_a_dot_identifier(self):
        src = 'local t={}; t["łąka"]=4; return t["łąka"]'
        out, _ = cleanup(src)
        self.assertNotIn('.łąka', out)
        self.assertEqual(evaluate(src), evaluate(out))

    def test_invalid_decimal_escape_rejected(self):
        with self.assertRaises(valueerror):
            decode('"\\999"')

class standardchildtests(unittest.TestCase):

    def equivalent(self, body):
        src = header_value + env_value + body
        out, stats = cleanup(src)
        self.assertEqual(evaluate(src), evaluate(out), out)
        return (out, stats)

    def test_environment_projection_and_print_alias(self):
        out, s = self.equivalent('local a,b; a=_ENV.print; b="ok"; a(b); return')
        self.assertIn("print('ok')", out)
        self.assertNotIn('_ENV', out)
        self.assertNotIn('local v', out)
        self.assertIn('standard, stable Lua globals', out)

    def test_optional_specialization_can_be_disabled(self):
        out, _ = cleanup(header_value + env_value + '_ENV.print("ok")', standard_globals=False)
        self.assertIn('_ENV', out)

    def test_arbitrary_script_not_auto_specialized(self):
        out, _ = cleanup(env_value + '_ENV.print("ok")')
        self.assertIn('_ENV', out)

    def test_environment_escape_rejected(self):
        out, s = cleanup(header_value + env_value + 'return _ENV')
        self.assertIn('_ENV', out)
        self.assertFalse(s.get('standard_environment_specialized'))

    def test_unknown_application_global_rejected(self):
        out, s = cleanup(header_value + env_value + 'local x; x=_ENV.game; return x')
        self.assertIn('_ENV', out)
        self.assertFalse(s.get('standard_environment_specialized'))

    def test_local_builtin_alias_is_not_mistaken_for_global(self):
        src = header_value + env_value + 'local print=7; return print'
        out, s = cleanup(src)
        self.assertEqual(evaluate(src), evaluate(out))
        self.assertEqual(evaluate(out)[0], [7])

    def test_closures_rejected(self):
        out, s = cleanup(header_value + env_value + 'local function f() return _ENV end; return f()')
        self.assertFalse(s.get('standard_environment_specialized'))

    def test_mutating_table_library_not_specialized(self):
        out, s = cleanup(header_value + env_value + 'local p=table.pack(1,2); table.remove(p,1); _ENV.print(p[1])')
        self.assertFalse(s.get('standard_environment_specialized'))

    def test_packed_table_write_invalidates_elements(self):
        self.equivalent('local p=table.pack(1,2); p[1]=4; _ENV.print(p[1]); return')

    def test_unknown_iterator_results_not_assumed_nil(self):
        self.equivalent('local t={"hello"}; local p=table.pack(pairs(t)); local a,b=next(t,nil); _ENV.print(a,b)')

    def test_array_initializer_side_effect_is_retained(self):
        self.equivalent('local unused={_ENV.print("effect")}; return')

    def test_loop_carried_value_not_folded_to_initial(self):
        self.equivalent('local x=0; while x<3 do _ENV.print(x); x=x+1 end; return x')

    def test_false_branch_function_type_is_not_fabricated(self):
        self.equivalent('local x=4; if type(x)=="function" then _ENV.print("bad") else _ENV.print("ok") end')

    def test_numeric_for_lift_keeps_all_calls(self):
        out, s = self.equivalent('local x; x=1; while true do _ENV.print(x); local old=x; x=x+1; if not(old+1<=3) then break else continue end end; return')
        self.assertEqual(s['numeric_loops_lifted'], 1)
        self.assertIn('for v', out)
        self.assertEqual(len(evaluate(out)[1]), 3)

    def test_live_post_loop_counter_blocks_numeric_lift(self):
        out, s = self.equivalent('local x; x=1; while true do _ENV.print(x); local old=x; x=x+1; if not(old+1<=3) then break else continue end end; return x')
        self.assertEqual(s['numeric_loops_lifted'], 0)

    def test_boolean_loop_lift_preserves_post_value(self):
        out, s = self.equivalent('local flag; flag=true; while true do if flag then _ENV.print("once"); flag=false; continue else break end end; return flag')
        self.assertEqual(s['single_iteration_loops_lifted'], 1)
        self.assertEqual(evaluate(out)[0], [False])

    def test_shadowed_locals_are_resolved_before_retry(self):
        src = header_value + env_value + 'local x=2; do local x=3; _ENV.print(x) end; return x'
        out, s = cleanup(src)
        self.assertEqual(evaluate(src), evaluate(out))
        self.assertEqual(evaluate(out)[0], [2])

    def test_fresh_vm_disjoint_temporary_spellings_retry(self):
        src = header_value + env_value + 'local fn=_ENV.print; if type(fn)=="function" then local tmp="ok"; fn(tmp) else local tmp="bad"; fn(tmp) end'
        out, s = cleanup(src)
        self.assertEqual(evaluate(src), evaluate(out))
        self.assertNotIn('_ENV', out)
        self.assertIn("print('ok')", out)
        self.assertTrue(s.get('standard_environment_specialized'))
        self.assertIn('preliminary_cleanup', s)

    def generic_example(self, post='return'):
        return "local t,state,key,val,control;\n        t={}; t[1]='a'; t[2]='b';\n        local p=table.pack(pairs(t)); state=p[2];\n        do\n          local first=table.pack(next(state,nil));\n          key=first[1]; val=first[2]; control=key;\n          if key==nil then else\n            while true do\n              _ENV.print(key,val);\n              local update=table.pack(next(state,control));\n              key=update[1]; val=update[2]; control=key;\n              if key==nil then break else continue end\n            end\n          end\n        end\n        " + post

    def test_generic_for_lift_keeps_calls_and_values(self):
        out, s = self.equivalent(self.generic_example())
        self.assertEqual(s['generic_loops_lifted'], 1)
        self.assertIn('in pairs(', out)
        self.assertNotIn('table.pack', out)
        self.assertEqual(len(evaluate(out)[1]), 2)

    def test_live_post_loop_iterator_key_blocks_lift(self):
        out, s = self.equivalent(self.generic_example('return key'))
        self.assertEqual(s['generic_loops_lifted'], 0)
        self.assertEqual(evaluate(out)[0], [None])

    def test_numeric_body_reassigns_counter_blocks_lift(self):
        out, s = self.equivalent('local x; x=1; while true do x=x+1; _ENV.print(x); local old=x; x=x+1; if not(old+1<=3) then break else continue end end; return')
        self.assertEqual(s['numeric_loops_lifted'], 0)

    def test_numeric_empty_range_cannot_replace_do_once_loop(self):
        out, s = self.equivalent('local x; x=4; while true do _ENV.print(x); local old=x; x=x+1; if not(old+1<=3) then break else continue end end; return')
        self.assertEqual(s['numeric_loops_lifted'], 0)
        self.assertEqual(len(evaluate(out)[1]), 1)

    def test_library_assignment_blocks_specialization(self):
        out, s = cleanup(header_value + env_value + 'table.pack=nil; _ENV.print("x")')
        self.assertFalse(s.get('standard_environment_specialized'))

    def test_no_global_function_replacement(self):
        out, s = cleanup(header_value + env_value + 'print=nil; return')
        self.assertFalse(s.get('standard_environment_specialized'))
