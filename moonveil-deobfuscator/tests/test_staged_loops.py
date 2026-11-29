import unittest
from moonveil.sourcecleanup import cleanup
from moonveil.vm import bounded_interpreter
from moonveil.v2helpers import install
from moonveil.vendor.moonveil_vm.lparse import parse
from moonveil.vendor.moonveil_vm.luai import scope_type, returnex

def evaluate(source):
    it, _ = bounded_interpreter()
    install(it)
    events = []
    it.g_value.set(b'print', lambda *v: events.append(v) or [])
    try:
        it.block(parse(source), scope_type())
        ret = []
    except returnex as e:
        ret = e.v
    return (ret, events)
prefix_value = 'local _ENV = getfenv and getfenv() or _ENV;'
num_value = 'local counter;counter=1;while true do print(counter);local old=counter;counter=counter+1;if old+1<=3 then continue else break end end'
gen = 'local state={"a","b"};local control=nil;local key,value;while true do local pack=table.pack(next(state,control));key=pack[1];value=pack[2];if key~=nil then control=key;print(key,value);continue else break end end'

class stagedlooptests(unittest.TestCase):

    def compare(self, body):
        source = prefix_value + body
        out, r = cleanup(source, standard_globals=True)
        self.assertEqual(evaluate(source), evaluate(out))
        return (out, r)

    def test_positive_increment_guard_lift(self):
        out, r = self.compare(num_value)
        self.assertEqual(r['numeric_loops_lifted'], 1)
        self.assertIn('for ', out)

    def test_increment_live_after_loop_not_lifted(self):
        out, r = self.compare(num_value + ';return counter')
        self.assertEqual(r['numeric_loops_lifted'], 0)

    def test_number_bound_side_effect_not_removed(self):
        out, r = self.compare(num_value.replace('old+1<=3', 'old+1<=tonumber("3")'))
        self.assertEqual(r['numeric_loops_lifted'], 0)

    def test_inverted_boolean_single_iteration_lift(self):
        out, r = self.compare('local flag;flag=true;while true do if not flag then break else print("once");flag=false;continue end end')
        self.assertEqual(r['single_iteration_loops_lifted'], 1)

    def test_negative_flag_written_in_body_not_lifted(self):
        out, r = self.compare('local flag;flag=true;while true do if not flag then break else print(flag);flag=false;continue end end')

    def test_top_tested_generic_iterator_lift(self):
        out, r = self.compare(gen)
        self.assertEqual(r['generic_loops_lifted'], 1)
        self.assertIn('for ', out)

    def test_generic_key_live_after_not_lifted(self):
        out, r = self.compare(gen + ';return key')
        self.assertEqual(r['generic_loops_lifted'], 0)

    def test_generic_control_alias_read_preserved_when_lifted(self):
        out, r = self.compare(gen.replace('print(key,value)', 'print(key,value,control)'))
        self.assertEqual(r['generic_loops_lifted'], 1)

    def test_terminal_do_return_can_be_unwrapped(self):
        out, r = self.compare('do print("a");return 4 end')
        self.assertEqual(evaluate(out)[0], [4])

    def test_nonterminal_do_return_remains_scoped_for_valid_syntax(self):
        out, r = self.compare('do return 4 end;print("unreachable")')
        self.assertEqual(evaluate(out)[0], [4])

    def test_direct_truth_of_function_pruned(self):
        out, r = self.compare('local f=print;if f then print("yes") else print("no") end')
        self.assertGreater(r['standard_branches_pruned'], 0)

    def test_direct_truth_of_zero_not_mistaken_for_false(self):
        self.compare('local x=0;if x then print("yes") else print("no") end')

    def test_selected_assignment_to_invalidated_outer_local_kept(self):
        self.compare('local f;local x=0;while x<2 do local g=print;if g then f=g else f=nil end;f(x);x=x+1 end')

    def test_branch_local_does_not_leak(self):
        out, r = self.compare('local f;if true then local nested=print;f=nested end;f("yes")')
if __name__ == '__main__':
    unittest.main()
