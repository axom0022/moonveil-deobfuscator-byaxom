import tempfile
import unittest
from pathlib import Path as path_value
from moonveil.vmclassify import classify, build_classifier


class classifier_tests(unittest.TestCase):
    fields = dict(A='11', B='12', C='13', D='14', sD='15', sE='16', k1='17', k2='18', k3='19', aux='20', f1='21', kind='22', op='23')

    def classify(self, body):
        return classify(body, self.fields, {'nups': '999'}, 'ins')

    def test_register_rename_and_numeric_spelling(self):
        inferred, _ = self.classify('memory[ins[0xb]]=memory[ins[0xc]]\nnext')
        self.assertEqual(inferred, ('MOVE', '11', '12'))

    def test_subtract_constant_on_left_is_not_loadk(self):
        inferred, _ = self.classify('regs[ins[11]]=ins[17]-regs[ins[12]]\nnext')
        self.assertEqual(inferred, ('SUBRK', '11', '12'))

    def test_arithmetic_constant_and_register_roles(self):
        inferred, _ = self.classify('regs[ins[13]]=regs[ins[12]]*ins[17]\nnext')
        self.assertEqual(inferred, ('MULK', '13', '12'))
        inferred, _ = self.classify('regs[ins[13]]=regs[ins[12]]*regs[ins[11]]\nnext')
        self.assertEqual(inferred, ('MUL', '13', '12', '11'))

    def test_table_reads_and_writes(self):
        cases = [('regs[ins[11]]=regs[ins[12]][ins[17]]', ('GETFIELD', '11', '12')), ('regs[ins[11]][ins[17]]=regs[ins[12]]', ('SETFIELD', '11', '12')), ('regs[ins[11]]=regs[ins[12]][regs[ins[13]]]', ('GETTABLE', '11', '12', '13')), ('regs[ins[11]][regs[ins[12]]]=regs[ins[13]]', ('SETTABLE', '11', '12', '13'))]
        for text, expected in cases:
            self.assertEqual(self.classify(text + '\nnext')[0], expected)

    def test_aliases_preserve_parallel_assignment_values(self):
        inferred, _ = self.classify('a,b=ins[11],ins[12]\nregs[a]=regs[b]\nnext')
        self.assertEqual(inferred, ('MOVE', '11', '12'))

    def test_return_after_terminal_marker_is_parsed(self):
        self.assertEqual(self.classify('return unpack(regs,a,b)\nstop')[0], ('RETURN', '11', '12'))

    def test_conditional_jump_uses_alias_and_branch_direction(self):
        text = 'value=regs[ins[11]]\nif value then pc=pc+1\nnext\nelse pc=pc+ins[15]\nnext\nend'
        self.assertEqual(self.classify(text)[0], ('JUMPIFNOT', '11'))

    def test_unknown_operation_is_never_nop(self):
        self.assertEqual(self.classify('external_operation()\nnext')[0], ('UNKNOWN',))

    def test_extra_external_effect_is_not_discarded(self):
        for body in ('external()\nregs[ins[11]]=regs[ins[12]]\nnext', 'regs[ins[11]]=regs[ins[12]]\nother[1]=9\nnext', 'if external then regs[ins[11]]=regs[ins[12]] end\nnext'):
            self.assertEqual(self.classify(body)[0], ('UNKNOWN',))

    def test_decryption_prefix_is_decoded_not_taken_from_a_comment(self):
        text = "key='\\065\\066'..key\nfor i=1,#value do output=output..char(xor(byte(value,i),byte(key,(i-1)%#key+1))) end\nnext"
        info, metadata = self.classify(text)
        self.assertEqual(info, ('DECRYPT_SINGLE',))
        self.assertEqual(metadata['prefix'], b'AB')

    def test_stub_opcode_is_read_by_field_not_table_order(self):
        text = 'if ins[13]==9 then code[pc]={[13]=0,[11]=xor(ins[11],7),[12]=xor(ins[12],8),[23]=42}\nnext\nend'
        _, metadata = self.classify(text)
        self.assertEqual(metadata['stubs'], {9: (42, 7, 8)})

    def test_missing_instruction_provenance_refuses_classification(self):
        with tempfile.TemporaryDirectory() as directory:
            path = path_value(directory) / 'handlers.txt'
            path.write_text('=== opcodes 7\nregs[ins[11]]=regs[ins[12]]\nnext\n')
            result = build_classifier(path, self.fields, {'nups': '999'})
        self.assertEqual(result['op_map'], {7: ('UNKNOWN',)})

    def test_conflicting_prefixes_are_not_guessed(self):
        body = lambda prefix: "key='" + prefix + "'..key\nfor i=1,#value do output=output..char(xor(byte(value,i),byte(key,(i-1)%#key+1))) end\nnext\n"
        text = 'instruction variable: ins\n=== opcodes 1\n' + body('first') + '=== opcodes 2\n' + body('second')
        with tempfile.TemporaryDirectory() as directory:
            path = path_value(directory) / 'handlers.txt'
            path.write_text(text)
            result = build_classifier(path, self.fields, {'nups': '999'})
        self.assertFalse(result['prefix_inferred'])


if __name__ == '__main__':
    unittest.main()
