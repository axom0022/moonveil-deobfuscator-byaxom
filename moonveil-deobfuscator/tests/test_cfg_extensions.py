import unittest
from moonveil.vm import bounded_interpreter
from moonveil.v2cfg import snapshot, stepper_type, unsupported
from moonveil.v2normalize import propose
from moonveil.vendor.moonveil_vm.lparse import parse
from moonveil.vendor.moonveil_vm.luai import scope_type, luatable
vm = "function()\n local regs={};local pc=1\n while true do\n  local ins=code[pc]\n  if ins.op==1 then code[3].value='plain';ins.op=2;pc=3\n  elseif ins.op==2 then pc=3\n  elseif ins.op==3 then regs[1]=ins.value;return\n  else return end\n end\nend"

def setup(source=vm, aux_empty=True):
    it, _ = bounded_interpreter()
    scope = scope_type()
    code = luatable()
    for i, op in [(1, 1), (2, 0), (3, 3)]:
        row = luatable()
        if i != 2 or not aux_empty:
            row.set(b'op', op)
        if i == 3:
            row.set(b'value', b'cipher')
        code.set(i, row)
    scope.v['code'] = code
    vector = luatable()
    vector.set(1, code)
    scope.v['codes'] = vector
    fn = it.ev(parse('return ' + source)[0][1][0], scope)
    return (it, scope, code, fn)

class extendedreplaytests(unittest.TestCase):

    def test_empty_aux_forward_decoder_transaction(self):
        it, scope, code, fn = setup()
        snap = snapshot(it, fn, [code])
        result = propose(it, snap, [code], 1, {}, fn.body)
        self.assertIsNotNone(result)
        image, flow, record = result
        self.assertEqual(record['targets'], [1, 3])
        self.assertEqual(flow['target'], 3)
        self.assertEqual(code.get(1).get(b'op'), 1)
        self.assertEqual(code.get(3).get(b'value'), b'cipher')
        self.assertEqual(image.get(3).get(b'value'), b'plain')

    def test_nonempty_intervening_row_refused(self):
        it, scope, code, fn = setup(aux_empty=False)
        snap = snapshot(it, fn, [code])
        self.assertIsNone(propose(it, snap, [code], 1, {}, fn.body))

    def test_indexed_instruction_table_fetch(self):
        it, scope, code, fn = setup(vm.replace('code[pc]', 'codes[1][pc]'))
        snap = snapshot(it, fn, [code])
        self.assertEqual(snap['code_name'], 'codes[1]')
        step = stepper_type(it, snap, [code])
        step.entry_body = fn.body
        flow = step.tree(3)
        self.assertEqual(flow['kind'], 'return')

    def test_safe_builtin_before_fetch(self):
        it, scope, code, fn = setup(vm.replace('local regs={}', 'local unused=type(1);local regs={}'))
        self.assertIs(snapshot(it, fn, [code])['code'], code)

    def test_application_global_before_fetch_stays_blocked(self):
        it, scope, code, fn = setup(vm.replace('local regs={}', 'local unsafe=game;local regs={}'))
        with self.assertRaises(unsupported):
            snapshot(it, fn, [code])

    def test_global_self_alias_does_not_corrupt_builtin_identity(self):
        it, scope, code, fn = setup()
        it.g_value.set(b'_G', it.g_value)
        it.g_value.set(b'_ENV', it.g_value)
        step = stepper_type(it, snapshot(it, fn, [code]), [code])
        self.assertEqual(step.builtins[id(it.g_value.get(b'type'))], 'type')
