from builtins import AssertionError as assertionerror
import copy, json, unittest
from moonveil.closurecfg import emit, signature, vector, registry, cell_type, closurestepper
from moonveil.v2cfg import snapshot, stepper_type, expr_type, registers_type, unsupported
from moonveil.vendor.moonveil_vm.luai import scope_type, luatable, returnex
from moonveil.vendor.moonveil_vm.lparse import parse
from moonveil.exportsource import check_source
from moonveil.vm import bounded_interpreter
from test_staged_replay import setup
from test_exportsource import evaluate

def node(statements=(), target=2, captures=None, closed=()):
    return {'kind': 'next', 'target': target, 'statements': list(statements), 'captures': captures or {}, 'closed_registers': list(closed)}

def terminal(values=()):
    return {'kind': 'return', 'values': list(values), 'statements': [], 'captures': {}, 'closed_registers': []}

def prototype(ident, rows, slots=(), count=0, params=None):
    return {'id': ident, 'instructions': [{'pc': i + 1, 'flow': f} for i, f in enumerate(rows)], 'capture_registers': list(slots), 'capture_count': count, 'parameter_registers': params or {}, 'normalization': []}

def program(root, child, extra=()):
    return {'lexical_capture_lifting': {'passes': 2}, 'prototypes': [root, child] + list(extra), 'closure_bindings': [{'name': 'root', 'prototype': 0}, {'name': '0.closure_2_1', 'prototype': 1}], 'discovery_errors': []}

def increment_child():
    return prototype(1, [node(['U[1] = U[1] + R[0]']), terminal(['U[1]'])], count=1, params={'0': 1})

class lexicalemissiontests(unittest.TestCase):

    def test_shared_capture_updates_and_close_detaches(self):
        root = prototype(0, [node(['R[0] = 0']), node(['-- closure_2_1 requires child prototype and capture lifting', 'R[1] = closure_2_1'], 3, {'closure_2_1': [{'kind': 'register', 'index': 0}]}), node(['R[0] = 4']), node(['R[2] = R[1](1)', '__close(0)'], 5, closed=[0]), node(['R[0] = 9']), node(['R[3] = R[1](1)']), terminal(['R[2]', 'R[3]', 'R[0]'])], slots=[0])
        for i, row in enumerate(root['instructions'][:-1], 2):
            row['flow']['target'] = i
        text = emit(program(root, increment_child()))['source']
        self.assertEqual(evaluate(text)[0], [5, 6, 9])
        check_source(text)
        self.assertNotIn('R[', text)
        self.assertNotIn('U[', text)
        self.assertNotIn('__close', text)

    def test_closed_capture_takes_value_not_later_register(self):
        root = prototype(0, [node(['R[0] = 4']), node(['-- closure_2_1 requires child prototype and capture lifting', 'R[1] = closure_2_1'], 3, {'closure_2_1': [{'kind': 'value', 'expression': 'R[0]'}]}), node(['R[0] = 9'], 4), terminal(['R[1](1)', 'R[0]'])])
        self.assertEqual(evaluate(emit(program(root, increment_child()))['source'])[0], [5, 9])

    def test_parameters_initialized_before_first_semantic_local_read(self):
        root = prototype(0, [node([], 2), node(['-- closure_2_1 requires child prototype and capture lifting', 'R[1] = closure_2_1'], 3, {'closure_2_1': []}), terminal(['R[1](11,22)'])])
        child = prototype(1, [node(['local _t1 = R[1]', 'R[2] = _t1']), terminal(['R[0]', 'R[2]'])], params={'0': 1, '1': 2})
        self.assertEqual(evaluate(emit(program(root, child))['source'])[0], [11, 22])

    def test_unused_parameter_never_becomes_global_assignment(self):
        root = prototype(0, [node([], 2), node(['-- closure_2_1 requires child prototype and capture lifting', 'R[1] = closure_2_1'], 3, {'closure_2_1': []}), terminal(['R[1](11,22)'])])
        child = prototype(1, [terminal(['3'])], params={'0': 1, '1': 2})
        text = emit(program(root, child))['source']
        self.assertNotIn('r0 =', text)
        self.assertNotIn('r1 =', text)
        self.assertEqual(evaluate(text)[0], [3])

    def test_forwarded_upvalue_cell_remains_shared(self):
        root = prototype(0, [node(['R[0] = 4']), node(['-- closure_2_1 requires child prototype and capture lifting', 'R[1] = closure_2_1'], 3, {'closure_2_1': [{'kind': 'register', 'index': 0}]}), node(['R[2] = R[1]()'], 4), node(['R[0] = 20'], 5), terminal(['R[2](2)', 'R[0]'])], slots=[0])
        child = prototype(1, [node([], 2), node(['-- closure_2_1 requires child prototype and capture lifting', 'R[1] = closure_2_1'], 3, {'closure_2_1': [{'kind': 'capture', 'index': 1}]}), terminal(['R[1]'])], count=1)
        grandchild = increment_child()
        grandchild['id'] = 2
        cfg = program(root, child, [grandchild])
        cfg['closure_bindings'].append({'name': '1.closure_2_1', 'prototype': 2})
        self.assertEqual(evaluate(emit(cfg)['source'])[0], [22, 22])

    def sample(self):
        root = prototype(0, [node(['R[0] = 4']), node(['-- closure_2_1 requires child prototype and capture lifting', 'R[1] = closure_2_1'], 3, {'closure_2_1': [{'kind': 'value', 'expression': 'R[0]'}]}), terminal(['R[1](1)'])])
        return program(root, increment_child())

    def test_capture_count_mismatch_refused(self):
        cfg = self.sample()
        cfg['prototypes'][1]['capture_count'] = 2
        with self.assertRaisesRegex(unsupported, 'incomplete lexical'):
            emit(cfg)

    def test_changed_source_between_factory_and_capture_refused(self):
        cfg = self.sample()
        cfg['prototypes'][0]['instructions'][1]['flow']['statements'].append('R[0] = 99')
        with self.assertRaisesRegex(unsupported, 'changes between'):
            emit(cfg)

    def test_effect_before_capture_snapshot_refused(self):
        cfg = self.sample()
        cfg['prototypes'][0]['instructions'][1]['flow']['statements'].append('print("side effect")')
        with self.assertRaisesRegex(unsupported, 'effect before'):
            emit(cfg)

    def test_unproven_close_marker_refused(self):
        cfg = self.sample()
        f = cfg['prototypes'][0]['instructions'][0]['flow']
        f['statements'].append('__close(0)')
        cfg['prototypes'][0]['capture_registers'] = [0]
        with self.assertRaisesRegex(unsupported, 'provenance'):
            emit(cfg)

    def test_missing_close_marker_refused(self):
        cfg = self.sample()
        cfg['prototypes'][0]['instructions'][0]['flow']['closed_registers'] = [0]
        with self.assertRaisesRegex(unsupported, 'provenance'):
            emit(cfg)

    def test_unbound_capture_index_refused(self):
        cfg = self.sample()
        cfg['prototypes'][1]['instructions'][0]['flow']['statements'] = ['R[0] = U[2]']
        with self.assertRaisesRegex(unsupported, 'unbound capture'):
            emit(cfg)

    def test_unknown_dynamic_register_frame_refused(self):
        cfg = self.sample()
        cfg['prototypes'][1]['instructions'][0]['flow']['statements'] = ['R[0] = R[R[1]]']
        with self.assertRaisesRegex(unsupported, 'dynamic frame'):
            emit(cfg)

    def test_reachable_hole_refused(self):
        cfg = self.sample()
        cfg['prototypes'][1]['instructions'][0] = {'pc': 1, 'blocked_by': 'missing instruction'}
        with self.assertRaisesRegex(unsupported, 'reachable blocked'):
            emit(cfg)

    def test_discovery_errors_refused(self):
        cfg = self.sample()
        cfg['discovery_errors'] = [{'blocked_by': 'missing callback'}]
        with self.assertRaisesRegex(unsupported, 'unverified lexical'):
            emit(cfg)

    def test_mutating_environment_refused(self):
        cfg = self.sample()
        cfg['prototypes'][1]['instructions'][0]['flow']['statements'] = ['R[0] = _ENV["setfenv"]']
        with self.assertRaisesRegex(unsupported, 'global projection'):
            emit(cfg)

    def test_environment_escape_refused(self):
        cfg = self.sample()
        cfg['prototypes'][1]['instructions'][0]['flow']['statements'] = ['R[0] = _ENV']
        with self.assertRaisesRegex(unsupported, 'environment table escapes'):
            emit(cfg)

    def test_global_projection_cannot_shadow_factory(self):
        cfg = self.sample()
        cfg['prototypes'][1]['instructions'][0]['flow']['statements'] = ['R[0] = _ENV["maker1"]']
        with self.assertRaisesRegex(unsupported, 'global projection'):
            emit(cfg)

class framesignaturetests(unittest.TestCase):

    def model(self):
        it, _ = bounded_interpreter(steps=1000000)
        sc = scope_type()
        code = luatable()
        for k in (1, 2):
            row = luatable()
            row.set(b'op', k)
            code.set(k, row)
        sc.v['code'] = code
        source = 'local function dispatch(regs,tail)\nlocal pc=1\nwhile true do local ins=code[pc];regs[2]=regs[0];regs[3]=regs[1];pc=2 end\nend\nreturn function(...)\nlocal args=table.pack(...);local regs={};regs[0]=args[1];regs[1]=args[2]\nlocal values={};for i=3,args.n do values[i-2]=args[i] end\nlocal n=args.n-2;if n<0 then n=0 end\nlocal tail={n=n,values=values}\nreturn dispatch(regs,tail)\nend'
        try:
            it.block(parse(source), sc)
        except returnex as ex:
            entry = ex.v[0]
        return (it, entry, [code])

    def test_two_fixed_parameters_are_structurally_inferred(self):
        it, entry, tables = self.model()
        snap = snapshot(it, entry, tables)
        self.assertEqual(signature(it, entry, tables, snap), {'0': 1, '1': 2})

    def test_probe_does_not_execute_application(self):
        it, entry, tables = self.model()
        it.g_value.set(b'print', lambda *a: (_ for _ in ()).throw(assertionerror('host operation')))
        self.assertEqual(signature(it, entry, tables, snapshot(it, entry, tables)), {'0': 1, '1': 2})

class globalfallbacktests(unittest.TestCase):

    def step(self, expression):
        it, sc, code, fn = setup('function()local regs={};local pc=1;while true do local ins=code[pc];local fallback={};regs[0]=' + expression + ';pc=2 end end')
        st = stepper_type(it, snapshot(it, fn, [code]), [code])
        st.entry_body = fn.body
        return st

    def test_direct_global_fallback_stays_lazy_expression(self):
        flow = self.step('(workspace or nil).CurrentCamera').tree(1)
        self.assertEqual(flow['kind'], 'next')
        self.assertIn('CurrentCamera', str(flow))

    def test_plain_table_nil_fallback_is_safe(self):
        flow = self.step('(workspace or fallback[1]).CurrentCamera').tree(1)
        self.assertEqual(flow['kind'], 'next')

    def test_effectful_fallback_is_not_eagerly_evaluated(self):
        flow = self.step('workspace or game:GetService("Players")').tree(1)
        self.assertEqual(flow['kind'], 'branch')
        self.assertNotIn('GetService', str(flow['yes']))
        self.assertIn('GetService', str(flow['no']))

    def test_internal_boolean_dispatch_still_forks(self):
        st = self.step('(regs[1] == nil) or nil')
        flow = st.tree(1)
        self.assertEqual(flow['kind'], 'branch')

    def test_static_fallback_cannot_hide_instruction_image_read(self):
        st = self.step('workspace or nil')
        sc = scope_type()
        sc.v['image'] = st.snap['code']
        self.assertEqual(st.static_operand(('index', ('name', 'image'), ('num', '1')), sc), (False, None))

    def test_static_fallback_cannot_read_materialized_application_table(self):
        st = self.step('workspace or nil')
        sc = scope_type()
        obj = luatable()
        obj.set(1, 3)
        sc.v['object'] = obj
        st.materialized[id(obj)] = expr_type('application')
        self.assertEqual(st.static_operand(('index', ('name', 'object'), ('num', '1')), sc), (False, None))

class standardfallbackcleanuptests(unittest.TestCase):

    def test_standard_function_fallback_leaves_no_redundant_alias(self):
        from moonveil.sourcecleanup import cleanup
        from moonveil.exportsource import render
        source = 'local _ENV=getfenv and getfenv()or _ENV;local alias=(_ENV.print or nil);alias("x")'
        cleaned, stats = cleanup(source, standard_globals=True)
        text, _ = render(cleaned)
        self.assertNotIn('local ', text)
        self.assertNotIn('or nil', text)
        self.assertEqual(evaluate(text)[1], [(b'x',)])

    def test_nonstandard_environment_does_not_get_function_assumptions(self):
        from moonveil.sourcecleanup import cleanup
        source = 'local _ENV=getfenv and getfenv()or _ENV;local alias=(_ENV.print or nil);alias("x")'
        cleaned, stats = cleanup(source, standard_globals=False)
        self.assertIn('or nil', cleaned)
        self.assertFalse(stats.get('standard_environment_specialized', False))
if __name__ == '__main__':
    unittest.main()
