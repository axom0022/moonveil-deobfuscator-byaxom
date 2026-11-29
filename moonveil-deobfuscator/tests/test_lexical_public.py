import os, tempfile, unittest
from pathlib import Path as path_value
from moonveil.stagedvm import recover
from moonveil.exportsource import render
from callbackmodel import run

class publiclexicalfixturetests(unittest.TestCase):

    def test_callback_recovery_and_mock_host_effects_match(self):
        root = os.environ.get('MOONVEIL_ALL_SAMPLES')
        if not root:
            self.skipTest('MOONVEIL_ALL_SAMPLES optional public corpus not configured')
        path = path_value(root) / 'v1.2.1/3fd7083961c0a377.lua'
        if not path.is_file():
            self.skipTest('optional public callback fixture not installed')
        source = path.read_text()
        with tempfile.TemporaryDirectory() as d:
            report = recover(source, d)
            self.assertEqual(report['status'], 'source_candidate', report)
            self.assertEqual(report['semantic_cfg']['decoded_instructions'], 886)
            self.assertEqual(report['semantic_cfg']['discovered_prototypes'], 7)
            self.assertFalse(report['recovery_complete'])
            self.assertEqual(report['host_api_calls_executed'], 0)
            candidate, _ = render((path_value(d) / 'staged-candidate.lua').read_text())
        for options in ({}, {'keyboard': False, 'character': False}, {'descendant': False, 'knob': -100}, {'knob': 1000}):
            with self.subTest(options=options):
                original, n1, steps1 = run(source, False, options)
                recovered, n2, steps2 = run(candidate, True, options)
                self.assertEqual(n1, n2)
                self.assertEqual(original, recovered)
                self.assertGreater(steps1, steps2)
if __name__ == '__main__':
    unittest.main()
