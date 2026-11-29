import json, os, tempfile, unittest
from pathlib import Path as path_value
from unittest.mock import patch
from moonveil.vm import bounded_interpreter
from moonveil.v2helpers import install
from moonveil.v2cfg import snapshot, stepper_type, unsupported, expr_type
from moonveil.v2facts import infer, replay
from moonveil.v2source import emit
from moonveil.stagedvm import construct, code_tables, recover
from moonveil.sourcecleanup import cleanup
from moonveil.exportsource import render
from moonveil.vendor.moonveil_vm.lparse import parse
from moonveil.vendor.moonveil_vm.luai import scope_type, luatable, luafunction, returnex

def setup(source):
    it, _ = bounded_interpreter()
    install(it)
    sc = scope_type()
    code = luatable()
    for i, op in [(1, 1), (2, 2), (3, 3)]:
        row = luatable()
        row.set(b'op', op)
        row.set(b'value', i + 10)
        code.set(i, row)
    sc.v['code'] = code
    fn = it.ev(parse('return ' + source)[0][1][0], sc)
    return (it, sc, code, fn)
base_value = 'function()\nlocal regs={};local frame={[1]=1}\nwhile true do local ins=code[frame[1]]\nif ins.op==1 then regs[1]=ins.value;frame[1]=2\nelseif ins.op==2 then regs[2]=ins.value;frame[1]=3\nelse return regs[1],regs[2] end\nend end'

class indexedframereplaytests(unittest.TestCase):

    def test_indexed_pc_replaced_in_clone(self):
        it, sc, code, fn = setup(base_value)
        snap = snapshot(it, fn, [code])
        self.assertEqual(snap['register_name'], 'regs')
        st = stepper_type(it, snap, [code])
        st.entry_body = fn.body
        self.assertEqual(st.tree(2)['target'], 3)
        self.assertEqual(snap['scope'].v['frame'].get(1), 1)
        self.assertIn('R[2] = 12', st.tree(2)['statements'])

    def test_register_table_inside_indexed_frame(self):
        src = base_value.replace('local regs={};local frame={[1]=1}', 'local frame={[1]=1,[2]={}}').replace('regs[', 'frame[2][')
        it, sc, code, fn = setup(src)
        snap = snapshot(it, fn, [code])
        self.assertEqual(snap['register_name'], 'frame[2]')
        st = stepper_type(it, snap, [code])
        st.entry_body = fn.body
        self.assertIn('R[1] = 11', st.tree(1)['statements'])

    def test_prior_initializer_loop_not_chosen(self):
        it, sc, code, fn = setup(base_value.replace('while true do local ins', 'local x=0;while x<1 do x=x+1 end;while true do local ins'))
        snap = snapshot(it, fn, [code])
        st = stepper_type(it, snap, [code])
        st.entry_body = fn.body
        self.assertEqual(st.tree(2)['target'], 3)

    def test_private_dispatch_closure_scope_rebound_transactionally(self):
        src = 'function() local regs={};local pc=1;local function fetch() return code[pc] end\nlocal function step() local ins=fetch();if ins.op==1 then regs[1]=ins.value;pc=2 elseif ins.op==2 then regs[2]=ins.value;pc=3 else return true end end\nwhile true do if step() then return regs[1],regs[2] end end end'
        it, sc, code, fn = setup(src)
        snap = snapshot(it, fn, [code])
        st = stepper_type(it, snap, [code])
        st.entry_body = fn.body
        self.assertEqual(st.tree(2)['target'], 3)
        self.assertEqual(snap['scope'].v['pc'], 1)
        self.assertFalse(snap['registers'].h)
        self.assertEqual(st.tree(1)['target'], 2)

    def test_captured_register_storage_rebound(self):
        src = '(function() local regs={};return function() local pc=1\nwhile true do local ins=code[pc];if ins.op==1 then regs[1]=ins.value;pc=2 elseif ins.op==2 then regs[2]=ins.value;pc=3 else return regs[1] end end end end)()'
        it, sc, code, fn = setup(src)
        snap = snapshot(it, fn, [code])
        st = stepper_type(it, snap, [code])
        st.entry_body = fn.body
        self.assertEqual(st.tree(2)['target'], 3)
        self.assertFalse(snap['registers'].h)

    def test_nonconstant_pc_frame_path_refused(self):
        it, sc, code, fn = setup(base_value.replace('local regs={};', 'local slot=1;local regs={};').replace('code[frame[1]]', 'code[frame[slot]]'))
        with self.assertRaisesRegex(unsupported, 'nonconstant'):
            snapshot(it, fn, [code])

    def test_no_application_global_frame_path(self):
        it, sc, code, fn = setup(base_value.replace('code[frame[1]]', 'code[globalpc]'))
        with self.assertRaises(unsupported):
            snapshot(it, fn, [code])

    def test_known_type_only_applies_to_captured_builtin(self):
        it, sc, code, fn = setup(base_value)
        st = stepper_type(it, snapshot(it, fn, [code]), [code])
        st.events = []
        st.tempno = 1
        self.assertEqual(st.call(it.g_value.get(b'type'), [expr_type('R[0]', known_type='function')]), [b'function'])

    def test_all_discovered_closures_survive_run_reset(self):
        it, sc, code, fn = setup(base_value)
        st = stepper_type(it, snapshot(it, fn, [code]), [code])
        st.entry_body = fn.body
        child = luafunction([], False, fn.body, sc, it)
        fake = lambda *a: [child]
        st.pc = 1
        st.tempno = 1
        st.closure_count = 0
        st.events = []
        st.call(fake, [])
        self.assertEqual(len(st.all_closures), 1)
        st.run(2)
        self.assertEqual(len(st.all_closures), 1)

def nxt(pc, statements=()):
    return {'kind': 'next', 'target': pc, 'statements': list(statements)}

def terminal():
    return {'kind': 'return', 'values': [], 'statements': []}

def guard(yes, no, condition="(_type == 'function')", statements=('local _value = R[0]', 'local _type = type(_value)')):
    return {'kind': 'branch', 'condition': condition, 'statements': list(statements), 'yes': yes, 'no': no}

class typefacttests(unittest.TestCase):

    def test_positive_type_guard_fact(self):
        facts = infer([{'pc': 1, 'flow': guard(nxt(2), terminal())}, {'pc': 2, 'blocked_by': 'hole'}])
        self.assertEqual(facts[2], {0: 'function'})

    def test_inverted_type_guard_fact(self):
        facts = infer([{'pc': 1, 'flow': guard(terminal(), nxt(2), "(not (_type == 'function'))")}, {'pc': 2}])
        self.assertEqual(facts[2], {0: 'function'})

    def test_not_equal_negative_edge_fact(self):
        facts = infer([{'pc': 1, 'flow': guard(terminal(), nxt(2), "(_type ~= 'function')")}, {'pc': 2}])
        self.assertEqual(facts[2], {0: 'function'})

    def test_unknown_predecessor_erases_fact(self):
        flow = {'kind': 'branch', 'condition': 'unknown', 'statements': [], 'yes': guard(nxt(2), terminal()), 'no': nxt(2)}
        self.assertEqual(infer([{'pc': 1, 'flow': flow}, {'pc': 2}])[2], {})

    def test_register_overwrite_erases_fact(self):
        rows = [{'pc': 1, 'flow': guard(nxt(2), terminal())}, {'pc': 2, 'flow': nxt(3, ['R[0] = nil'])}, {'pc': 3}]
        self.assertEqual(infer(rows)[3], {})

    def test_dynamic_register_overwrite_erases_all_facts(self):
        rows = [{'pc': 1, 'flow': guard(nxt(2), terminal())}, {'pc': 2, 'flow': nxt(3, ['R[index] = nil'])}, {'pc': 3}]
        self.assertEqual(infer(rows)[3], {})

    def test_stale_type_alias_does_not_describe_overwritten_register(self):
        flow = guard(nxt(2), terminal(), statements=['local _value=R[0]', 'local _type=type(_value)', 'R[0]=nil'])
        self.assertEqual(infer([{'pc': 1, 'flow': flow}, {'pc': 2}])[2], {})

    def test_conflicting_type_edge_is_unreachable(self):
        rows = [{'pc': 1, 'flow': guard(nxt(2), terminal())}, {'pc': 2, 'flow': guard(nxt(3), nxt(4), "(_type == 'table')")}, {'pc': 3}, {'pc': 4}]
        facts = infer(rows)
        self.assertNotIn(3, facts)
        self.assertEqual(facts[4], {0: 'function'})

    def test_entry_backedge_does_not_invent_fact(self):
        rows = [{'pc': 1, 'flow': nxt(2)}, {'pc': 2, 'flow': guard(nxt(1), terminal())}]
        self.assertEqual(infer(rows)[1], {})

    def test_replay_rejects_new_backedge_invalidating_fact(self):
        rows = [{'pc': 1, 'flow': guard(nxt(2), terminal())}, {'pc': 2, 'blocked_by': 'hole'}]

        class fake_type:

            def __init__(self, *a, **k):
                self.all_closures = []

            def tree(self, *a, **k):
                return nxt(2, ['R[0] = nil'])
        with patch('moonveil.v2cfg.stepper_type', fake_type):
            self.assertEqual(replay(None, None, [], rows, {}, ()), 0)
        self.assertEqual(rows[1], {'pc': 2, 'blocked_by': 'hole'})

    def test_replay_accepts_preserving_loop(self):
        rows = [{'pc': 1, 'flow': guard(nxt(2), terminal())}, {'pc': 2, 'blocked_by': 'hole'}]

        class fake_type:

            def __init__(self, *a, **k):
                self.all_closures = []

            def tree(self, *a, **k):
                return nxt(2)
        with patch('moonveil.v2cfg.stepper_type', fake_type):
            self.assertEqual(replay(None, None, [], rows, {}, ()), 1)
        self.assertTrue(rows[1]['contextual_types_verified'])

def cfg(rows):
    return {'prototypes': [{'instructions': rows, 'normalization': []}], 'discovery_errors': []}

class reachabilityemissiontests(unittest.TestCase):

    def test_unreachable_hole_omitted(self):
        result = emit(cfg([{'pc': 1, 'flow': terminal()}, {'pc': 2, 'blocked_by': 'empty aux'}]))
        self.assertEqual(result['instructions'], 1)

    def test_reachable_hole_refused(self):
        with self.assertRaisesRegex(unsupported, 'reachable blocked'):
            emit(cfg([{'pc': 1, 'flow': nxt(2)}, {'pc': 2, 'blocked_by': 'hole'}]))

    def test_missing_reachable_target_refused(self):
        with self.assertRaises(unsupported):
            emit(cfg([{'pc': 1, 'flow': nxt(9)}]))

    def test_unverified_context_fact_refused(self):
        with self.assertRaisesRegex(unsupported, 'unverified'):
            emit(cfg([{'pc': 1, 'flow': terminal(), 'contextual_types': {'0': 'function'}}]))

    def test_write_only_top_removed_but_call_not_removed(self):
        d = cfg([{'pc': 1, 'flow': {'kind': 'return', 'values': [], 'statements': ['top = 6', 'print(1)']}}])
        out = emit(d)['source']
        self.assertNotIn('top', out)
        self.assertIn('print(1)', out)

    def test_observed_top_remains_blocked(self):
        with self.assertRaisesRegex(unsupported, 'top'):
            emit(cfg([{'pc': 1, 'flow': {'kind': 'return', 'values': ['top'], 'statements': ['top = 6']}}]))

class stagedconstructortests(unittest.TestCase):

    def test_final_callee_not_invoked(self):
        src = 'local code={{[1]=1,[2]=2,[3]=3,[4]=4,[5]=5,[6]=6,[7]=7,[8]=8}};return (function() print(code[1]) end)()'
        it, c, entry, tables = construct(src)
        self.assertIsInstance(entry, luafunction)
        self.assertEqual(len(tables), 1)

    def test_application_call_in_initializer_blocked(self):
        with self.assertRaisesRegex(unsupported, 'application call'):
            construct('print(123);return (function() end)()')

    def test_nonempty_final_arguments_not_evaluated(self):
        with self.assertRaisesRegex(unsupported, 'arguments'):
            construct('return (function() end)(print(123))')

    def test_empty_aux_image_supported(self):
        image = luatable()
        row = luatable()
        for i in range(8):
            row.set(i, i)
        image.set(1, row)
        image.set(2, luatable())
        self.assertEqual(code_tables(image), [image])

    def test_empty_only_image_not_accepted(self):
        image = luatable()
        image.set(1, luatable())
        self.assertFalse(code_tables(image))

    def test_default_export_style_on_specialized_known_truth_branch(self):
        source = 'local _ENV=getfenv and getfenv() or _ENV;local f;local g=_ENV.print;if g then f=g else f=nil end;f("hello")'
        text, stats = cleanup(source, standard_globals=True)
        self.assertTrue(stats['standard_environment_specialized'])
        text, _ = render(text)
        self.assertIn("print('hello')", text)

class publicstagedfixturetests(unittest.TestCase):

    @unittest.skipUnless(os.environ.get('MOONVEIL_ALL_SAMPLES'), 'optional selected-input fixture')
    def test_original_input_and_final_source_have_same_modeled_prints(self):
        path = path_value(os.environ['MOONVEIL_ALL_SAMPLES']) / 'v1.4.3/35deccecb2ce4adb.lua'
        with tempfile.TemporaryDirectory() as directory:
            report = recover(path.read_text(), directory)
            self.assertEqual(report['status'], 'source_candidate', report)
            candidate = (path_value(directory) / 'staged-candidate.lua').read_text()
        it, c, entry, tables = construct(path.read_text())
        c['remaining'] = 2000000
        original = []
        it.g_value.set(b'print', lambda *v: original.append(v) or [])
        it.call(entry, [])
        it, c = bounded_interpreter()
        install(it)
        new = []
        it.g_value.set(b'print', lambda *v: new.append(v) or [])
        try:
            it.block(parse(candidate), scope_type())
        except returnex:
            pass
        self.assertEqual(original, new)
        self.assertEqual(len(new), 16)
        self.assertEqual(new[-1], (b'hello world!',))
if __name__ == '__main__':
    unittest.main()
