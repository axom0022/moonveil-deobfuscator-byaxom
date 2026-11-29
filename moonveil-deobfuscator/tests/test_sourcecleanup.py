import re, tempfile, unittest
from pathlib import Path as path_value
from moonveil.sourcecleanup import cleanup, clean_directory
from moonveil.vm import bounded_interpreter
from moonveil.vendor.moonveil_vm.lparse import parse
from moonveil.vendor.moonveil_vm.luai import scope_type, returnex

def evaluate(source):
    it, _ = bounded_interpreter(steps=200000)
    scope = scope_type()
    events = []

    def record(*args):
        events.append(list(args))
        return []
    it.g_value.set(b'print', record)
    try:
        it.block(parse(source), scope)
        result = []
    except returnex as e:
        result = e.v
    return (result, events)

class cleanuptests(unittest.TestCase):

    def equivalent(self, source):
        text, stats = cleanup(source)
        self.assertEqual(evaluate(source), evaluate(text), text)
        return (text, stats)

    def test_constant_alias_and_dead_local(self):
        text, s = self.equivalent('local unused=99; local value=1+2; local alias=value; return alias*4')
        self.assertIn('return 12', text)
        self.assertNotIn('local ', text)
        self.assertGreater(s['dead_statements'], 0)
        self.assertGreater(s['constant_folds'], 0)

    def test_function_variable_parameter_names(self):
        text, s = self.equivalent('local outside=4; local function add(argument) return outside+argument end; return add(2)')
        self.assertRegex(text, 'local function f\\d+\\(p\\d+\\)')
        self.assertRegex(text, 'local v\\d+ = 4')

    def test_mutating_alias_dependency(self):
        self.equivalent('local x=1; local b=x; x=2; return b,x')

    def test_parallel_assignment(self):
        self.equivalent('local a,b=1,2; a,b=b,a; return a,b')

    def test_shadowing_initializer_uses_outer(self):
        self.equivalent('local a=2; do local a=a+1; print(a) end; return a')

    def test_closure_capture_updates(self):
        self.equivalent('local x=1; local function f() return x end; x=2; return f()')

    def test_callback_can_modify_capture(self):
        self.equivalent('local x=1; local function f() x=3 end; f(); return x')

    def test_branch_outer_write(self):
        self.equivalent('local x=0; if true then x=4 end; return x')

    def test_do_outer_write(self):
        self.equivalent('local x=0; do x=4 end; return x')

    def test_loop_does_not_use_initial_constant(self):
        self.equivalent('local x=0; while x<3 do x=x+1 end; return x')

    def test_repeat_condition_local_is_live(self):
        self.equivalent('local x=0; repeat local done=x>=2; x=x+1 until done; return x')

    def test_numeric_for_scope(self):
        self.equivalent('local n=1; for n=1,3 do print(n) end; return n')

    def test_generic_for_scope(self):
        self.equivalent('local sum=0; for k,v in ipairs({2,3}) do sum=sum+v end; return sum')

    def test_recursive_function(self):
        text, _ = self.equivalent('local function fac(n) if n<2 then return 1 end; return n*fac(n-1) end; return fac(5)')
        self.assertIn('local function f1(p1)', text)

    def test_method_keys_and_implicit_self(self):
        text, _ = self.equivalent('local t={n=2}; function t:add(x) return self.n+x end; return t:add(3)')
        self.assertIn(':add(3)', text)
        self.assertIn('.add = function(p1,p2)', text)

    def test_global_function_name_preserved(self):
        text, _ = self.equivalent('function publicName(x) return x+1 end; return publicName(2)')
        self.assertIn('publicName = function(p1)', text)

    def test_globals_named_v1_f1_p1_do_not_collide(self):
        text, _ = self.equivalent('v1=5; f1=6; p1=7; local x=2; local function go(n) return n+x+v1+f1+p1 end; return go(3)')
        self.assertIn('local function f2(p2)', text)

    def test_dead_calls_are_not_removed(self):
        text, _ = self.equivalent('local x=print("effect"); return 1')
        self.assertIn('print(', text)

    def test_global_reads_can_invoke_metatable(self):
        text, _ = cleanup('local x=unknown_global; return 1')
        self.assertIn('unknown_global', text)

    def test_unused_index_is_not_removed(self):
        text, _ = cleanup('local x=object.field; return 1')
        self.assertIn('.field', text)

    def test_nil_and_false_vs_zero(self):
        self.equivalent('local n=0; if n then return 4 else return 5 end')

    def test_false_loop_removed(self):
        text, _ = self.equivalent('while false do print("bad") end; return 3')
        self.assertNotIn('bad', text)

    def test_declarations_survive_later_writes(self):
        text, _ = self.equivalent('local x; x=3; print(x); return x')
        self.assertIn('local v', text)

    def test_varargs_and_multiple_returns(self):
        self.equivalent('local function g(...) return ... end; local a,b=g(2,4); return a,b')

    def test_parenthesized_call_remains_single_return(self):
        self.equivalent('local function g() return 2,3 end; return (g())')

    def test_env_and_warning_headers_preserved(self):
        text, _ = cleanup('-- NOT EQUIVALENCE-PROVEN\nlocal _ENV = getfenv and getfenv() or _ENV; return _ENV')
        self.assertTrue(text.startswith('-- NOT EQUIVALENCE-PROVEN'))
        self.assertIn('local _ENV', text)

    def test_function_assignment_gets_f_name(self):
        text, _ = self.equivalent('local run; run=function(x) return x+1 end; return run(3)')
        self.assertIn('local f1', text)
        self.assertIn('function(p1)', text)

    def test_no_synthetic_names_collide(self):
        self.equivalent('local __mv_binding_1=2; local a=__mv_binding_1+1; return a')

    def test_arithmetic_error_not_folded_away(self):
        text, _ = cleanup('local a=1/0; return 1')
        self.assertIn('1 / 0', text)

    def test_multiline_comments_are_not_relocated(self):
        text, _ = self.equivalent('--[[ note\nblock comment ]]\nlocal x=1; return x')
        self.assertNotIn('--[[', text)

    def test_core_generation_runs_cleanup(self):
        from unittest.mock import patch
        from moonveil.core import analyze

        def fake_recover(source, out):
            (path_value(out) / 'v2-candidate.lua').write_text('local old=1+2; return old')
            return {'status': 'straightline_candidate', 'artifacts': ['v2-candidate.lua']}
        with tempfile.TemporaryDirectory() as d:
            p = path_value(d) / 'input.lua'
            p.write_text('-- MoonVeil 2.0.26\nreturn 1')
            out = path_value(d) / 'result'
            out.mkdir()
            with patch('moonveil.v2.recover', fake_recover):
                r = analyze(p, out, keep_analysis=True)
            self.assertEqual(r['source_cleanup']['v2-candidate.lua']['status'], 'cleaned')
            self.assertIn('return 3', (out / 'v2-candidate.lua').read_text())
            self.assertFalse(r['recovery_complete'])

    def test_directory_does_not_touch_intermediates(self):
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            (root / 'normalized.lua').write_text('local original=1')
            (root / 'v2-candidate.lua').write_text('local x=2+3; return x')
            r = clean_directory(root)
            self.assertEqual(list(r), ['v2-candidate.lua'])
            self.assertEqual((root / 'normalized.lua').read_text(), 'local original=1')
            self.assertIn('return 5', (root / 'v2-candidate.lua').read_text())
