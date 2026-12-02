from builtins import ValueError as valueerror
import unittest
from moonveil.vmcode import compile, codeerror
from moonveil.luair import parse
from moonveil.luaruntime import make_interp, scope_type, returnex, luafunction
from moonveil.exportsource import render


def prototype(rows, *, params=0, slots=8, ups=0, children=None):
    return dict(name='', nparams=params, nslots=slots, nups=ups, children=children or {}, code=[dict(pc=index, **row) for index, row in enumerate(rows, 1)])


def instruction(operation, **values):
    return dict(op=operation, **values)


class compiler_tests(unittest.TestCase):
    def evaluate(self, proto, arguments=(), install=None):
        source, statistics = compile(proto)
        def run(text):
            runtime = make_interp()
            if install:
                install(runtime)
            scope = scope_type()
            scope.v['...'] = list(arguments)
            try:
                runtime.block(parse(text), scope)
            except returnex as returned:
                return returned.v
            return []
        values = run(source)
        exported, _ = render(source)
        actual = run(exported)
        normalized = lambda items: ['function' if isinstance(item, luafunction) else item for item in items]
        self.assertEqual(normalized(values), normalized(actual))
        return values, source, statistics

    def test_arithmetic_and_no_dispatch_vm(self):
        proto = prototype([instruction('LOADN', a=0, value=7), instruction('LOADN', a=1, value=3), instruction('SUB', a=2, b=0, c=1), instruction('RETURN', a=2, n=1)])
        values, source, stats = self.evaluate(proto)
        self.assertEqual(values, [4])
        self.assertNotIn('goto', source)
        self.assertNotIn('while', source)
        self.assertEqual(stats['instructions'], 4)

    def test_constant_minus_register_is_not_load_constant(self):
        proto = prototype([instruction('LOADN', a=0, value=3), instruction('SUBRK', a=1, b=0, k=10), instruction('RETURN', a=1, n=1)])
        self.assertEqual(self.evaluate(proto)[0], [7])

    def test_branch_merge(self):
        proto = prototype([instruction('LOADB', a=0, value=False, target=2), instruction('JUMPIF', a=0, target=5), instruction('LOADN', a=1, value=9), instruction('JUMP', target=6), instruction('LOADN', a=1, value=4), instruction('RETURN', a=1, n=1)])
        self.assertEqual(self.evaluate(proto)[0], [9])

    def test_natural_while_loop(self):
        proto = prototype([instruction('LOADN', a=0, value=0), instruction('LOADN', a=1, value=3), instruction('ADDK', a=0, b=0, k=1), instruction('JUMPIFLT', a=0, b=1, target=3), instruction('RETURN', a=0, n=1)])
        self.assertEqual(self.evaluate(proto)[0], [3])

    def test_numeric_for_loop(self):
        proto = prototype([instruction('LOADN', a=0, value=3), instruction('LOADN', a=1, value=1), instruction('LOADN', a=2, value=1), instruction('LOADN', a=4, value=0), instruction('FORNPREP', a=0, target=8), instruction('ADD', a=4, b=4, c=2), instruction('FORNLOOP', a=0, target=6), instruction('RETURN', a=4, n=1)])
        values, source, _ = self.evaluate(proto)
        self.assertEqual(values, [6])
        self.assertIn('while ', source)

    def test_numeric_loop_break(self):
        proto = prototype([instruction('LOADN', a=0, value=10), instruction('LOADN', a=1, value=1), instruction('LOADN', a=2, value=1), instruction('LOADN', a=4, value=0), instruction('FORNPREP', a=0, target=10), instruction('ADD', a=4, b=4, c=2), instruction('LOADN', a=5, value=2), instruction('JUMPIFEQ', a=2, b=5, target=10), instruction('FORNLOOP', a=0, target=6), instruction('RETURN', a=4, n=1)])
        self.assertEqual(self.evaluate(proto)[0], [3])

    def child(self):
        return prototype([instruction('GETUPVAL', a=1, u=0), instruction('ADD', a=1, b=1, c=0), instruction('SETUPVAL', a=1, u=0), instruction('RETURN', a=1, n=1)], params=1, ups=1)

    def shared_program(self, mode):
        return prototype([instruction('LOADN', a=0, value=4), instruction('CLOSURE', a=1, child='1', caps=[(mode, 0)]), instruction('LOADN', a=0, value=9), instruction('MOVE', a=2, b=1), instruction('LOADN', a=3, value=1), instruction('CALL', a=2, nargs=1, nres=1), instruction('RETURN', a=0, n=3)], children={'1': self.child()})

    def test_shared_cell_mutation(self):
        values, _, _ = self.evaluate(self.shared_program(1))
        self.assertEqual((values[0], values[2]), (10, 10))

    def test_copy_capture_does_not_alias_register(self):
        values, _, _ = self.evaluate(self.shared_program(0))
        self.assertEqual((values[0], values[2]), (9, 5))

    def test_close_detaches_future_register_writes(self):
        proto = self.shared_program(1)
        proto['code'].insert(2, instruction('CLOSEUPVALS', a=0))
        for position, row in enumerate(proto['code'], 1):
            row['pc'] = position
        values, _, _ = self.evaluate(proto)
        self.assertEqual((values[0], values[2]), (9, 5))

    def test_forwarded_capture_cell(self):
        middle = prototype([instruction('CLOSURE', a=0, child='1', caps=[(2, 0)]), instruction('RETURN', a=0, n=1)], ups=1, children={'1': self.child()})
        root = prototype([instruction('LOADN', a=0, value=4), instruction('CLOSURE', a=1, child='1', caps=[(1, 0)]), instruction('CALL', a=1, nargs=0, nres=1), instruction('LOADN', a=0, value=20), instruction('MOVE', a=2, b=1), instruction('LOADN', a=3, value=2), instruction('CALL', a=2, nargs=1, nres=1), instruction('RETURN', a=2, n=1)], children={'1': middle})
        self.assertEqual(self.evaluate(root)[0], [22])

    def test_multireturn_preserves_nil_and_count(self):
        proto = prototype([instruction('GETIMPORT', a=0, path=['external']), instruction('CALL', a=0, nargs=0, nres=-1), instruction('RETURN', a=0, n=-1)], slots=3)
        self.assertEqual(self.evaluate(proto, install=lambda runtime: runtime.g_value.set(b'external', lambda: [1, None, 3, 4, None]))[0], [1, None, 3, 4, None])

    def test_multireturn_as_call_arguments(self):
        proto = prototype([instruction('GETIMPORT', a=0, path=['consumer']), instruction('GETIMPORT', a=1, path=['producer']), instruction('CALL', a=1, nargs=0, nres=-1), instruction('CALL', a=0, nargs=-1, nres=1), instruction('RETURN', a=0, n=1)])
        def install(runtime):
            runtime.g_value.set(b'producer', lambda: [3, None, 5])
            runtime.g_value.set(b'consumer', lambda *args: [len(args)])
        self.assertEqual(self.evaluate(proto, install=install)[0], [3])

    def test_expansion_overwrite_is_refused(self):
        proto = prototype([instruction('GETIMPORT', a=0, path=['external']), instruction('CALL', a=0, nargs=0, nres=-1), instruction('LOADN', a=1, value=4), instruction('RETURN', a=0, n=-1)])
        with self.assertRaisesRegex(codeerror, 'overwritten'):
            compile(proto)

    def test_unbound_expansion_is_refused(self):
        with self.assertRaisesRegex(codeerror, 'producer'):
            compile(prototype([instruction('RETURN', a=0, n=-1)]))

    def test_method_lookup_is_evaluated_once(self):
        proto = prototype([instruction('GETIMPORT', a=0, path=['object']), instruction('NAMECALL', a=0, o=0, k='method'), instruction('CALL', a=0, nargs=1, nres=1), instruction('RETURN', a=0, n=1)])
        def install(runtime):
            from moonveil.luaruntime import luatable
            obj = luatable()
            obj.set(b'method', lambda self: [self is obj])
            runtime.g_value.set(b'object', obj)
        self.assertEqual(self.evaluate(proto, install=install)[0], [True])

    def test_numeric_loop_uses_third_register_and_leaves_incremented_counter(self):
        proto = prototype([instruction('LOADN', a=0, value=3), instruction('LOADN', a=1, value=1), instruction('LOADN', a=2, value=1), instruction('FORNPREP', a=0, target=7), instruction('MOVE', a=4, b=2), instruction('FORNLOOP', a=0, target=5), instruction('RETURN', a=2, n=3)])
        self.assertEqual(self.evaluate(proto)[0], [4, None, 3])

    def test_numeric_loop_counter_mutation_changes_iteration(self):
        proto = prototype([instruction('LOADN', a=0, value=5), instruction('LOADN', a=1, value=1), instruction('LOADN', a=2, value=1), instruction('LOADN', a=4, value=0), instruction('FORNPREP', a=0, target=9), instruction('ADDK', a=4, b=4, k=1), instruction('ADDK', a=2, b=2, k=1), instruction('FORNLOOP', a=0, target=6), instruction('RETURN', a=4, n=1)])
        self.assertEqual(self.evaluate(proto)[0], [3])

    def test_dynamic_call_does_not_clear_unreturned_registers(self):
        proto = prototype([instruction('LOADN', a=3, value=42), instruction('GETIMPORT', a=0, path=['external']), instruction('CALL', a=0, nargs=0, nres=-1), instruction('RETURN', a=3, n=1)])
        self.assertEqual(self.evaluate(proto, install=lambda runtime: runtime.g_value.set(b'external', lambda: [1]))[0], [42])

    def test_root_varargs_preserve_holes(self):
        proto = prototype([instruction('GETVARARGS', a=0, n=-1), instruction('RETURN', a=0, n=-1)])
        self.assertEqual(self.evaluate(proto, [1, None, 3, None])[0], [1, None, 3, None])

    def generic_program(self, stop=False):
        rows = [instruction('GETIMPORT', a=0, path=['iterator']), instruction('LOADNIL', a=1), instruction('LOADNIL', a=2), instruction('LOADN', a=5, value=0), instruction('FORGPREP', a=0, target=8 if stop else 7), instruction('ADD', a=5, b=5, c=4)]
        if stop:
            rows.append(instruction('JUMP', target=9))
        rows += [instruction('FORGLOOP', a=0, nvars=2, target=6), instruction('RETURN', a=2, n=4)]
        return prototype(rows)

    def install_iterator(self, runtime):
        def iterator(state, control):
            number = 1 if control is None else control + 1
            return [None] if number > 3 else [number, number * 2]
        runtime.g_value.set(b'iterator', iterator)

    def test_generic_loop_updates_control_and_final_nil_results(self):
        values, _, _ = self.evaluate(self.generic_program(), install=self.install_iterator)
        self.assertEqual(values, [3, None, None, 12])

    def test_generic_break_preserves_last_result_registers(self):
        values, _, _ = self.evaluate(self.generic_program(True), install=self.install_iterator)
        self.assertEqual(values, [1, 1, 2, 2])

    def test_invalid_register_and_missing_child_refused(self):
        for row in (instruction('MOVE', a=99, b=0), instruction('CLOSURE', a=0, child='1', caps=[])):
            with self.assertRaises(codeerror):
                compile(prototype([row]))


if __name__ == '__main__':
    unittest.main()
