from builtins import ValueError as valueerror
import unittest
from moonveil.cffsource import recover, candidate, refused
from moonveil.scalarstores import clean as stores
from moonveil.packreduce import clean as packs
from moonveil.exportsource import render
from moonveil.vm import bounded_interpreter
from moonveil.vendor.moonveil_vm.lparse import parse
from moonveil.vendor.moonveil_vm.luai import scope_type, returnex

def evaluate(source):
    it, _ = bounded_interpreter(steps=500000)
    events = []

    def record(*args):
        events.append(args)
        return []
    it.g_value.set(b'print', record)
    try:
        it.block(parse(source), scope_type())
        ret = []
    except returnex as r:
        ret = r.v
    return (ret, events)
cff_value = "local state\nlocal map,lookup\nmap,lookup={[11]=5,[12]=9},function(x) return map[x+10] end\nstate=lookup(1)\nrepeat while true do\n if state==5 then print('a');state=lookup(2)\n elseif state==9 then print('b');state=17;break end\nend until state==17\n"
pack_value = "local s,c,m,u=select,table.create,table.move,table.unpack\nlocal packer=function(...)\n local n=s('#',...)\n local t=c(n,nil)\n m({...},1,n,1,t)\n return {[1]=t,[2]=n}\nend\n"

class controlflowtests(unittest.TestCase):

    def test_dispatch_structure_without_execution(self):
        out, r = recover(cff_value)
        self.assertEqual(r['dispatchers_structured'], 1)
        self.assertNotIn('repeat', out)
        self.assertEqual(evaluate(cff_value), evaluate(out))

    def test_numeric_lookup_helpers_removed(self):
        out, r = recover(cff_value)
        self.assertEqual(r['lookup_calls_folded'], 2)
        self.assertEqual(r['unused_lookup_bindings_removed'], 2)
        self.assertNotIn('function', out)

    def test_application_branch_and_elseif(self):
        src = cff_value.replace("print('b');state=17;break", "if true then print('yes') elseif false then print('no') else print('other') end;state=17;break")
        out, r = recover(src)
        self.assertEqual(r['dispatchers_structured'], 1)
        self.assertEqual(evaluate(src), evaluate(out))

    def test_returns_remain_returns(self):
        src = cff_value.replace("print('b');state=17;break", 'return 4,5')
        out, r = recover(src)
        self.assertEqual(evaluate(src), evaluate(out))

    def test_state_observed_after_loop_not_erased(self):
        src = cff_value + 'return state'
        out, r = recover(src)
        self.assertEqual(r['dispatchers_structured'], 0)
        self.assertEqual(evaluate(src), evaluate(out))

    def test_global_dispatch_state_not_erased(self):
        src = cff_value.replace('local state', 'state=nil')
        out, r = recover(src)
        self.assertEqual(r['dispatchers_structured'], 0)
        self.assertEqual(evaluate(src + 'return state'), evaluate(out + 'return state'))

    def test_missing_dispatch_target_refused(self):
        out, r = recover(cff_value.replace('state=17;break', 'state=99;break'))
        self.assertEqual(r['dispatchers_structured'], 0)
        self.assertTrue(r['rejected_dispatchers'])

    def test_exit_arm_not_silently_skipped(self):
        src = cff_value.replace('until state==17', 'until state==9')
        out, r = recover(src)
        self.assertEqual(r['dispatchers_structured'], 0)
        self.assertIn('repeat', out)

    def test_numeric_map_escape_disables_folding(self):
        src = cff_value.replace('state=lookup(1)', 'local alias=map;alias[11]=9;state=lookup(1)')
        out, r = recover(src)
        self.assertEqual(r['lookup_calls_folded'], 0)
        self.assertEqual(evaluate(src), evaluate(out))

    def test_helper_call_before_initialization_not_folded(self):
        src = cff_value.replace('map,lookup=', 'if false then lookup(1) end;map,lookup=', 1)
        out, r = recover(src)
        self.assertEqual(r['lookup_calls_folded'], 2)
        self.assertEqual(evaluate(src), evaluate(out))

    def test_dynamic_state_change_refused(self):
        src = cff_value.replace('state=lookup(2)', 'state=tonumber("9")')
        out, r = recover(src)
        self.assertEqual(r['dispatchers_structured'], 0)
        self.assertEqual(evaluate(src), evaluate(out))

    def test_exit_without_break_is_not_invented(self):
        out, r = recover(cff_value.replace('state=17;break', 'state=17'))
        self.assertEqual(r['dispatchers_structured'], 0)
        self.assertTrue(r['rejected_dispatchers'])

    def test_exit_continue_is_not_a_break(self):
        out, r = recover(cff_value.replace('state=17;break', 'state=17;continue'))
        self.assertEqual(r['dispatchers_structured'], 0)

    def test_unused_lookup_call_statement_can_be_removed(self):
        src = cff_value.replace('state=lookup(1)', 'lookup(1);state=lookup(1)')
        out, r = recover(src)
        self.assertEqual(evaluate(src), evaluate(out))

    def test_generated_continue_survives_second_decoder_pass(self):
        src = 'local n=0;' + cff_value.replace("print('a');state=lookup(2)", 'n=n+1;print(n);if n<2 then state=5 else state=lookup(2) end')
        out, r = candidate(src)
        self.assertNotIn('__moonveil_adapter_', out)
        self.assertEqual(evaluate(src), evaluate(out))

    def test_intentional_json_control_escape_map_preserved(self):
        src = cff_value + 'local m={["\\\\008"]="\\\\\\\\b",["\\\\012"]="\\\\\\\\f"};return m["\\\\008"]'
        src = src[:src.index(';return')]
        out, r = candidate(src)
        self.assertEqual(evaluate(src), evaluate(out))

    def test_intentional_json_decoder_escape_map_preserved(self):
        src = cff_value + 'local m={b="\\\\008",f="\\\\012"};print(m.b,m.f)'
        out, r = candidate(src)
        self.assertEqual(evaluate(src), evaluate(out))

    def test_control_range_pattern_remains_escaped(self):
        src = cff_value + 'print("[%z\\\\001-\\\\031]")'
        out, r = candidate(src)
        self.assertEqual(evaluate(src), evaluate(out))

    def test_adapter_name_must_not_escape_export(self):
        with self.assertRaisesRegex(valueerror, 'unresolved VM'):
            render('__moonveil_adapter_continue__()')

    def test_plain_source_not_promoted(self):
        with self.assertRaises(refused):
            candidate('print("not obfuscated")')

    def test_unresolved_binary_source_not_promoted(self):
        with self.assertRaisesRegex(refused, 'binary/encoded'):
            candidate(cff_value + 'print("\\255")')

    def test_branded_candidate_has_no_extra_comments(self):
        out, r = candidate(cff_value)
        text, checks = render(out)
        self.assertTrue(checks['single_banner_only'])
        self.assertEqual(evaluate(cff_value), evaluate(text))

class scalarstoretests(unittest.TestCase):

    def equivalent(self, src):
        out, r = stores(src)
        self.assertEqual(evaluate(src), evaluate(out))
        return (out, r)

    def test_overwritten_scalar_removed(self):
        out, r = self.equivalent('local x;x="encoded";x=2;return x')
        self.assertNotIn('encoded', out)
        self.assertGreater(r['scalar_stores_removed'], 0)

    def test_overwritten_store_in_branch_outer_local(self):
        out, r = self.equivalent('local x;if true then x="encoded";x=2;print(x) end')
        self.assertNotIn('encoded', out)

    def test_captured_store_preserved(self):
        self.equivalent('local x=1;local function f() print(x) end; f();x=2;f()')

    def test_effectful_rhs_preserved(self):
        out, r = self.equivalent('local function f() print("effect");return 2 end;local x=f();x=3;return x')
        self.assertIn('effect', out)

    def test_global_writes_preserved(self):
        out, r = self.equivalent('X=2;X=3;return X')
        self.assertIn('X = 2', out)

    def test_branch_boundary_preserves_incoming_value(self):
        self.equivalent('local x=1;if false then x=2 end;return x')

    def test_local_declaration_keeps_scope(self):
        self.equivalent('x=7;do local x=1;x=2;print(x) end;return x')

    def test_loop_reads_are_not_lost(self):
        self.equivalent('local x=1;while x<3 do x=x+1 end;return x')

    def test_store_killed_on_both_branches_removed(self):
        out, r = self.equivalent('local x;x="encoded";if true then x=2 else x=3 end;return x')
        self.assertNotIn('encoded', out)

    def test_store_needed_on_one_branch_kept(self):
        self.equivalent('local x=1;if false then x=2 end;print(x)')

    def test_continue_keeps_next_iteration_dependencies(self):
        self.equivalent('local x=0;local n=0;while n<4 do n=n+1;x=x+1;if n<3 then continue end;print(x) end;return x')

    def test_repeat_condition_reads_store(self):
        self.equivalent('local x=0;repeat x=x+1 until x==3;return x')

    def test_write_only_reserved_global_name_can_export(self):
        out, _ = render('R={};print("ok")')
        self.assertIn('R = {}', out)

class packtests(unittest.TestCase):

    def equivalent(self, tail):
        src = pack_value + tail
        out, r = packs(src)
        self.assertEqual(evaluate(src), evaluate(out))
        return (out, r)

    def test_constant_projection(self):
        out, r = self.equivalent('local t=packer("hello");return u(t[1],1,t[2])')
        self.assertEqual(r['pack_projections_removed'], 1)

    def test_nil_multiple_returns_preserved(self):
        out, r = self.equivalent('local function f() return 2,nil,4 end;local t=packer(f());return u(t[1],1,t[2])')
        self.assertEqual(r['pack_projections_removed'], 1)

    def test_effectful_receiver_order_preserved(self):
        out, r = self.equivalent('local function f() print("first");return 2 end;local function g() print("second");return 3 end;local t=packer(f());print(g(),u(t[1],1,t[2]))')
        self.assertEqual(r['pack_projections_removed'], 0)

    def test_constant_can_project_into_call(self):
        out, r = self.equivalent('local t=packer("hello");print(u(t[1],1,t[2]))')
        self.assertEqual(r['pack_projections_removed'], 1)

    def test_pack_escape_not_removed(self):
        out, r = self.equivalent('local t=packer(2);print(u(t[1],1,t[2]));return t[2]')
        self.assertEqual(r['pack_projections_removed'], 0)

    def test_captured_pack_not_removed(self):
        out, r = self.equivalent('local t=packer(2);local function f() return u(t[1],1,t[2]) end;return f()')
        self.assertEqual(r['pack_projections_removed'], 0)

    def test_modified_helper_body_not_recognized(self):
        src = pack_value.replace('local n=s(', 'print("extra");local n=s(') + 'local t=packer(3);return u(t[1],1,t[2])'
        out, r = packs(src)
        self.assertEqual(r['pack_projections_removed'], 0)
        self.assertEqual(evaluate(src), evaluate(out))

    def test_noncanonical_count_not_removed(self):
        out, r = self.equivalent('local t=packer(2);return u(t[1],1,1)')
        self.assertEqual(r['pack_projections_removed'], 0)
