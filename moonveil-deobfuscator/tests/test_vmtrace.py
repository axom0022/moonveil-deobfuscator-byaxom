from builtins import ValueError as valueerror
import tempfile
import unittest
from pathlib import Path as path_value
from moonveil.luair import parse
from moonveil.vmtrace import machine_type, dump_all, trace, render, predicate
from moonveil.vmlayout import upvalue_field, shifted_byte, number_key


class trace_tests(unittest.TestCase):
    source = 'while state ~= 99 do if state == 1 then instruction=code[pc] state,opcode=2,instruction[100] elseif state == 2 then if opcode == 1 then result=registers[1] state=1 else state=99 end end end'

    def test_machine_fetch_is_structural(self):
        machine = machine_type(parse(self.source))
        self.assertEqual((machine.var, machine.end, machine.start, machine.ovar, machine.qvar), ('state', 99, 2, 'opcode', 'instruction'))

    def test_known_opcode_takes_only_matching_arm(self):
        machine = machine_type(parse(self.source))
        self.assertEqual(render(trace(machine, 1)), 'result = registers[1]\nnext')
        self.assertEqual(render(trace(machine, 2)), 'exit')

    def test_unknown_data_condition_retains_both_branches(self):
        source = self.source.replace('opcode == 1', 'external == 1')
        text = render(trace(machine_type(parse(source)), 1))
        self.assertIn('if external == 1 then', text)
        self.assertIn('else', text)
        self.assertIn('exit', text)

    def test_nan_sensitive_self_comparison_is_not_assumed_false(self):
        condition = parse('return x ~= x')[0][1][0]
        self.assertIsNone(predicate(condition, 'opcode', 1))

    def test_zero_has_lua_truthiness(self):
        condition = parse('return opcode and 0')[0][1][0]
        self.assertTrue(predicate(condition, 'opcode', 0))

    def test_predicate_cannot_run_a_call(self):
        condition = parse('return external()')[0][1][0]
        self.assertIsNone(predicate(condition, 'opcode', 1))

    def test_budget_is_bounded(self):
        with self.assertRaisesRegex(valueerror, 'budget'):
            trace(machine_type(parse(self.source)), 1, max_steps=0)

    def test_dynamic_state_transition_is_refused(self):
        source = self.source.replace('result=registers[1] state=1', 'state=external()')
        with self.assertRaisesRegex(valueerror, 'dynamic'):
            trace(machine_type(parse(source)), 1)

    def test_dump_groups_identical_semantics(self):
        with tempfile.TemporaryDirectory() as directory:
            path = path_value(directory) / 'handlers.txt'
            self.assertEqual(dump_all(parse(self.source), path), 2)
            text = path.read_text()
            self.assertIn('=== opcodes 1\n', text)
            self.assertIn('result = registers[1]', text)

    def test_missing_dispatcher_refused(self):
        with self.assertRaisesRegex(valueerror, 'missing'):
            machine_type(parse('while true do external() end'))

    def test_ambiguous_dispatcher_refused(self):
        with self.assertRaisesRegex(valueerror, 'ambiguous'):
            machine_type(parse(self.source + ' ' + self.source))


class layout_tests(unittest.TestCase):
    def expression(self, text):
        return parse('return ' + text)[0][1][0]

    def test_byte_field_uses_structure_and_numeric_value(self):
        self.assertTrue(shifted_byte(self.expression('mask(shift(word,0x10),0xff)'), 16))
        self.assertFalse(shifted_byte(self.expression('mask(shift(word,8),0xff)'), 16))
        self.assertFalse(shifted_byte(self.expression('mask(word,0xff)'), 16))

    def test_field_keys_are_integral(self):
        self.assertEqual(number_key(self.expression('0x10')), '16')
        self.assertIsNone(number_key(self.expression('2.5')))

    def test_upvalue_count_requires_fetch_witness(self):
        text = 'temporary = code[pc + 1]\ncount = temporary[77]\n'
        self.assertEqual(upvalue_field(text, {'77', '88'}), '77')
        self.assertIsNone(upvalue_field('temporary=external()\ncount=temporary[77]', {'77'}))

    def test_upvalue_witness_conflict_refused(self):
        text = 'temporary = code[pc + 1]\ncount = temporary[77]\ntemporary = code[pc + 1]\ncount = temporary[88]'
        with self.assertRaisesRegex(valueerror, 'conflict'):
            upvalue_field(text, {'77', '88'})


if __name__ == '__main__':
    unittest.main()
