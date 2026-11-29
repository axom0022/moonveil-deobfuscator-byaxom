import json
from pathlib import Path as path_value
import subprocess
import sys
import tempfile
import unittest

class clitests(unittest.TestCase):

    def test_full_recovery_gate_rejects_incomplete(self):
        with tempfile.TemporaryDirectory() as d:
            p = path_value(d) / 'input.lua'
            p.write_text('return 1')
            out = path_value(d) / 'output'
            result = subprocess.run([sys.executable, '-m', 'moonveil', str(p), '-o', str(out), '--require-full'], cwd=path_value(__file__).resolve().parents[1], capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 3, result.stderr)
            report = json.loads((out / 'input' / 'report.json').read_text())
            self.assertFalse(report['recovery_complete'])
            self.assertIn('gate FAILED', result.stdout)
if __name__ == '__main__':
    unittest.main()
