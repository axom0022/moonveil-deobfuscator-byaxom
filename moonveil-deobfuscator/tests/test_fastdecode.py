import base64
import unittest
from moonveil import syntax as ast
from moonveil.fastdecode import bits_value, byte_value, gsub
from moonveil.pure import evaluator, env_type, closure_type

class fastdecodetests(unittest.TestCase):

    def closure(self, source):
        ev = evaluator()
        env = env_type(ev.root)
        env.data['char'] = ev.root.get('string')['char']
        return closure_type(ast.parse('return ' + source).body.body[0].values[0], env)

    def test_all_byte_values(self):
        for raw in (b'', b'a', b'ab', b'abc', bytes(range(256))):
            encoded = base64.b64encode(raw)
            bitstream, count = gsub(b'.', self.closure(bits_value), encoded, 10000)
            result, _ = gsub(b'%d%d%d?%d?%d?%d?%d?%d?', self.closure(byte_value), bitstream, 10000)
            self.assertEqual(result, raw)

    def test_renamed_locals(self):
        renamed = bits_value.replace('function(j)', 'function(zz)').replace('j==', 'zz==').replace('find(j)', 'find(zz)')
        self.assertIsNotNone(gsub(b'.', self.closure(renamed), b'QQ==', 99))

    def test_modified_callback_refused(self):
        changed = bits_value.replace('return q\nend', 'return "fake"\nend')
        self.assertIsNone(gsub(b'.', self.closure(changed), b'QQ==', 99))

    def test_captured_table_builtin(self):
        from moonveil.pure import table_type
        fn = self.closure(byte_value.replace('char(a)', 'k[1](a)'))
        fn.env.data['k'] = table_type({1: fn.env.get('string')['char']})
        self.assertEqual(gsub(b'%d%d%d?%d?%d?%d?%d?%d?', fn, b'01000001', 99), (b'A', 1))

    def test_wrong_char_builtin_refused(self):
        fn = self.closure(byte_value)
        fn.env.data['char'] = fn.env.get('string')['reverse']
        self.assertIsNone(gsub(b'%d%d%d?%d?%d?%d?%d?%d?', fn, b'01000001', 99))

    def test_replacement_limit(self):
        result, count = gsub(b'.', self.closure(bits_value), b'QQ==', 1)
        self.assertEqual(result, b'010000Q==')
        self.assertEqual(count, 1)

    def test_single_trailing_digit_preserved(self):
        self.assertEqual(gsub(b'%d%d%d?%d?%d?%d?%d?%d?', self.closure(byte_value), b'010000011', 99), (b'A1', 1))
if __name__ == '__main__':
    unittest.main()
