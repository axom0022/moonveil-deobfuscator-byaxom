import unittest
from moonveil.cffsource import recover, candidate, refused
from moonveil.handlerdispatch import expand
from moonveil.sourcecleanup import resolver_type
from moonveil.vendor.moonveil_vm.lparse import parse
from moonveil.vendor.moonveil_vm.lemit import b_fn
from moonveil.vm import bounded_interpreter
from moonveil.v2helpers import install
from moonveil.vendor.moonveil_vm.luai import scope_type, returnex

def evaluate(source):
    it, c = bounded_interpreter(steps=200000)
    install(it)
    events = []
    it.g_value.set(b'print', lambda *a: events.append(a) or [])
    try:
        it.block(parse(source), scope_type())
        ret = []
    except returnex as e:
        ret = e.v
    return (events, ret)

def script(handler1='print("one");state=2', handler2='print("two");state=3;return true', scratch='slot', extra='', fallback='', start=1):
    decl = 'local slot;' if scratch == 'slot' else 'local frame={};'
    return f'local state,handlers;{decl} {extra}\nhandlers={{[1]=function() {handler1} end,[2]=function() {handler2} end}}\nstate={start}\nrepeat while true do\n{scratch}=handlers[state]\nif {scratch}~=nil then if {scratch}() then break end {fallback} end\nend until state==3\n'

class handlerdispatchtests(unittest.TestCase):

    def compare(self, src):
        out, r = recover(src)
        self.assertEqual(evaluate(src), evaluate(out))
        self.assertGreater(r['handler_dispatch']['handler_tables_expanded'], 0)
        return (out, r)

    def test_private_local_fetch_slot(self):
        self.compare(script())

    def test_private_constant_frame_slot(self):
        self.compare(script(scratch='frame[9]'))

    def test_early_true_return(self):
        self.compare(script('print("one");state=3;return true'))

    def test_false_return_continues(self):
        self.compare(script('print("one");state=2;return false'))

    def test_nil_return_continues(self):
        self.compare(script('print("one");state=2;return nil'))

    def test_empty_return_continues(self):
        self.compare(script('print("one");state=2;return'))

    def test_conditional_return(self):
        self.compare(script('if true then print("a");state=2;return nil else state=3;return true end'))

    def test_do_return(self):
        self.compare(script('do state=2;return nil end'))

    def test_nested_local_and_callback_scopes(self):
        self.compare(script('local value=11;local fn=function() return value end;print(fn());state=2'))

    def test_missing_table_key_falls_back_to_inline_arm(self):
        self.compare(script(fallback='elseif state==4 then print("four");state=1', start=4))

    def test_nested_loop_with_no_helper_returns(self):
        self.compare(script('for x=1,3 do print(x) end;state=2'))

    def test_handler_alias_refused(self):
        src = script().replace('state=1\n', 'local alias=handlers;state=1\n')
        out, r = recover(src)
        self.assertEqual(r['handler_dispatch']['handler_tables_expanded'], 0)

    def test_mutated_handler_table_refused(self):
        src = script().replace('state=1\n', 'handlers[1]=function() state=3;return true end;state=1\n')
        out, r = recover(src)
        self.assertEqual(r['handler_dispatch']['handler_tables_expanded'], 0)

    def test_observed_scratch_slot_refused(self):
        src = script(scratch='frame[9]', extra='local observe=function() print(frame[9]) end;')
        out, r = recover(src)
        self.assertEqual(r['handler_dispatch']['handler_tables_expanded'], 0)

    def test_escaping_scratch_table_refused(self):
        src = script(scratch='frame[9]', extra='shared=frame;')
        out, r = recover(src)
        self.assertEqual(r['handler_dispatch']['handler_tables_expanded'], 0)

    def test_dynamic_scratch_table_read_refused(self):
        src = script(scratch='frame[9]', extra='local key=1;local x=frame[key];')
        out, r = recover(src)
        self.assertEqual(r['handler_dispatch']['handler_tables_expanded'], 0)

    def test_scratch_metatable_refused(self):
        src = script(scratch='frame[9]', extra='setmetatable(frame,{})')
        out, r = recover(src)
        self.assertEqual(r['handler_dispatch']['handler_tables_expanded'], 0)

    def test_nonconstant_return_refused(self):
        out, r = recover(script('state=2;return unknown'))
        self.assertEqual(r['handler_dispatch']['handler_tables_expanded'], 0)

    def test_returns_inside_nested_loop_refused(self):
        out, r = recover(script('while true do state=3;return true end'))
        self.assertEqual(r['handler_dispatch']['handler_tables_expanded'], 0)

    def test_helper_parameters_refused(self):
        out, r = recover(script().replace('[1]=function()', '[1]=function(x)'))
        self.assertEqual(r['handler_dispatch']['handler_tables_expanded'], 0)

    def test_variadic_helper_refused(self):
        out, r = recover(script().replace('[1]=function()', '[1]=function(...)'))
        self.assertEqual(r['handler_dispatch']['handler_tables_expanded'], 0)

    def test_exit_without_inner_break_not_invented(self):
        with self.assertRaises(refused):
            candidate(script(handler2='state=3'))

    def test_nonexit_true_return_reenters_outer_repeat(self):
        self.compare(script('state=2;return true'))

    def test_full_candidate_has_no_generated_dispatch_handlers(self):
        out, r = candidate(script())
        self.assertNotIn('repeat', out)
        self.assertNotIn('handlers', out)
        self.assertEqual(evaluate(script()), evaluate(out))
if __name__ == '__main__':
    unittest.main()
