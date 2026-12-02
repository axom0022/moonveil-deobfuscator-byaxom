import unittest
from moonveil.syntax import parse, to_source
from moonveil.legacy import recover, helperevaluator
from moonveil.pure import unsupported, env_type, closure_type, first
from moonveil import syntax as ast

class legacytests(unittest.TestCase):

    def test_literal_decoder_discovery(self):
        tree = parse('local function dec(s) return string.reverse(s) end local x=dec("cba") return x')
        tree, strings, details = recover(tree)
        self.assertEqual([s['text'] for s in strings], ['abc'])
        self.assertIn('"abc"', to_source(tree))

    def test_lexical_parameter_shadow_refused(self):
        tree = parse('local function dec(s) return string.reverse(s) end local function g(dec) return dec("abc") end return g')
        _, strings, _ = recover(tree)
        self.assertEqual(strings, [])

    def test_factory_can_define_but_not_run_large_function(self):
        source = 'return function() return function(x) ' + 'x=x+1 ' * 400 + ' return x end end'
        fn = ast.parse(source).body.body[0].values[0]
        ev = helperevaluator()
        closure = first(ev.call(closure_type(fn, env_type(ev.root)), []))
        self.assertIsInstance(closure, closure_type)
        with self.assertRaises(unsupported):
            ev.call(closure, [0])

    def test_forbidden_alias_remains_forbidden(self):
        ev = helperevaluator()
        for name in ('pcall', 'error', 'assert', 'setmetatable'):
            with self.assertRaises(unsupported):
                ev.call(ev.root.get(name), [])

    def test_large_function_never_inferred_success(self):
        source = 'local function vm(x) ' + 'x=x+1 ' * 400 + ' return "abc" end local z=vm("cipher")'
        _, strings, details = recover(parse(source))
        self.assertEqual(strings, [])
        self.assertIn('refused', details['initialization_stop'])
if __name__ == '__main__':
    unittest.main()
