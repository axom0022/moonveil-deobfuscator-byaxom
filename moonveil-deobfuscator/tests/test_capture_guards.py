import copy, unittest
from unittest.mock import patch
from moonveil.closurecfg import vector, frames_equal, argument_type, signature, recover
from moonveil.luaruntime import luatable, luafunction, scope_type
from moonveil.v2cfg import registers_type, snapshot, unsupported
import test_lexical_callbacks as fixtures

class captureguardtests(unittest.TestCase):

    def function(self, count=1):
        sc = scope_type()
        vector = luatable()
        for i in range(1, count + 1):
            cell = luatable()
            cell.set(2, 1)
            cell.set(3, cell)
            vector.set(i, cell)
        sc.v['captures'] = vector
        return luafunction([], False, [], sc, None)

    def test_nil_closed_cell_layout_is_supported(self):
        fn = self.function()
        result = vector(fn)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0][2:], (2, 3))

    def test_ambiguous_capture_vectors_refused(self):
        fn = self.function()
        fn.sc.v['other'] = self.function(2).sc.v['captures']
        with self.assertRaisesRegex(unsupported, 'ambiguous'):
            vector(fn)

    def test_behavioral_cells_not_accepted(self):
        fn = self.function()
        fn.sc.v['captures'].get(1).mt = luatable()
        self.assertEqual(vector(fn), [])

    def test_register_bank_capture_layout(self):
        fn = self.function()
        cell = fn.sc.v['captures'].get(1)
        cell.set(2, 0)
        cell.set(3, registers_type('R'))
        self.assertEqual(vector(fn)[0][2:], (2, 3))

    def test_frame_roles_are_not_interchangeable(self):
        a = luatable()
        b = luatable()
        self.assertFalse(frames_equal(a, b, {id(a): 'registers'}, {id(b): 'varargs'}))

    def test_dispatcher_argument_aliases_are_compared_recursively(self):
        a, b = luatable(), luatable()
        self.assertTrue(frames_equal([a, 1], [b, 1], {id(a): 'registers'}, {id(b): 'registers'}))
        self.assertFalse(frames_equal([a, 1], [b, 2], {id(a): 'registers'}, {id(b): 'registers'}))

    def test_frame_aliasing_changes_are_refused(self):
        a, b, c = luatable(), luatable(), luatable()
        self.assertFalse(frames_equal([a, a], [b, c], {}, {}))
        self.assertFalse(frames_equal([b, c], [a, a], {}, {}))

    def test_recreated_closure_requires_identical_body_and_capture(self):
        a, b = scope_type(), scope_type()
        a.v['x'], b.v['x'] = 1, 1
        body = [('return', [('name', 'x')])]
        fa = luafunction([], False, body, a, None)
        fb = luafunction([], False, body, b, None)
        self.assertTrue(frames_equal(fa, fb, {}, {}))
        b.v['x'] = 2
        self.assertFalse(frames_equal(fa, fb, {}, {}))
        b.v['x'] = 1
        fb.body = list(body)
        self.assertFalse(frames_equal(fa, fb, {}, {}))

    def test_zero_nonzero_argument_state_mismatch_refused(self):
        it, entry, tables = fixtures.framesignaturetests().model()
        baseline = snapshot(it, entry, tables)
        a = snapshot(it, entry, tables, arguments=[argument_type(i) for i in range(1, 66)])
        b = snapshot(it, entry, tables, arguments=[argument_type(i) for i in range(1, 67)])
        baseline['scope'].v['mode'] = 0
        a['scope'].v['mode'] = 1
        b['scope'].v['mode'] = 1
        with patch('moonveil.closurecfg.snapshot', side_effect=[a, b]), self.assertRaisesRegex(unsupported, 'zero/nonzero'):
            signature(it, entry, tables, baseline)
class normalizationcapturetests(unittest.TestCase):

    def run_model(self, records):
        calls = [0]
        def factory(*args, context, **kwargs):
            context['layouts'].add((2, 3))
            context['capture_counts'][1] = 0
            context['snapshots'][1] = {'entry_function': None}
        def cfg(*args, stepper_factory):
            stepper_factory()
            record = records[min(calls[0], len(records) - 1)]
            calls[0] += 1
            return {'discovery_errors': [], 'prototypes': [{'_code_identity': 1, 'normalization': copy.deepcopy(record), 'instructions': []}]}
        with patch('moonveil.v2cfg.recover_cfg', side_effect=cfg), patch('moonveil.closurecfg.closurestepper', side_effect=factory), patch('moonveil.closurecfg.signature', return_value={}):
            return recover(None, None, [])

    def test_matching_verified_patches_survive_two_passes(self):
        records = [{'pc': 1, 'targets': [1, 2], 'patch_sha256': 'a', 'dominance_verified': True}]
        result = self.run_model([records])
        self.assertEqual(result['prototypes'][0]['normalization'], records)
        self.assertEqual(result['lexical_capture_lifting']['passes'], 2)

    def test_unverified_patches_refused(self):
        with self.assertRaisesRegex(unsupported, 'verified normalization dominance'):
            self.run_model([[{'pc': 1, 'dominance_verified': False}]])

    def test_changed_capture_aware_patch_refused(self):
        first = [{'pc': 1, 'patch_sha256': 'a', 'dominance_verified': True}]
        second = [{'pc': 1, 'patch_sha256': 'b', 'dominance_verified': True}]
        with self.assertRaisesRegex(unsupported, 'not reproducible'):
            self.run_model([first, second])

    def test_second_pass_unverified_patch_refused(self):
        first = [{'pc': 1, 'dominance_verified': True}]
        second = [{'pc': 1, 'dominance_verified': False}]
        with self.assertRaisesRegex(unsupported, 'not reproducible'):
            self.run_model([first, second])

if __name__ == '__main__':
    unittest.main()
