import unittest
from moonveil.vendor.moonveil_vm.luai import luatable
from moonveil.stagedvm import code_tables
from moonveil.v2cfg import snapshot, stepper_type, unsupported
from test_staged_replay import setup

class dispatchercontroltests(unittest.TestCase):

    def step(self, source):
        it, sc, code, fn = setup(source)
        st = stepper_type(it, snapshot(it, fn, [code]), [code])
        st.entry_body = fn.body
        return st

    def test_while_continue_advances_to_next_fetch(self):
        st = self.step('function() local regs={};local pc=1;while true do local ins=code[pc];if ins.op==1 then regs[1]=ins.value;pc=2;continue else return regs[1] end end end')
        flow = st.tree(1)
        self.assertEqual(flow['kind'], 'next')
        self.assertEqual(flow['target'], 2)
        self.assertIn('R[1] = 11', flow['statements'])
        self.assertEqual(st.snap['scope'].v['pc'], 1)

    def test_repeat_continue_checks_until(self):
        st = self.step('function() local regs={};local pc=1;repeat local ins=code[pc];regs[1]=ins.value;pc=2;continue until true end')
        flow = st.tree(1)
        self.assertEqual(flow['kind'], 'return')
        self.assertEqual(flow['values'], [])
        self.assertIn('R[1] = 11', flow['statements'])

    def test_repeat_condition_sees_iteration_locals(self):
        st = self.step('function() local regs={};local pc=1;repeat local done=true;local ins=code[pc];regs[1]=ins.value;pc=2;continue until done end')
        self.assertEqual(st.tree(1)['kind'], 'return')

    def test_repeat_continue_does_not_stop_if_false(self):
        st = self.step('function() local regs={};local pc=1;repeat local ins=code[pc];regs[1]=ins.value;pc=2;continue until false end')
        self.assertEqual(st.tree(1)['target'], 2)

    def test_while_continue_checks_condition(self):
        st = self.step('function() local regs={};local pc=1;while pc==1 do local ins=code[pc];regs[1]=ins.value;pc=2;continue end end')
        self.assertEqual(st.tree(1)['kind'], 'return')

    def test_dispatcher_break_has_implicit_return(self):
        st = self.step('function() local regs={};local pc=1;while true do local ins=code[pc];regs[1]=ins.value;break end end')
        self.assertEqual(st.tree(1)['kind'], 'return')

    def test_break_suffix_is_not_silently_discarded(self):
        st = self.step('function() local regs={};local pc=1;while true do local ins=code[pc];regs[1]=ins.value;break end;print("after") end')
        with self.assertRaisesRegex(unsupported, 'suffix'):
            st.tree(1)

    def test_repeat_exit_suffix_is_not_silently_discarded(self):
        st = self.step('function() local regs={};local pc=1;repeat local ins=code[pc];regs[1]=ins.value;continue until true;print("after") end')
        with self.assertRaisesRegex(unsupported, 'suffix'):
            st.tree(1)

    def test_nested_continue_stays_inside_nested_loop(self):
        st = self.step('function() local regs={};local pc=1;while true do local ins=code[pc];for i=1,2 do if i==1 then continue end;regs[1]=ins.value end;pc=2 end end')
        flow = st.tree(1)
        self.assertEqual(flow['target'], 2)
        self.assertEqual(flow['statements'], ['R[1] = 11'])

class taggedauxdiscoverytests(unittest.TestCase):

    def image(self, aux):
        code = luatable()
        row = luatable()
        for i in range(18):
            row.set(i, i)
        code.set(1, row)
        code.set(2, aux)
        return code

    def test_single_scalar_tag_is_discovered(self):
        aux = luatable()
        aux.set(23, False)
        image = self.image(aux)
        self.assertEqual(code_tables(image), [image])

    def test_tag_only_arrays_are_not_instruction_images(self):
        aux = luatable()
        aux.set(23, False)
        image = luatable()
        image.set(1, aux)
        self.assertEqual(code_tables(image), [])

    def test_behavioral_row_is_not_an_image(self):
        aux = luatable()
        aux.set(23, False)
        aux.mt = luatable()
        self.assertEqual(code_tables(self.image(aux)), [])

    def test_function_payload_is_not_scalar_tag(self):
        aux = luatable()
        aux.set(23, lambda: [])
        self.assertEqual(code_tables(self.image(aux)), [])

    def test_nested_aux_is_not_scalar_tag(self):
        aux = luatable()
        aux.set(23, luatable())
        self.assertEqual(code_tables(self.image(aux)), [])
if __name__ == '__main__':
    unittest.main()

class protectedcallreplaytests(unittest.TestCase):

    def test_pcall_is_emitted_not_executed(self):
        from test_v2cfg import replay
        source = 'function() local regs={};local pc=1;while true do local ins=code[pc];local ok,a,b=pcall(regs[0],regs[1]);regs[2]=ok;regs[3]=a;regs[4]=b;pc=2 end end'
        it, sc, code, fn = setup(source)
        step = stepper_type(it, snapshot(it, fn, [code]), [code])
        step.entry_body = fn.body
        flow = step.tree(1)
        self.assertTrue(any(('pcall(' in text for text in flow['statements'])))
        calls = []

        def f(value):
            calls.append(value)
            return [None, 7]
        node, r = replay(flow, {0: f, 1: 4})
        self.assertEqual(calls, [4])
        self.assertIs(r.get(2), True)
        self.assertIsNone(r.get(3))
        self.assertEqual(r.get(4), 7)
        self.assertEqual(node['target'], 2)

    def test_pcall_error_value_preserved(self):
        from test_v2cfg import replay
        from moonveil.vendor.moonveil_vm.luai import luaerror
        source = 'function() local regs={};local pc=1;while true do local ins=code[pc];local ok,a=pcall(regs[0]);regs[1]=ok;regs[2]=a;pc=2 end end'
        it, sc, code, fn = setup(source)
        step = stepper_type(it, snapshot(it, fn, [code]), [code])
        step.entry_body = fn.body
        flow = step.tree(1)

        def fail():
            raise luaerror(b'expected')
        node, r = replay(flow, {0: fail})
        self.assertIs(r.get(1), False)
        self.assertEqual(r.get(2), b'expected')

class taggedauxnormalizationtests(unittest.TestCase):

    def fixture(self, tag):
        source = 'function() local regs={};local pc=1;while true do local ins=code[pc];if ins.op==1 then code[3].value=9;ins.op=2;pc=3 elseif ins.op==2 then pc=3 else regs[1]=ins.value;return regs[1] end end end'
        it, sc, code, fn = setup(source)
        code.get(2).h.clear()
        code.get(2).h.update(tag)
        snap = snapshot(it, fn, [code])
        return (it, code, fn, snap)

    def test_single_tag_decoder_patch_is_transactional(self):
        from moonveil.v2normalize import propose, verify_dominance
        it, code, fn, snap = self.fixture({23: False})
        proposal = propose(it, snap, [code], 1, {}, fn.body)
        self.assertIsNotNone(proposal)
        image, flow, record = proposal
        self.assertEqual(image.get(2).h, {23: False})
        self.assertEqual(code.get(3).get(b'value'), 13)
        self.assertEqual(image.get(3).get(b'value'), 9)
        rows = [{'pc': 1, 'flow': flow}, {'pc': 2, 'blocked_by': 'AUX is not an instruction'}, {'pc': 3, 'flow': {'kind': 'return', 'values': [], 'statements': []}}]
        verify_dominance(rows, [record])
        self.assertTrue(record['dominance_verified'])

    def test_multi_field_gap_is_not_assumed_auxiliary(self):
        from moonveil.v2normalize import propose
        it, code, fn, snap = self.fixture({23: False, 24: True})
        self.assertIsNone(propose(it, snap, [code], 1, {}, fn.body))

    def test_reachable_aux_hole_still_blocks_dominance(self):
        from moonveil.v2normalize import verify_dominance
        record = {'pc': 1, 'targets': [1, 3], 'dominance_verified': False}
        rows = [{'pc': 1, 'flow': {'kind': 'next', 'target': 2, 'statements': []}}, {'pc': 2, 'blocked_by': 'AUX'}]
        verify_dominance(rows, [record])
        self.assertFalse(record['dominance_verified'])
