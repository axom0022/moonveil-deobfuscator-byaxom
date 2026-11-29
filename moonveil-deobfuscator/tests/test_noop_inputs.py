from builtins import AssertionError as assertionerror, ValueError as valueerror
import json, tempfile, unittest
from pathlib import Path as path_value
from unittest.mock import patch
from moonveil.exportsource import export_noop, banner, render
from moonveil.core import analyze
from moonveil.__main__ import main

class noopinputtests(unittest.TestCase):

    def test_empty_whitespace_and_comments(self):
        for raw in (b'', b' \t\r\n', b'-- comment', b'--[[\nprint("inside comment")\n]]', b'--[=[ long ]=]\n-- tail'):
            with self.subTest(raw=raw), tempfile.TemporaryDirectory() as d:
                report = export_noop('x.lua', raw, d)
                self.assertEqual(report['status'], 'exported_noop')
                self.assertTrue(report['recovery_complete'])
                self.assertEqual((path_value(d) / 'x.lua.deobf.txt').read_text(), banner)

    def test_comments_are_not_newline_repaired(self):
        with tempfile.TemporaryDirectory() as d:
            report = export_noop('x.lua', b'-- header print("not executed")', d)
            self.assertEqual(report['input_kind'], 'comment_only')
            self.assertNotIn('print(', (path_value(d) / 'x.lua.deobf.txt').read_text())

    def test_executable_and_invalid_inputs_not_accepted(self):
        for raw in (b'print("x")', b'-- comment\nprint("x")', b'return', b'do end', b'--[[unclosed', b'local =', b'\xff'):
            with self.subTest(raw=raw), tempfile.TemporaryDirectory() as d:
                self.assertIsNone(export_noop('x.lua', raw, d))
                self.assertEqual(list(path_value(d).iterdir()), [])

    def test_failed_cleanup_cannot_be_laundered_into_empty_success(self):
        with self.assertRaisesRegex(valueerror, 'no recovered executable'):
            render('-- comment only')

    def test_raw_input_analysis_short_circuits_vm(self):
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            p = root / 'x.lua'
            p.write_text('-- only comment')
            with patch('moonveil.core.object_model', side_effect=assertionerror('VM must not run')):
                report = analyze(p, root / 'result')
            self.assertEqual(report['status'], 'no_executable_input')
            self.assertFalse(report['vm_devirtualized'])
            self.assertTrue(report['recovery_complete'])
            self.assertEqual(len(list((root / 'result').iterdir())), 2)

    def test_cli_counts_noop_separately(self):
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            p = root / 'x.lua'
            p.write_text('-- only comment')
            with patch('sys.argv', ['moonveil', str(p), '-o', str(root / 'result'), '--require-full']):
                code = main()
            result = json.loads((root / 'result/summary.json').read_text())
            self.assertEqual(code, 0)
            self.assertEqual(result['source_exports'], 0)
            self.assertEqual(result['verified_noops'], 1)
            self.assertEqual(result['handled_inputs'], 1)
            self.assertTrue(result['all_inputs_fully_recovered'])
if __name__ == '__main__':
    unittest.main()
