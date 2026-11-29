import unittest
from moonveil.sourcecleanup import cleanup
from moonveil.vendor.moonveil_vm.lparse import parse
from moonveil.vendor.moonveil_vm.lemit import e_fn
from moonveil.vendor.moonveil_vm.strdec import unlua
from test_sourcecleanup import evaluate

class flowcleanuptests(unittest.TestCase):

    def equivalent(self, source):
        text, stats = cleanup(source)
        self.assertEqual(evaluate(source), evaluate(text), text)
        return (text, stats)

    def test_constant_enters_do_and_eliminates_alias(self):
        text, stats = self.equivalent('local a=7; do local b=a; print(b+2) end')
        self.assertIn('print(9)', text)
        self.assertNotIn('local ', text)

    def test_branch_inherits_invariant_constant(self):
        text, _ = self.equivalent('local n=3; if unknown then print(n+1) else print(n+2) end')
        self.assertIn('print(4)', text)
        self.assertIn('print(5)', text)

    def test_nested_constant_loop_body(self):
        text, _ = self.equivalent('local n=4; for i=1,2 do print(n*2,i) end')
        self.assertIn('print(8,', text)

    def test_alias_source_write_is_barrier(self):
        self.equivalent('local a={}; local b=a; do a={}; print(b==a) end')

    def test_nested_write_is_barrier(self):
        self.equivalent('local n=1; do print(n); n=2; print(n) end; print(n)')

    def test_loop_write_is_barrier(self):
        self.equivalent('local n=1; for i=1,3 do print(n); n=n+1 end; return n')

    def test_while_and_repeat_write_barriers(self):
        self.equivalent('local n=1; while n<3 do n=n+1; print(n) end; repeat n=n-1; print(n) until n==0')

    def test_capture_is_barrier(self):
        self.equivalent('local n=1; local function f() n=n+1 end; do f(); print(n) end')

    def test_scope_shadowing(self):
        self.equivalent('local n=1; do local n=n+2; print(n) end; print(n)')

    def test_dead_short_circuit_calls(self):
        text, _ = self.equivalent('local a=false and print("bad"); local b=true or print("bad"); return a,b')
        self.assertNotIn('print(', text)

    def test_live_short_circuit_call_keeps_one_result(self):
        self.equivalent('local function f() return 2,3 end; return true and f()')
        self.equivalent('local function f() return 2,3 end; return false or f()')
        self.equivalent('local function f(...) return true and ... end; return f(1,2,3)')

    def test_live_short_circuit_effect_preserved(self):
        text, _ = self.equivalent('return true and print("yes")')
        self.assertIn('print(', text)

    def test_extended_arithmetic(self):
        text, _ = self.equivalent('return 17//3,-17%3,17%-3,2^8,2^3^2')
        self.assertIn('return 5,1,-1,256,512', text)

    def test_unsafe_arithmetic_not_folded(self):
        text, _ = cleanup('return 1%0,1//0,(-1)^0.5,2^1000000')
        self.assertIn('%', text)
        self.assertIn('//', text)
        self.assertIn('^', text)

    def test_literal_method_receiver_parenthesized(self):
        text, _ = self.equivalent('local a="abcd"; return a:sub(2)')
        self.assertIn("('abcd'):sub(2)", text)

    def test_emitter_preserves_power_associativity(self):
        for source in ('return (2^3)^2', 'return 2^(3^2)'):
            from moonveil.vendor.moonveil_vm.lemit import b_fn
            self.assertEqual(evaluate(source), evaluate(b_fn(parse(source))))

    def test_emitter_nested_unary_minus(self):
        from moonveil.vendor.moonveil_vm.lemit import b_fn
        source = 'local a=2; return - -a'
        self.assertEqual(evaluate(source), evaluate(b_fn(parse(source))))

    def test_utf8_decoder_preserves_bytes(self):
        self.assertEqual(unlua("'Zażółć ɘ'"), 'Zażółć ɘ'.encode())
        self.assertEqual(unlua("'\\197\\188'"), 'ż'.encode())
        self.assertEqual(unlua('[=[\r\nż\r\nx]=]'), 'ż\nx'.encode())
        self.assertEqual(unlua("'a\\z  b\\u{17c}'"), 'abż'.encode())

    def test_utf8_interpreter_and_cleanup(self):
        self.equivalent('return "ɘ",[=[\nżółć]=],"\\197\\188"')
if __name__ == '__main__':
    unittest.main()

class deadbindingtests(unittest.TestCase):

    def test_unused_parallel_initializer_removed(self):
        source = 'local unused,used=99,print("effect"); return used'
        text, stats = cleanup(source)
        self.assertEqual(evaluate(source), evaluate(text))
        self.assertNotIn('99', text)
        self.assertGreater(stats['dead_bindings'], 0)

    def test_parallel_calls_and_arity_preserved(self):
        for source in ['local function f() print("effect"); return 1,2,3 end; local a,b,c=f(),0,1; return a', 'local function f() print("effect"); return 1,2,3 end; local a,b,c=0,f(),2; return b', 'local function f() print("effect"); return 1,2,3 end; local a,b,c=0,1,f(); return c', 'local a,b=1,2; a,b=b,a; return a', 'local a,b=1,2; a,b=b,a; return b', 'local a,b=0,0; a,b=print("one"),print("two"); return a']:
            with self.subTest(source=source):
                text, _ = cleanup(source)
                self.assertEqual(evaluate(source), evaluate(text), text)

    def test_assigned_declaration_and_duplicate_lhs_preserved(self):
        for source in ('local a,b=1,2; do a=3 end; return a', 'local a=1; a,a=2,3; return a'):
            text, _ = cleanup(source)
            self.assertEqual(evaluate(source), evaluate(text), text)
