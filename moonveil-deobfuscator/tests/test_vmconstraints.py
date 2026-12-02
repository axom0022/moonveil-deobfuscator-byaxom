from builtins import ValueError as valueerror
import unittest
from moonveil.luair import parse
from moonveil.vmconstraints import integer_domain, ycond, collect


class constraint_tests(unittest.TestCase):
    def condition(self, source):
        return parse('return ' + source)[0][1][0]

    def leaves(self, source, constraints=()):
        output, warnings = {}, []
        collect(parse(source), 'state', constraints, output, warnings)
        return output, warnings

    def test_comparison_normalization(self):
        self.assertEqual(ycond(self.condition('3 < state'), 'state'), ('>', 3))
        self.assertEqual(ycond(self.condition('not (state <= 4)'), 'state'), ('>', 4))
        self.assertEqual(ycond(self.condition('not not (state == 4)'), 'state'), ('==', 4))
        self.assertIsNone(ycond(self.condition('state < unknown'), 'state'))

    def test_fractional_bounds_have_integer_semantics(self):
        self.assertEqual(integer_domain().constrain('>', 2.5).lower, 3)
        self.assertEqual(integer_domain().constrain('<', 2.5).upper, 2)
        self.assertTrue(integer_domain().constrain('==', 2.5).impossible)
        self.assertEqual(integer_domain().constrain('~=', 2.5), integer_domain())

    def test_excluded_endpoints_and_contradictions(self):
        domain = integer_domain().constrain('>=', 1).constrain('<=', 3).constrain('~=', 1).constrain('~=', 3)
        self.assertEqual(domain.singleton(), 2)
        self.assertTrue(domain.constrain('~=', 2).impossible)
        self.assertTrue(integer_domain().constrain('>', 5).constrain('<', 2).impossible)

    def test_bounds_are_not_arbitrarily_clipped(self):
        value = 10 ** 40
        self.assertEqual(integer_domain().constrain('==', value).singleton(), value)

    def test_nested_dispatch_and_else_constraints(self):
        out, warnings = self.leaves('if state < 2 then if state == 1 then a() end elseif state == 2 then b() else c() end')
        self.assertEqual(set(out), {1, 2})
        self.assertEqual(out[1], parse('a()'))
        self.assertEqual(len(warnings), 1)
        self.assertEqual(warnings[0][:3], ('range', 3, float('inf')))

    def test_unreachable_leaf_is_not_reported(self):
        out, warnings = self.leaves('if state == 2 then if state == 3 then impossible() else live() end end')
        self.assertEqual(set(out), {2})
        self.assertEqual(out[2], parse('live()'))
        self.assertEqual(warnings, [])

    def test_non_state_condition_remains_uninterpreted(self):
        source = 'if external() then a() else b() end'
        out, warnings = self.leaves(source, [('==', 4)])
        self.assertEqual(out[4], parse(source))
        self.assertEqual(warnings, [])

    def test_nonsingleton_range_does_not_invent_state(self):
        out, warnings = self.leaves('a()', [('>=', 1), ('<=', 4)])
        self.assertEqual(out, {})
        self.assertEqual(warnings, [('range', 1, 4, parse('a()'))])

    def test_duplicate_output_does_not_replace_previous_block(self):
        out, warnings = {2: parse('first()')}, []
        collect(parse('second()'), 'state', [('==', 2)], out, warnings)
        self.assertEqual(out[2], parse('first()'))
        self.assertEqual(warnings[0], ('dup', 2))
        self.assertEqual(warnings[1][3], parse('second()'))

    def test_budget_refuses_further_work(self):
        with self.assertRaisesRegex(valueerror, 'budget'):
            collect(parse('if state == 1 then a() end'), 'state', [], {}, [], max_states=1)


if __name__ == '__main__':
    unittest.main()
