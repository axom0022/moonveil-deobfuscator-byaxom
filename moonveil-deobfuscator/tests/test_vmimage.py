import copy
import unittest
from moonveil.vmimage import norm, decode_proto, imageerror, capture_pass, xor_decrypt


class image_tests(unittest.TestCase):
    fields = {name: name for name in ('op', 'A', 'B', 'C', 'D', 'sD', 'k1', 'k2', 'k3', 'kind', 'aux', 'f1')}
    keys = {name: name for name in ('code', 'children', 'name', 'nparams', 'nslots', 'nups')}

    def proto(self, code, **values):
        result = dict(code={str(index): row for index, row in enumerate(code, 1)}, children={}, name='', nparams=0, nslots=4, nups=0)
        result.update(values)
        return result

    def test_no_profile_means_no_hardcoded_opcodes(self):
        self.assertEqual(norm({'pc': 1, 'op': 48}, {}, self.fields, self.keys), {'pc': 1, 'op': 'UNKNOWN', 'raw': 48})
        with self.assertRaisesRegex(imageerror, 'profile'):
            decode_proto(self.proto([]), self.fields, self.keys)

    def test_role_mapping_is_explicit(self):
        profile = {'op_map': {9: ('MOVE', 'C', 'B')}}
        self.assertEqual(norm({'pc': 1, 'op': 9, 'C': 3, 'B': 2}, {}, self.fields, self.keys, profile), {'pc': 1, 'op': 'MOVE', 'a': 3, 'b': 2})

    def test_signed_integer_and_boolean_offsets(self):
        profile = {'op_map': {1: ('LOADN',), 2: ('LOADB', 'A', 'B', 'C')}, 'loadn_rules': {1: (10, 3)}}
        result = norm({'pc': 1, 'op': 1, 'A': 2, 'D': 65535 ^ 10}, {}, self.fields, self.keys, profile)
        self.assertEqual((result['a'], result['value']), (1, -1))
        result = norm({'pc': 5, 'op': 2, 'A': 0, 'B': 1, 'C': 65535}, {}, self.fields, self.keys, profile)
        self.assertEqual((result['value'], result['target']), (True, 5))

    def test_constant_operand_and_arithmetic(self):
        profile = {'op_map': {1: ('SUBRK', 'B', 'A')}}
        result = norm({'pc': 1, 'op': 1, 'A': 2, 'B': 0, 'k1': 17}, {}, self.fields, self.keys, profile)
        self.assertEqual((result['a'], result['b'], result['k']), (0, 2, 17))

    def test_call_masks_and_multireturn_counts(self):
        profile = {'op_map': {1: ('CALL',)}, 'call_rules': {1: [('C', 7), ('A', 8), ('B', 9)]}}
        result = norm({'pc': 1, 'op': 1, 'C': 2 ^ 7, 'A': 0 ^ 8, 'B': 3 ^ 9}, {}, self.fields, self.keys, profile)
        self.assertEqual((result['a'], result['nargs'], result['nres']), (2, -1, 2))

    def test_removed_pseudo_and_input_not_mutated(self):
        proto = self.proto([{'op': 1, 'sD': 0}, {}, {'op': 2, 'A': 0, 'B': 1}])
        original = copy.deepcopy(proto)
        profile = {'op_map': {1: ('JUMP',), 2: ('RETURN', 'A', 'B')}}
        result = decode_proto(proto, self.fields, self.keys, profile)
        self.assertEqual(result['code'][0]['target'], 3)
        self.assertEqual(proto, original)

    def test_encrypted_constant_skips_empty_serialized_row(self):
        encrypted = xor_decrypt(b'hello', b'key', b'prefix')
        proto = self.proto([{'op': 1, 'k1': b'key'.hex()}, {}, {'op': 2, 'A': 0, 'k1': encrypted.hex()}])
        profile = {'op_map': {2: ('LOADK', 'A')}, 'pre_decrypt_single': {1}, 'prefix': b'prefix', 'prefix_inferred': True}
        result = decode_proto(proto, self.fields, self.keys, profile)
        self.assertEqual(result['code'], [{'pc': 3, 'op': 'LOADK', 'a': 0, 'k': 'hello'}])

    def test_decryption_without_prefix_evidence_refused(self):
        proto = self.proto([{'op': 1, 'k1': '00'}, {'op': 2, 'k1': '01'}])
        with self.assertRaisesRegex(imageerror, 'prefix'):
            decode_proto(proto, self.fields, self.keys, {'pre_decrypt_single': {1}})

    def test_closure_capture_span_and_child(self):
        proto = self.proto([], children={'1': self.proto([], nups=1)})
        raw = [{'pc': 1, 'op': 1, 'k1': 0}, {'pc': 2, 'op': 9, 'A': 0, 'B': 2}]
        removed = capture_pass(raw, proto, self.fields, self.keys, {'closure_rules': {1: {'type': 'K'}}})
        self.assertEqual(removed, {1})
        self.assertEqual((raw[0]['child_key'], raw[0]['caps']), ('1', [(0, 2)]))

    def test_missing_child_and_short_capture_refused(self):
        profile = {'closure_rules': {1: {'type': 'K'}}}
        with self.assertRaisesRegex(imageerror, 'missing child'):
            capture_pass([{'pc': 1, 'op': 1, 'k1': 0}], self.proto([]), self.fields, self.keys, profile)
        proto = self.proto([], children={'1': self.proto([], nups=1)})
        with self.assertRaisesRegex(imageerror, 'span'):
            capture_pass([{'pc': 1, 'op': 1, 'k1': 0}], proto, self.fields, self.keys, profile)

    def test_image_budget_and_cycle(self):
        with self.assertRaisesRegex(imageerror, 'budget'):
            decode_proto(self.proto([{'op': 9}]), self.fields, self.keys, {}, max_nodes=1)
        proto = self.proto([])
        proto['children']['1'] = proto
        with self.assertRaisesRegex(imageerror, 'cycle'):
            decode_proto(proto, self.fields, self.keys, {})


if __name__ == '__main__':
    unittest.main()
