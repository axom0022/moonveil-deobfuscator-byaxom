from builtins import ValueError as valueerror
import unittest
from moonveil.luair import parse
from moonveil import vmrecognize as recognize
from moonveil.luaopt import walk, fold, tonum


class recognition_tests(unittest.TestCase):
    def test_decoded_xor_field_and_parentheses(self):
        tree = parse('local x = (bit32["\\098xor"])')
        self.assertEqual(recognize.xor_aliases(tree), {'x'})

    def test_non_bit_library_is_not_recognized(self):
        self.assertEqual(recognize.xor_aliases(parse('local x = user.bxor')), set())

    def test_decoder_allows_double_quoted_empty_accumulator(self):
        tree = parse('local f=function(a,b) local s="" for i=1,#a do s=xor(a,b) end return s end')
        self.assertEqual(recognize.find_strdec(tree, {'xor'}), 'f')

    def test_ambiguous_decoder_is_refused(self):
        body = 'function(a,b) local s="" while a do s=xor(a,b) end return s end'
        tree = parse('local f,g=' + body + ',' + body)
        self.assertIsNone(recognize.find_strdec(tree, {'xor'}))

    def test_arbitrary_returning_function_is_not_decoder(self):
        self.assertIsNone(recognize.find_strdec(parse('local f=function(a,b) return xor(a,b) end'), {'xor'}))

    def test_base64_literal_is_decoded(self):
        alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
        tree = parse('local f=function() return "' + alphabet + '" end')
        self.assertEqual(recognize.find_b64(tree), 'f')

    def test_base64_in_comment_is_not_a_match(self):
        tree = parse('local f=1 -- ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/')
        self.assertIsNone(recognize.find_b64(tree))

    def test_ambiguous_base64_binding_is_refused(self):
        alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
        self.assertIsNone(recognize.find_b64(parse('local a,b="' + alphabet + '","' + alphabet + '"')))

    def test_deserializer_requires_parameter_key(self):
        self.assertEqual(recognize.find_deserializer(parse('local f=function(a) local data=bank[15][a] return data end')), 'f')
        self.assertIsNone(recognize.find_deserializer(parse('local f=function(a) local data=bank[15][other] return data end')))

    def test_deserializer_accepts_parenthesized_lookup(self):
        tree = parse('local f=function(a) local data=((bank[(15)]))[(a)] return data end')
        self.assertEqual(recognize.find_deserializer(tree), 'f')

    def test_ambiguous_deserializer_is_refused(self):
        body = 'function(a) local data=bank[15][a] return data end'
        self.assertIsNone(recognize.find_deserializer(parse('local f,g=' + body + ',' + body)))

    def test_final_alias_skips_unrelated_assignments(self):
        tree = parse('a=b; object.x=y; c=d; e=1')
        self.assertEqual(recognize.find_interpreter_alias(tree), 'c')

    def test_iterative_node_walk(self):
        tree = ('name', 'x')
        for _ in range(3000):
            tree = ('paren', tree)
        self.assertEqual(sum(1 for _ in recognize.nodes(tree)), 3001)


class optimization_tests(unittest.TestCase):
    def test_postorder_preserves_untagged_tuple_shapes(self):
        seen = []
        value = [(('name', 'x'), [('num', 2)])]
        result = walk(value, lambda node: seen.append(node[0]) or node)
        self.assertEqual(result, value)
        self.assertEqual(seen, ['name', 'num'])

    def test_deep_iterative_transformation(self):
        value = ('num', 1)
        for _ in range(3000):
            value = ('paren', value)
        self.assertEqual(walk(value, fold), ('num', 1))

    def test_transform_budget(self):
        with self.assertRaisesRegex(valueerror, 'budget'):
            walk([1, 2, 3], lambda node: node, max_nodes=2)

    def test_numeric_operations(self):
        cases = {'+': 5, '-': -1, '*': 6, '/': 2 / 3, '%': 2, '^': 8}
        for operation, expected in cases.items():
            self.assertEqual(fold(('bin', operation, ('num', 2), ('num', 3))), ('num', expected))
        self.assertEqual(fold(('bin', '%', ('num', -5), ('num', 3))), ('num', 1))

    def test_no_arbitrary_execution_or_bad_number_replacement(self):
        for node in [('bin', '/', ('num', 1), ('num', 0)), ('bin', '^', ('num', -1), ('num', 0.5)), ('bin', '^', ('num', 2), ('num', 1000000)), ('bin', '+', ('name', 'x'), ('num', 1))]:
            self.assertIs(fold(node), node)
        self.assertIsNone(tonum(('num', 'not a number')))
        self.assertIsNone(tonum(('num', float('inf'))))


class payload_tests(unittest.TestCase):
    def test_payload_is_ast_based_not_emitted_text(self):
        from moonveil.vmfront import payload_of
        self.assertEqual(payload_of(parse('return (decode)("aGVsbG8")'), 'decode'), b'hello')
        self.assertEqual(payload_of(parse('return decode([=[aGVsbG8=]=])'), 'decode'), b'hello')

    def test_no_dynamic_payload_evaluation(self):
        from moonveil.vmfront import payload_of
        with self.assertRaises(valueerror):
            payload_of(parse('return decode(external())'), 'decode')

    def test_ambiguous_payloads_refused(self):
        from moonveil.vmfront import payload_of
        with self.assertRaisesRegex(valueerror, 'ambiguous'):
            payload_of(parse('return decode("YQ=="),decode("Yg==")'), 'decode')

    def test_payload_limits_and_alphabet(self):
        from moonveil.vmfront import payload_of
        with self.assertRaisesRegex(valueerror, 'limit'):
            payload_of(parse('return decode("aGVsbG8=")'), 'decode', max_bytes=2)
        with self.assertRaisesRegex(valueerror, 'base64'):
            payload_of(parse('return decode("$$$$")'), 'decode')


if __name__ == '__main__':
    unittest.main()
