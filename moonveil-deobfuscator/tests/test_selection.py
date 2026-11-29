from builtins import ValueError as valueerror
import hashlib
import importlib.util
import json
from pathlib import Path as path_value
import tempfile
import unittest
spec = importlib.util.spec_from_file_location('selection', path_value(__file__).resolve().parents[1] / 'scripts' / 'select_validation.py')
selection = importlib.util.module_from_spec(spec)
spec.loader.exec_module(selection)

class selectiontests(unittest.TestCase):

    def test_two_distinct_per_version_and_shortfall(self):
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d) / 'source'
            root.mkdir()
            v1 = root / 'v1'
            v1.mkdir()
            v2 = root / 'v2'
            v2.mkdir()
            (v1 / 'a.lua').write_text('one')
            (v1 / 'b.lua').write_text('two')
            (v1 / 'c.lua').write_text('three')
            (v2 / 'a.lua').write_text('one')
            dest = path_value(d) / 'selected'
            m = selection.select(root, dest)
            self.assertEqual(len(m['files']), 3)
            self.assertEqual(m['versions']['v1']['selected'], 2)
            self.assertEqual(m['versions']['v2']['shortfall'], 1)
            for row in m['files']:
                self.assertEqual(hashlib.sha256((dest / row['path']).read_bytes()).hexdigest(), row['sha256'])
            self.assertEqual(json.loads((dest / 'selection.json').read_text()), m)

    def test_duplicates_not_substituted_for_second_sample(self):
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d) / 'source'
            (root / 'version').mkdir(parents=True)
            (root / 'version' / 'a.lua').write_text('same')
            (root / 'version' / 'b.lua').write_text('same')
            m = selection.select(root, path_value(d) / 'selected')
            self.assertEqual(m['versions']['version']['distinct_contents'], 1)
            self.assertEqual(m['versions']['version']['shortfall'], 1)

    def test_existing_destination_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(valueerror):
                selection.select(d, d)
if __name__ == '__main__':
    unittest.main()
