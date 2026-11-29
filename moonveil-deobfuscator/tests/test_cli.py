from builtins import OSError as oserror
import contextlib
import io
import json
from pathlib import Path as path_value
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from moonveil.__main__ import main
from moonveil.exportsource import banner


class clitests(unittest.TestCase):
    def runcli(self, *args):
        return subprocess.run([sys.executable, '-m', 'moonveil', *map(str, args)], cwd=path_value(__file__).resolve().parents[1], capture_output=True, text=True, timeout=20)

    def fakeworker(self, cmd, **kwargs):
        source = path_value(cmd[3])
        output = path_value(cmd[cmd.index('-o') + 1])
        (output / (source.name + '.deobf.txt')).write_text(banner + "print('ok')\n")
        report = {'status': 'partial', 'recovery_complete': False, 'deobfuscated_output': {'status': 'exported_candidate'}}
        return subprocess.CompletedProcess(cmd, 0, json.dumps(report), '')

    def test_full_recovery_gate_rejects_incomplete_without_files(self):
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            source = root / 'input.lua'
            source.write_text('return 1')
            result = self.runcli(source, '--require-full')
            self.assertEqual(result.returncode, 3, result.stderr)
            self.assertIn('gate FAILED', result.stdout)
            self.assertEqual(list(root.iterdir()), [source])

    def test_default_writes_only_deobfuscated_file(self):
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            source = root / 'input.lua'
            source.write_text('-- empty')
            result = self.runcli(source)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual({p.name for p in root.iterdir()}, {'input.lua', 'input.lua.deobf.txt'})
            self.assertEqual((root / 'input.lua.deobf.txt').read_text(), banner)

    def test_explicit_file_path(self):
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            source = root / 'input.lua'
            source.write_text('-- empty')
            target = root / 'custom.txt'
            result = self.runcli(source, '-o', target)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual({p.name for p in root.iterdir()}, {'input.lua', 'custom.txt'})

    def test_extensionless_output_is_file_not_folder(self):
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            source = root / 'input.lua'
            source.write_text('-- empty')
            target = root / 'result'
            result = self.runcli(source, '-o', target)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(target.is_file())

    def test_existing_output_directory_has_flat_file(self):
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            source = root / 'input.lua'
            source.write_text('-- empty')
            target = root / 'existing'
            target.mkdir()
            result = self.runcli(source, '-o', target)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual({p.name for p in target.iterdir()}, {'input.lua.deobf.txt'})

    def test_missing_parent_is_not_created(self):
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            source = root / 'input.lua'
            source.write_text('-- empty')
            result = self.runcli(source, '-o', root / 'missing' / 'result.txt')
            self.assertEqual(result.returncode, 2)
            self.assertFalse((root / 'missing').exists())

    def test_batch_default_writes_beside_each_input(self):
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            nested = root / 'nested'
            nested.mkdir()
            (root / 'a.lua').write_text('-- empty')
            (nested / 'a.lua').write_text('-- empty')
            result = self.runcli(root, '--workers', 2)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual({str(p.relative_to(root)) for p in root.rglob('*') if p.is_file()}, {'a.lua', 'a.lua.deobf.txt', 'nested/a.lua', 'nested/a.lua.deobf.txt'})
            self.assertEqual([p for p in root.rglob('*') if p.is_dir()], [nested])

    def test_batch_explicit_directory_is_flat(self):
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            inputs = root / 'inputs'
            inputs.mkdir()
            (inputs / 'a.lua').write_text('-- empty')
            (inputs / 'b.lua').write_text('-- empty')
            outputs = root / 'outputs'
            outputs.mkdir()
            result = self.runcli(inputs, '-o', outputs, '--workers', 2)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual({p.name for p in outputs.iterdir()}, {'a.lua.deobf.txt', 'b.lua.deobf.txt'})

    def test_batch_missing_output_directory_refuses(self):
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            inputs = root / 'inputs'
            inputs.mkdir()
            (inputs / 'a.lua').write_text('-- empty')
            result = self.runcli(inputs, '-o', root / 'missing')
            self.assertEqual(result.returncode, 2)
            self.assertFalse((root / 'missing').exists())

    def test_batch_duplicate_basenames_refuse_before_writing(self):
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            for name in ('a', 'b'):
                folder = root / name
                folder.mkdir()
                (folder / 'same.lua').write_text('-- empty')
            outputs = root / 'outputs'
            outputs.mkdir()
            result = self.runcli(root, '-o', outputs)
            self.assertEqual(result.returncode, 2)
            self.assertIn('collide', result.stderr)
            self.assertEqual(list(outputs.iterdir()), [])

    def test_input_overwrite_refuses(self):
        with tempfile.TemporaryDirectory() as d:
            source = path_value(d) / 'input.lua'
            source.write_text('-- original')
            result = self.runcli(source, '-o', source)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(source.read_text(), '-- original')

    def test_failed_recovery_preserves_existing_output(self):
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            source = root / 'input.lua'
            source.write_text('return 1')
            target = root / 'previous.txt'
            target.write_text('previous result')
            result = self.runcli(source, '-o', target)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(target.read_text(), 'previous result')
            self.assertEqual({p.name for p in root.iterdir()}, {'input.lua', 'previous.txt'})

    def test_parse_failure_creates_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            source = root / 'input.lua'
            source.write_text('local = broken')
            result = self.runcli(source)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(list(root.iterdir()), [source])

    def test_no_inputs_creates_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            result = self.runcli(root)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(list(root.iterdir()), [])

    def test_partial_candidate_writes_even_when_full_gate_fails(self):
        with tempfile.TemporaryDirectory() as d:
            source = path_value(d) / 'input.lua'
            source.write_text('return 1')
            with patch('sys.argv', ['moonveil', str(source), '--require-full']), patch('moonveil.__main__.subprocess.run', side_effect=self.fakeworker), contextlib.redirect_stdout(io.StringIO()):
                code = main()
            self.assertEqual(code, 3)
            self.assertEqual(source.with_name('input.lua.deobf.txt').read_text(), banner + "print('ok')\n")

    def test_timeout_cleans_temporary_workspace(self):
        paths = []
        def timedout(cmd, **kwargs):
            paths.append(path_value(cmd[cmd.index('-o') + 1]))
            raise subprocess.TimeoutExpired(cmd, 1)
        with tempfile.TemporaryDirectory() as d:
            source = path_value(d) / 'input.lua'
            source.write_text('return 1')
            with patch('sys.argv', ['moonveil', str(source)]), patch('moonveil.__main__.subprocess.run', side_effect=timedout), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(), 2)
            self.assertTrue(paths)
            self.assertTrue(all(not path.exists() for path in paths))
            self.assertEqual(list(path_value(d).iterdir()), [source])

    def test_atomic_publish_failure_preserves_existing_file(self):
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            source = root / 'input.lua'
            source.write_text('return 1')
            target = root / 'input.lua.deobf.txt'
            target.write_text('previous result')
            with patch('sys.argv', ['moonveil', str(source)]), patch('moonveil.__main__.subprocess.run', side_effect=self.fakeworker), patch('moonveil.__main__.os.replace', side_effect=oserror('disk unavailable')), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(), 2)
            self.assertEqual(target.read_text(), 'previous result')
            self.assertEqual({p.name for p in root.iterdir()}, {'input.lua', 'input.lua.deobf.txt'})

    def test_worker_failure_creates_nothing(self):
        def failed(cmd, **kwargs):
            return subprocess.CompletedProcess(cmd, 1, '', 'worker failed')
        with tempfile.TemporaryDirectory() as d:
            source = path_value(d) / 'input.lua'
            source.write_text('return 1')
            with patch('sys.argv', ['moonveil', str(source)]), patch('moonveil.__main__.subprocess.run', side_effect=failed), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(), 2)
            self.assertEqual(list(path_value(d).iterdir()), [source])


if __name__ == '__main__':
    unittest.main()
