import unittest
from moonveil.luair import parse
from moonveil.luaopt import fold, walk
from moonveil.vmmemo import specialized
from moonveil.vmrecognize import nodes, xor_aliases


class memo_tests(unittest.TestCase):
    prefix = 'local xor=bit32.bxor local cache,helper cache,helper={},function(a,b,key) cache[key]=xor(a,5)-xor(b,7) return cache[key] end '

    def rewrite(self, suffix, prefix=None):
        tree = walk(parse((self.prefix if prefix is None else prefix) + suffix), fold)
        return tree, specialized(tree, xor_aliases(tree))

    def last_value(self, tree):
        return tree[-1][1][0]

    def test_constant_cached_helper_is_specialized(self):
        _, tree = self.rewrite('return cache[2] or helper(10,4,2)')
        self.assertEqual(self.last_value(tree), ('num', (10 ^ 5) - (4 ^ 7)))

    def test_different_keys_can_have_different_results(self):
        _, tree = self.rewrite('local a=cache[2] or helper(10,4,2) return cache[3] or helper(20,1,3)')
        self.assertEqual(self.last_value(tree), ('num', (20 ^ 5) - (1 ^ 7)))

    def test_parameter_order_is_not_assumed(self):
        prefix = 'local xor=bit32.bxor local cache,helper cache,helper=function(key,b,a) cache[key]=xor(a,5)-xor(b,7) return cache[key] end,{} '
        prefix = prefix.replace('cache,helper=function', 'helper,cache=function')
        _, tree = self.rewrite('return cache[2] or helper(2,4,10)', prefix)
        self.assertEqual(self.last_value(tree), ('num', 12))

    def test_conflicting_same_key_values_refused(self):
        before, after = self.rewrite('local a=cache[2] or helper(10,4,2) return cache[2] or helper(20,1,2)')
        self.assertIs(before, after)

    def test_extra_cache_write_refused(self):
        before, after = self.rewrite('cache[2]=9 return cache[2] or helper(10,4,2)')
        self.assertIs(before, after)

    def test_escaped_cache_refused(self):
        before, after = self.rewrite('external(cache) return cache[2] or helper(10,4,2)')
        self.assertIs(before, after)

    def test_direct_helper_call_refused(self):
        before, after = self.rewrite('helper(1,2,3) return cache[2] or helper(10,4,2)')
        self.assertIs(before, after)

    def test_helper_and_alias_rebinding_refused(self):
        for extra in ('helper=external ', 'xor=external ', 'local xor=external ', 'for xor=1,2 do end '):
            before, after = self.rewrite(extra + 'return cache[2] or helper(10,4,2)')
            self.assertIs(before, after)

    def test_other_cache_key_read_refused(self):
        prefix = self.prefix.replace('return cache[key]', 'return cache[key+1]')
        before, after = self.rewrite('return cache[2] or helper(10,4,2)', prefix)
        self.assertIs(before, after)

    def test_external_call_refused_without_executing(self):
        prefix = self.prefix.replace('xor(a,5)', 'external(a,5)')
        before, after = self.rewrite('return cache[2] or helper(10,4,2)', prefix)
        self.assertIs(before, after)

    def test_mismatched_cache_key_refused(self):
        before, after = self.rewrite('return cache[3] or helper(10,4,2)')
        self.assertIs(before, after)

    def test_dynamic_arguments_refused(self):
        before, after = self.rewrite('return cache[2] or helper(external(),4,2)')
        self.assertIs(before, after)

    def test_scalar_local_arithmetic_helper(self):
        prefix = 'local cache,helper cache,helper={},function(a,key) local value=a*2+1 cache[key]=value return value end '
        _, tree = self.rewrite('return cache[2] or helper(10,2)', prefix)
        self.assertEqual(self.last_value(tree), ('num', 21))

    def test_no_cross_run_mutable_alias_state(self):
        _, first = self.rewrite('return cache[2] or helper(10,4,2)')
        prefix = self.prefix.replace('bit32.bxor', 'external')
        before, after = self.rewrite('return cache[2] or helper(10,4,2)', prefix)
        self.assertIs(before, after)
        self.assertEqual(self.last_value(first), ('num', 12))


if __name__ == '__main__':
    unittest.main()
