import copy
import tempfile
import unittest
from pathlib import Path as path_value
from moonveil.operands import infer, field_aliases
from moonveil.operand_profile import refine
from moonveil.ircheck import validate
from moonveil.staged import environment_key
from moonveil.vm import bounded_interpreter
from moonveil.vendor.moonveil_vm.vmdecode import remap_targets, validate as jumps
from moonveil.packing import pack, unpack
from moonveil.pure import unsupported
namecall = 'flag = false\npc = pc + 1\ndst,src,key = ins[31],ins[99],ins[100]\nobject = regs[src]\nregs[dst + 1] = object\nregs[dst] = object[key]\npc = pc + 1\nnext\n'
concat_value = 'first,last = ins[21],ins[22]\nacc = regs[first]\nstep,counter,limit = 1,first + 1,last\niterator = counter\nacc = acc .. regs[iterator]\ncounter = counter + step\niterator = counter\nregs[ins[23]] = acc\nnext\n'
bool_value = 'flag = false\npc = pc + 1\nregs[ins[24]] = ins[25] == 1\npc = pc + ins[26]\nnext\n'
get_value = 'flag = false\npc = pc + 1\ncell = captures[ins[3] + 1]\nregs[ins[4]] = cell[2][cell[3]]\nnext\n'
set_value = get_value.replace('regs[ins[4]] = cell[2][cell[3]]', 'cell[2][cell[3]] = regs[ins[4]]')

class roletests(unittest.TestCase):

    def test_namecall_roles(self):
        self.assertEqual(infer(namecall, 'NAMECALL'), ('NAMECALL', '31', '99'))

    def test_concat_roles(self):
        self.assertEqual(infer(concat_value, 'CONCAT'), ('CONCAT', '23', '21', '22'))

    def test_permuted_parallel_loop(self):
        self.assertEqual(infer(concat_value.replace('step,counter,limit = 1,first + 1,last', 'limit,step,counter = last,1,first + 1'), 'CONCAT'), ('CONCAT', '23', '21', '22'))

    def test_boolean_roles(self):
        self.assertEqual(infer(bool_value, 'LOADB'), ('LOADB', '24', '25', '26'))

    def test_upvalue_direction_ignores_initial_equal_sign(self):
        self.assertEqual(infer(get_value, 'GETUPVAL'), ('GETUPVAL', '4', '3'))
        self.assertEqual(infer(set_value, 'GETUPVAL'), ('SETUPVAL', '4', '3'))

    def test_rename_invariant(self):
        s = namecall.replace('dst', 'different').replace('src', 'other').replace('regs', 'memory').replace('ins', 'instruction').replace('object', 'receiver')
        self.assertEqual(infer(s, 'NAMECALL'), ('NAMECALL', '31', '99'))

    def test_mismatch_register_file_refused(self):
        self.assertIsNone(infer(namecall.replace('regs[dst]', 'different[dst]'), 'NAMECALL'))

    def test_ambiguous_alias_refused(self):
        self.assertIsNone(infer(namecall + 'dst = ins[76]\n', 'NAMECALL'))

    def test_incomplete_concat_refused(self):
        self.assertIsNone(infer(concat_value.replace('acc = acc .. regs[iterator]', 'acc = strange()'), 'CONCAT'))

    def test_refine_unknown_boolean(self):
        p = {'op_map': {7: ('UNKNOWN',)}}
        refine(p, '=== opcodes 7\n' + bool_value)
        self.assertEqual(p['op_map'][7], ('LOADB', '24', '25', '26'))

class boundstests(unittest.TestCase):

    def proto(self, code):
        return {'nslots': 3, 'nparams': 0, 'nups': 0, 'children': {}, 'code': code}

    def test_bad_register(self):
        self.assertTrue(validate(self.proto([{'pc': 1, 'op': 'MOVE', 'a': 99, 'b': 0}])))

    def test_bad_self_slot(self):
        self.assertTrue(validate(self.proto([{'pc': 1, 'op': 'NAMECALL', 'a': 2, 'o': 0}])))

    def test_reversed_concat(self):
        self.assertTrue(validate(self.proto([{'pc': 1, 'op': 'CONCAT', 'a': 0, 'first': 2, 'last': 1}])))

    def test_return_no_values_can_ignore_register(self):
        self.assertFalse(validate(self.proto([{'pc': 1, 'op': 'RETURN', 'a': 3, 'n': 0}])))

    def test_missing_child(self):
        self.assertTrue(validate(self.proto([{'pc': 1, 'op': 'CLOSURE', 'a': 0, 'child': '9'}])))

    def test_bad_jump_not_silently_clamped(self):
        code = [{'pc': 1, 'op': 'JUMP', 'target': 999}]
        remap_targets(code, raw_end=3)
        self.assertEqual(code[0]['target'], 999)
        self.assertTrue(jumps(self.proto(code))[0])

    def test_jump_to_removed_pseudo_maps_forward(self):
        code = [{'pc': 1, 'op': 'JUMP', 'target': 2}, {'pc': 3, 'op': 'RETURN', 'a': 0, 'n': 0}]
        remap_targets(code, raw_end=4)
        self.assertEqual(code[0]['target'], 3)
        self.assertFalse(jumps(self.proto(code))[0])

    def test_empty_proto_jump_validation(self):
        self.assertEqual(jumps(self.proto([])), ([], []))

class packtests(unittest.TestCase):

    def test_crypto_block_roundtrip(self):
        values = list(range(16))
        b = pack(b'<' + b'I4' * 16, *values)
        self.assertEqual(len(b), 64)
        self.assertEqual(unpack(b'<' + b'I4' * 16, b), values + [65])

    def test_mixed_roundtrip(self):
        b = pack(b'>i2I4c4z', -200, 123, b'xy', b'end')
        self.assertEqual(unpack(b'>i2I4c4z', b), [-200, 123, b'xy\x00\x00', b'end', len(b) + 1])

    def test_large_allocation_refused(self):
        with self.assertRaises(unsupported):
            pack(b'c999999999', b'')

    def test_overflow_refused(self):
        with self.assertRaises(unsupported):
            pack(b'I1', 256)

    def test_bool_not_integer(self):
        with self.assertRaises(unsupported):
            pack(b'I4', True)

    def test_vm_pack_unpack(self):
        it, _ = bounded_interpreter()
        s = it.g_value.get(b'string')
        b = it.call(s.get(b'pack'), [b'<I4I4', 12, 21])[0]
        self.assertEqual(it.call(s.get(b'unpack'), [b'<I4I4', b]), [12, 21, 9])

class keyprefixtests(unittest.TestCase):

    def key_proto(self):
        code = [{'op': 'LOADK', 'a': 0, 'k': 'seed'}, {'op': 'GETIMPORT', 'a': 1, 'path': ['game']}, {'op': 'GETIMPORT', 'a': 2, 'path': ['Enum']}, {'op': 'GETIMPORT', 'a': 3, 'path': ['debug']}, {'op': 'MOVE', 'a': 4, 'b': 0}, {'op': 'LOADK', 'a': 5, 'k': 'game-missing'}, {'op': 'CONCAT', 'a': 0, 'first': 4, 'last': 5}, {'op': 'MOVE', 'a': 4, 'b': 0}, {'op': 'LOADK', 'a': 5, 'k': 'enum-missing'}, {'op': 'CONCAT', 'a': 0, 'first': 4, 'last': 5}, {'op': 'GETFIELD', 'a': 6, 't': 3, 'k': 'traceback'}, {'op': 'RETURN', 'a': 0, 'n': 1}]
        for i, c in enumerate(code):
            c['pc'] = i + 1
        return {'nparams': 0, 'nups': 0, 'code': code}

    def test_constant_prefix_only(self):
        self.assertEqual(environment_key(self.key_proto()), b'seedgame-missingenum-missing')

    def test_does_not_execute_calls(self):
        p = self.key_proto()
        p['code'].insert(5, {'pc': 999, 'op': 'CALL', 'a': 0, 'nargs': 0, 'nres': 1})
        self.assertIsNone(environment_key(p))

    def test_unexpected_global_refused(self):
        p = self.key_proto()
        p['code'][1]['path'] = ['os']
        self.assertIsNone(environment_key(p))

    def test_not_a_key_function_refused(self):
        p = self.key_proto()
        p['nups'] = 2
        self.assertIsNone(environment_key(p))
if __name__ == '__main__':
    unittest.main()
