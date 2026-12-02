import json
import os
import tempfile
import unittest
from pathlib import Path as path_value
from moonveil import syntax as ast
from moonveil.core import analyze, walk
from moonveil import luaast as n_value
root_value = os.environ.get('MOONVEIL_SAMPLES')

@unittest.skipUnless(root_value, 'set MOONVEIL_SAMPLES to run public-sample integration tests')
class sampletests(unittest.TestCase):

    def test_2026_entry_candidate(self):
        p = path_value(root_value) / '2.0.26' / 'b53930425f3c8bab.lua'
        if not p.is_file():
            self.skipTest('optional fixture is not in the retained sample set')
        with tempfile.TemporaryDirectory() as d:
            out = path_value(d)
            report = analyze(p, out, keep_analysis=True)
            self.assertEqual(report['sha256'], '024e0deccd2ab8426867f3d6410ea9f5940b6858c4e30696ba3be665ded80e9f')
            self.assertEqual(report['status'], 'entry_candidate')
            self.assertEqual(report['decoder_failures'], {})
            source = (out / 'recovered-candidate.lua').read_text()
            parsed = ast.parse(source)
            strings = [n.s for n in walk(parsed) if isinstance(n, n_value.string)]
            self.assertEqual(list(dict.fromkeys(strings)), [b'hi this is CFF with full settings', b'~ brought to you by discord.gg/25ms ~'])
            self.assertEqual(report['source_cleanup']['recovered-candidate.lua']['status'], 'cleaned')
            self.assertNotIn('repeat', source)
            self.assertNotIn('b.', source)
            self.assertFalse(report['original_source_recovered'])
            ast.parse((out / 'normalized.lua').read_text())
            dumped = json.loads((out / 'strings.json').read_text())
            self.assertEqual(len(dumped), 6)
