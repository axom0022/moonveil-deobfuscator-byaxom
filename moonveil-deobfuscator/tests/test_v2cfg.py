from builtins import AssertionError as assertionerror, BaseException as baseexception, Exception as exception
import json, os, tempfile, unittest
from pathlib import Path as path_value
from moonveil.vm import bounded_interpreter
from moonveil.v2cfg import snapshot, stepper_type, expr_type, expansion, registers_type, varpack, unsupported, render_cfg, recover_cfg
from moonveil.v2keys import literal_returns
from moonveil.v2const import optimize
from moonveil.v2structure import structure, structureerror
from moonveil.v2source import emit
from moonveil.vendor.moonveil_vm.lparse import parse
from moonveil.vendor.moonveil_vm.luai import scope_type, luatable, returnex, truthy
vm = 'function()\n local regs={}\n local pc=1\n while true do\n  local ins=code[pc]\n  if ins.op==1 then\n   if regs[1] then pc=3 else pc=2 end\n  elseif ins.op==2 then\n   regs[1]=false;regs[2]=7;pc=pc+1\n  elseif ins.op==3 then\n   local old=regs[1]\n   regs[1]=old+1\n   if old+1<regs[2] then pc=1 else pc=2 end\n  elseif ins.op==4 then\n   local t={};regs[1]=t;regs[2]=t;t[1]=5;pc=2\n  elseif ins.op==5 then\n   print("not executed");pc=2\n  elseif ins.op==6 then\n   ins.op=2\n  elseif ins.op==7 then\n   code[2].op=2;ins.op=10;pc=2\n  elseif ins.op==8 then\n   code[2].op=regs[1];pc=2\n  elseif ins.op==9 then\n   regs[1]=1;code[2].op=2;pc=2\n  elseif ins.op==10 then pc=pc+1\n  elseif ins.op==11 then code[2].op=2;pc=2\n  elseif ins.op==12 then code[3].op=2;ins.op=10;pc=2\n  elseif ins.op==13 then code[2].op=2;ins.op=2;pc=2\n  else return end\n end\nend'

def fixture(op):
    it, _ = bounded_interpreter()
    sc = scope_type()
    code = luatable()
    for pc, n in enumerate([op, 0, 0], 1):
        ins = luatable()
        ins.set(b'op', n)
        code.set(pc, ins)
    sc.v['code'] = code
    entry = it.ev(parse('return ' + vm)[0][1][0], sc)
    snap = snapshot(it, entry, [code])
    step = stepper_type(it, snap, [code])
    step.entry_body = entry.body
    return (it, entry, code, step)

def replay(flow, registers, globals=None):
    it, _ = bounded_interpreter()
    scope = scope_type()
    r = luatable()
    for k, v in registers.items():
        r.set(k, v)
    scope.v['R'] = r
    scope.v['_ENV'] = it.g_value
    if globals:
        for k, v in globals.items():
            it.g_value.set(k, v)
    node = flow
    while True:
        for statement in node.get('statements', []):
            it.block(parse(statement), scope)
        if node['kind'] == 'branch':
            cond = it.ev(parse('return ' + node['condition'])[0][1][0], scope)
            node = node['yes'] if truthy(cond) else node['no']
            continue
        return (node, r)

class instructiontests(unittest.TestCase):

    def test_both_branch_edges_recovered(self):
        it, entry, code, step = fixture(1)
        flow = step.tree(1)
        self.assertEqual(flow['kind'], 'branch')
        self.assertEqual({flow['yes']['target'], flow['no']['target']}, {2, 3})

    def test_register_reads_frozen_before_write(self):
        it, entry, code, step = fixture(3)
        flow = step.tree(1)
        outcome, regs = replay(flow, {1: 5, 2: 7})
        self.assertEqual(regs.get(1), 6)
        self.assertEqual(outcome['target'], 1)
        outcome, regs = replay(flow, {1: 6, 2: 7})
        self.assertEqual(regs.get(1), 7)
        self.assertEqual(outcome['target'], 2)

    def test_branch_prefix_is_not_repeated(self):
        it, entry, code, step = fixture(1)
        flow = step.tree(1)
        self.assertEqual(len(flow['statements']), 1)
        self.assertEqual(flow['yes']['statements'], [])
        self.assertEqual(flow['no']['statements'], [])

    def test_application_table_identity_preserved(self):
        it, entry, code, step = fixture(4)
        flow = step.tree(1)
        outcome, r = replay(flow, {})
        self.assertIs(r.get(1), r.get(2))
        self.assertEqual(r.get(1).get(1), 5)

    def test_external_call_not_invoked_during_recovery(self):
        it, entry, code, step = fixture(5)

        def forbidden(*args):
            raise assertionerror('host print was invoked')
        it.g_value.set(b'print', forbidden)
        flow = step.tree(1)
        self.assertTrue(any(('not executed' in s for s in flow['statements'])))

    def test_methods_restored_on_failure_and_success(self):
        it, entry, code, step = fixture(1)
        before = {k: getattr(it, k) for k in step.saved}
        step.tree(1)
        for k, v in before.items():
            self.assertEqual(getattr(it, k), v)
        with self.assertRaises(baseexception):
            step.run(1)
        for k, v in before.items():
            self.assertEqual(getattr(it, k), v)

    def test_variable_result_assignment_offsets(self):
        it, entry, code, step = fixture(1)
        values = step.fixed([True, expansion('result')], 4)
        self.assertEqual(values, [True, expr_type('result[1]'), expr_type('result[2]'), expr_type('result[3]')])

    def test_symbolic_numeric_value_is_not_false_at_zero(self):
        it, entry, code, step = fixture(1)
        step.run(2)
        self.assertTrue(step.choose(0))
        self.assertTrue(step.choose(expr_type('top', known_truth=True)))

    def test_nil_is_not_a_synthetic_upvalue(self):
        it, entry, code, step = fixture(1)
        step.run(2)
        step.upvalues = None
        with self.assertRaises(exception):
            step.index(None, 2)

    def test_dynamic_pack_count_not_assumed(self):
        p = varpack([], expansion('result'))
        self.assertEqual(p.get(b'n'), expr_type('result.n'))
        self.assertEqual(p.get(3), expr_type('result[3]'))

    def test_local_instruction_rewrite_does_not_mutate_input(self):
        it, entry, code, step = fixture(6)
        flow = step.tree(1)
        self.assertEqual(flow['kind'], 'next')
        self.assertEqual(flow['target'], 2)
        self.assertEqual(code.get(1).get(b'op'), 6)
        outcome, regs = replay(flow, {})
        self.assertIs(regs.get(1), False)
        self.assertEqual(regs.get(2), 7)

    def test_cross_instruction_rewrite_refused(self):
        it, entry, code, step = fixture(7)
        with self.assertRaisesRegex(unsupported, 'cross-instruction'):
            step.tree(1)
        self.assertEqual(code.get(2).get(b'op'), 0)

    def test_constant_stub_normalization_is_transactional(self):
        it, entry, code, step = fixture(7)
        cfg = recover_cfg(it, entry, [code])
        proto = cfg['prototypes'][0]
        self.assertEqual(proto['decoded_instructions'], 3)
        self.assertEqual(len(proto['normalization']), 1)
        self.assertTrue(proto['normalization'][0]['dominance_verified'])
        self.assertEqual(code.get(2).get(b'op'), 0)
        self.assertFalse(cfg['recovery_complete'])

    def test_normalizer_rejects_application_input(self):
        from moonveil.v2normalize import propose
        it, entry, code, step = fixture(8)
        self.assertIsNone(propose(it, step.snap, [code], 1, {}, entry.body))
        self.assertEqual(code.get(2).get(b'op'), 0)

    def test_normalizer_rejects_application_side_effects(self):
        from moonveil.v2normalize import propose
        it, entry, code, step = fixture(9)
        self.assertIsNone(propose(it, step.snap, [code], 1, {}, entry.body))
        self.assertEqual(code.get(2).get(b'op'), 0)

    def test_non_disabling_or_nonadjacent_stubs_rejected(self):
        from moonveil.v2normalize import propose
        for opcode in (11, 12, 13):
            with self.subTest(opcode=opcode):
                it, entry, code, step = fixture(opcode)
                self.assertIsNone(propose(it, step.snap, [code], 1, {}, entry.body))
                self.assertEqual(code.get(1).get(b'op'), opcode)
                self.assertEqual(code.get(2).get(b'op'), 0)
                self.assertEqual(code.get(3).get(b'op'), 0)

    def test_normalized_target_bypass_is_not_verified(self):
        from moonveil.v2normalize import verify_dominance
        rows = [{'pc': 1, 'flow': {'kind': 'branch', 'yes': {'kind': 'next', 'target': 2}, 'no': {'kind': 'next', 'target': 3}}}, {'pc': 2, 'flow': {'kind': 'next', 'target': 3}}, {'pc': 3, 'flow': {'kind': 'return'}}]
        records = [{'pc': 2, 'targets': [2, 3], 'dominance_verified': False}]
        verify_dominance(rows, records)
        self.assertFalse(records[0]['dominance_verified'])
        self.assertEqual(records[0]['bypass_targets'], [3])
        proto = {'instructions': rows, 'normalization': records}
        self.assertEqual(literal_returns(proto)['keys'], [])
        with self.assertRaisesRegex(unsupported, 'dominance'):
            emit({'prototypes': [proto]})

    def test_instruction_data_observation_before_stub_blocks_dominance(self):
        from moonveil.v2normalize import verify_dominance
        rows = [{'pc': 1, 'flow': {'kind': 'next', 'target': 2}, 'instruction_reads': [3]}, {'pc': 2, 'flow': {'kind': 'next', 'target': 3}}, {'pc': 3, 'flow': {'kind': 'return'}}]
        records = [{'pc': 2, 'targets': [2, 3], 'dominance_verified': False}]
        verify_dominance(rows, records)
        self.assertFalse(records[0]['dominance_verified'])
        self.assertEqual(records[0]['bypass_targets'], [1])

    def test_normalized_target_with_reachable_hole_is_not_verified(self):
        from moonveil.v2normalize import verify_dominance
        records = [{'pc': 1, 'targets': [1, 2], 'dominance_verified': False}]
        verify_dominance([{'pc': 1, 'flow': {'kind': 'next', 'target': 2}}, {'pc': 2, 'blocked_by': 'unknown'}], records)
        self.assertFalse(records[0]['dominance_verified'])

    def test_exact_vararg_copy_adapter(self):
        it, entry, code, step = fixture(1)
        step.run(2)
        text = 'function(dst,start,...) local values={...}; local n=select("#",...); for i=1,n do dst[start+i-1]=values[i] end end'
        fn = it.ev(parse('return ' + text)[0][1][0], scope_type())
        self.assertTrue(step.is_vararg_copy(fn))
        target = luatable()
        self.assertEqual(step.call(fn, [target, 1, expansion('result')]), [])
        self.assertEqual(step.index(target, 3), expr_type('result[3]'))

    def test_vararg_copy_wrong_offset_rejected(self):
        it, entry, code, step = fixture(1)
        text = 'function(dst,start,...) local values={...}; local n=select("#",...); for i=1,n do dst[start+i-2]=values[i] end end'
        fn = it.ev(parse('return ' + text)[0][1][0], scope_type())
        self.assertFalse(step.is_vararg_copy(fn))

    def test_number_truthiness_not_inferred_for_overloaded_arithmetic(self):
        it, entry, code, step = fixture(1)
        step.run(2)
        sc = scope_type()
        sc.v.update(a=expr_type('a'), b=expr_type('b'))
        value = step.binop(('bin', '+', ('name', 'a'), ('name', 'b')), sc)
        self.assertIsNone(value.known_truth)

    def test_every_pc_attempted(self):
        it, entry, code, step = fixture(1)
        cfg = recover_cfg(it, entry, [code])
        self.assertEqual(cfg['attempted_instructions'], 3)
        self.assertEqual(cfg['decoded_instructions'], 3)
        self.assertFalse(cfg['recovery_complete'])
        self.assertIn('if ', render_cfg(cfg))

class constantandstructuretests(unittest.TestCase):

    def test_abstract_keys_explore_both_paths_without_calling(self):
        p = {'instructions': [{'pc': 1, 'flow': {'kind': 'branch', 'condition': 'unknown()', 'statements': [], 'yes': {'kind': 'return', 'values': ["'aaaaaaaa'"], 'statements': []}, 'no': {'kind': 'return', 'values': ["'bbbbbbbb'"], 'statements': []}}}]}
        r = literal_returns(p)
        self.assertEqual(set(r['keys']), {b'aaaaaaaa'.hex(), b'bbbbbbbb'.hex()})
        self.assertEqual(r['host_api_calls_executed'], 0)

    def test_unknown_key_return_remains_incomplete(self):
        p = {'instructions': [{'pc': 1, 'flow': {'kind': 'return', 'values': ['call()'], 'statements': []}}]}
        self.assertTrue(literal_returns(p)['incomplete'])

    def test_constant_pruning_keeps_statements(self):
        graph = {'a': {'kind': 'branch', 'statements': ['local x = false'], 'condition': 'x', 'yes': 'b', 'no': 'c'}, 'b': {'kind': 'return', 'terminal': 'return 1'}, 'c': {'kind': 'return', 'terminal': 'return 2'}}
        r = optimize(graph, 'a')
        self.assertEqual(r['pruned_branches'], 1)
        self.assertEqual(graph['a']['statements'], ['local x = false'])
        self.assertEqual(graph['a']['target'], 'c')

    def test_loop_join_does_not_assume_initial_constant(self):
        graph = {'a': {'kind': 'next', 'target': 'b', 'statements': ['r1 = 1']}, 'b': {'kind': 'branch', 'condition': 'r1 < 3', 'yes': 'c', 'no': 'd', 'statements': []}, 'c': {'kind': 'next', 'target': 'b', 'statements': ['r1 = r1 + 1']}, 'd': {'kind': 'return', 'terminal': 'return', 'statements': []}}
        optimize(graph, 'a')
        self.assertEqual(graph['b']['kind'], 'branch')

    def test_diamond_structuring(self):
        graph = {'a': {'kind': 'branch', 'condition': 'x', 'yes': 'b', 'no': 'c'}, 'b': {'kind': 'next', 'target': 'd', 'statements': ['x=1']}, 'c': {'kind': 'next', 'target': 'd', 'statements': ['x=2']}, 'd': {'kind': 'return', 'terminal': 'return x'}}
        text = structure(graph, 'a')
        self.assertIn('if x then', text)
        self.assertEqual(text.count('return x'), 1)

    def test_natural_loop_structuring(self):
        graph = {'a': {'kind': 'branch', 'condition': 'x', 'yes': 'b', 'no': 'c'}, 'b': {'kind': 'next', 'target': 'a', 'statements': ['x=false']}, 'c': {'kind': 'return', 'terminal': 'return'}}
        text = structure(graph, 'a')
        self.assertIn('while true do', text)
        self.assertIn('break', text)

    def test_infinite_scc_not_silently_dropped(self):
        with self.assertRaises(structureerror):
            structure({'a': {'kind': 'next', 'target': 'a'}}, 'a')

    def test_unknown_target_rejected(self):
        with self.assertRaises(structureerror):
            structure({'a': {'kind': 'next', 'target': 'missing'}}, 'a')

class sourcetests(unittest.TestCase):

    def test_synthetic_source_local_names_bound(self):
        cfg = {'prototypes': [{'instructions': [{'pc': 1, 'flow': {'kind': 'return', 'values': ['tmp'], 'statements': ['local _t1 = 3', 'R[1] = _t1', 'local tmp = R[1]']}}]}]}
        result = emit(cfg)
        self.assertNotIn('= _t1', result['source'])
        it, _ = bounded_interpreter()
        with self.assertRaises(returnex) as returned:
            it.block(parse(result['source']), scope_type())
        self.assertEqual(returned.exception.v, [3])
        self.assertFalse(result['recovery_complete'])

    def test_holes_never_emit_source(self):
        with self.assertRaises(unsupported):
            emit({'prototypes': [{'instructions': [{'pc': 1, 'blocked_by': 'unknown'}]}]})

    def test_dynamic_registers_rejected(self):
        cfg = {'prototypes': [{'instructions': [{'pc': 1, 'flow': {'kind': 'return', 'values': ['R[x]'], 'statements': []}}]}]}
        with self.assertRaises(unsupported):
            emit(cfg)

    def test_unbound_child_rejected(self):
        cfg = {'prototypes': [{'instructions': [{'pc': 1, 'flow': {'kind': 'return', 'values': ['closure_1_1'], 'statements': []}}]}]}
        with self.assertRaises(unsupported):
            emit(cfg)
if __name__ == '__main__':
    unittest.main()
