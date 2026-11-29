import hashlib, json, os, tempfile, unittest
from pathlib import Path as path_value
from unittest.mock import patch
from moonveil.v2 import recover
from moonveil.v2model import recover_cfg
from moonveil.exportsource import render
from moonveil.vm import bounded_interpreter
from moonveil.vendor.moonveil_vm.luai import scope_type, returnex
from moonveil.vendor.moonveil_vm.lparse import parse

@unittest.skipUnless(os.environ.get('MOONVEIL_ALL_SAMPLES'), 'optional selected-input fixture')
class environmentpublictests(unittest.TestCase):

    def test_environment_keyed_child_source_and_modeled_effects(self):
        path = path_value(os.environ['MOONVEIL_ALL_SAMPLES']) / '2.0.26/42a33c22d3fff97e.lua'
        self.assertTrue(path.is_file())
        state = {}
        captured = []

        def inspect(it, entry, proto, tables):
            state.update(it=it, globals=dict(it.g_value.h))

        def cfg(it, inner, tables):
            captured.append((it, inner, tables))
            return recover_cfg(it, inner, tables)
        with tempfile.TemporaryDirectory() as folder:
            with patch('moonveil.v2model.recover_cfg', side_effect=cfg):
                report = recover(path.read_text(), folder, _inspect=inspect)
            stage = report['keyed_stage']
            self.assertEqual(stage['status'], 'keyed_source_candidate', stage)
            self.assertEqual(len(stage['attempts']), 8)
            self.assertEqual(sum((a['status'] == 'nonempty_image' for a in stage['attempts'])), 1)
            self.assertEqual(stage['images'][0]['decoded_instructions'], 4)
            self.assertEqual(stage['host_api_calls_executed'], 0)
            self.assertFalse(stage['payload_executed'])
            self.assertFalse(stage['recovery_complete'])
            self.assertEqual(state['it'].g_value.h, state['globals'])
            text = (path_value(folder) / 'v2-keyed-model-candidate.lua').read_text()
            exported, checks = render(text)
            expected = [['hi, this is skid vm WITH antitamper/safeEnv'], ['~ brought to you by discord.gg/25ms ~']]
            self.assertEqual(text, "print('hi, this is skid vm WITH antitamper/safeEnv')\nprint('~ brought to you by discord.gg/25ms ~')\n")
            self.assertEqual(len(captured), 1)
            it, inner, tables = captured[0]
            events = []
            reads = []
            saved = it.g_value.get(b'print')
            index = it.index

            def record(*args):
                events.append([a.decode() if isinstance(a, bytes) else a for a in args])
                return []

            def traced(obj, key):
                if any((obj is t for t in tables)):
                    reads.append(key)
                return index(obj, key)
            try:
                it.g_value.set(b'print', record)
                it.index = traced
                self.assertEqual(it.call(inner, []), [])
            finally:
                it.g_value.set(b'print', saved)
                it.index = index
            clean, counter = bounded_interpreter()
            actual = []

            def output(*args):
                actual.append([a.decode() if isinstance(a, bytes) else a for a in args])
                return []
            clean.g_value.set(b'print', output)
            try:
                clean.block(parse(text), scope_type())
            except returnex:
                pass
            self.assertEqual(events, expected)
            self.assertEqual(actual, events)
            self.assertEqual(set(reads), {1, 2, 3, 4})
            audit = {'input': str(path.relative_to(path_value(os.environ['MOONVEIL_ALL_SAMPLES']))), 'input_sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'candidate_sha256': hashlib.sha256(exported.encode()).hexdigest(), 'candidate_source': text, 'original_constructed_child_model_events': events, 'emitted_source_model_events': actual, 'model_events_equal': events == actual, 'child_instruction_pcs_visited': sorted(set(reads)), 'recovery_payload_executed': False, 'validation_child_executed_in_restricted_interpreter': True, 'host_api_calls_executed': 0, 'native_equivalence_proven': False, 'constructor': stage}
            if os.environ.get('MOONVEIL_ENVIRONMENT_AUDIT'):
                path_value(os.environ['MOONVEIL_ENVIRONMENT_AUDIT']).write_text(json.dumps(audit, indent=2) + '\n')
