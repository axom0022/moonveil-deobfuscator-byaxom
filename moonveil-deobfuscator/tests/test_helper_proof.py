import unittest
from moonveil.helperproof import range_unpack
from moonveil.luaruntime import make_interp, scope_type, luatable
from moonveil.luair import parse
from moonveil.v2cfg import literal, unsupported
from moonveil.closurecfg import frames_equal


class helperprooftests(unittest.TestCase):

    def model(self, body):
        it = make_interp()
        scope = scope_type()
        fn = it.ev(parse('return function(a,b,c) ' + body + ' end')[0][1][0], scope)
        scope.v['f'] = fn
        return it, scope, fn

    def test_canonical(self):
        it, scope, fn = self.model('if b>c then return end return a[b],f(a,b+1,c)')
        self.assertTrue(range_unpack(it, fn))

    def test_flattened(self):
        body = 'local s=19 repeat while true do if s==19 then if b>c then s=1 else s=2 end break elseif s==1 then return else return a[b],f(a,b+1,c) end end until false'
        it, scope, fn = self.model(body)
        self.assertTrue(range_unpack(it, fn))

    def test_flattened_helper_with_captured_scalar_bit_operation(self):
        body = 'local state=xor(1,2) repeat if state==3 then if b>c then state=1 else state=2 end elseif state==1 then return else return a[b],f(a,b+1,c) end until false'
        it, scope, fn = self.model(body)
        scope.v['xor'] = it.g_value.get(b'bit32').get(b'bxor')
        self.assertTrue(range_unpack(it, fn))

    def test_empty_range_value_refused(self):
        it, scope, fn = self.model('if b>c then return 1 end return a[b],f(a,b+1,c)')
        self.assertFalse(range_unpack(it, fn))

    def test_wrong_step_refused(self):
        it, scope, fn = self.model('if b>c then return end return a[b],f(a,b+2,c)')
        self.assertFalse(range_unpack(it, fn))

    def test_captured_write_refused_without_mutation(self):
        it, scope, fn = self.model('out[1]=1 if b>c then return end return a[b],f(a,b+1,c)')
        scope.v['out'] = luatable()
        self.assertFalse(range_unpack(it, fn))
        self.assertEqual(scope.v['out'].h, {})

    def test_captured_assignment_refused(self):
        it, scope, fn = self.model('state=1 if b>c then return end return a[b],f(a,b+1,c)')
        scope.v['state'] = 0
        self.assertFalse(range_unpack(it, fn))
        self.assertEqual(scope.v['state'], 0)

    def test_symbolic_truthiness_refused(self):
        it, scope, fn = self.model('if b then if b>c then return end return a[b],f(a,b+1,c) end')
        self.assertFalse(range_unpack(it, fn))

    def test_symbolic_unary_refused(self):
        it, scope, fn = self.model('if not not b then if b>c then return end return a[b],f(a,b+1,c) end')
        self.assertFalse(range_unpack(it, fn))

    def test_input_array_length_is_not_assumed_empty(self):
        it, scope, fn = self.model('if #a==0 then if b>c then return end return a[b],f(a,b+1,c) end')
        self.assertFalse(range_unpack(it, fn))

    def test_recursive_expansion_cannot_be_truncated(self):
        it, scope, fn = self.model('if b>c then return end local x=f(a,b+1,c) return a[b],x')
        self.assertFalse(range_unpack(it, fn))

    def test_nested_symbolic_condition_refused(self):
        it, scope, fn = self.model('local function g(x) if x then return true end end if g(b) then if b>c then return end return a[b],f(a,b+1,c) end')
        self.assertFalse(range_unpack(it, fn))

    def test_external_call_not_executed(self):
        it, scope, fn = self.model('external() if b>c then return end return a[b],f(a,b+1,c)')
        calls = []
        scope.v['external'] = lambda: calls.append(True)
        self.assertFalse(range_unpack(it, fn))
        self.assertEqual(calls, [])

    def test_rebound_math_callable_not_executed(self):
        it, scope, fn = self.model('math.floor(1) if b>c then return end return a[b],f(a,b+1,c)')
        calls = []
        it.g_value.get(b'math').set(b'floor', lambda x: calls.append(x) or [x])
        self.assertFalse(range_unpack(it, fn))
        self.assertEqual(calls, [])

    def test_bounded_infinite_loop(self):
        it, scope, fn = self.model('while true do end')
        self.assertFalse(range_unpack(it, fn, limit=100))

    def test_hooks_restored(self):
        it, scope, fn = self.model('if b>c then return end return a[b],f(a,b+1,c)')
        before = dict(it.__dict__)
        self.assertTrue(range_unpack(it, fn))
        self.assertEqual(it.__dict__, before)

    def test_nonfinite_scalars(self):
        self.assertEqual(literal(float('inf')), '(1/0)')
        self.assertEqual(literal(float('-inf')), '(-1/0)')
        with self.assertRaisesRegex(unsupported, 'NaN representation'):
            literal(float('nan'))
        self.assertFalse(frames_equal(0.0, -0.0, {}, {}))
        self.assertTrue(frames_equal(float('nan'), float('nan'), {}, {}))
        self.assertFalse(frames_equal(float('inf'), float('-inf'), {}, {}))


if __name__ == '__main__':
    unittest.main()
