import unittest
from unittest.mock import patch
from moonveil.closurecfg import vector, frames_equal, argument_type, signature
from moonveil.vendor.moonveil_vm.luai import luatable, luafunction, scope_type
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
if __name__ == '__main__':
    unittest.main()
