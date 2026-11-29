from builtins import Exception as exception, ValueError as valueerror
import json, tempfile, unittest
from pathlib import Path as path_value
from unittest.mock import patch
from moonveil.exportsource import banner, render, filename, export_recovered, check_source, validate_locals
from moonveil.pretty import block
from moonveil.sourcecleanup import walk
from moonveil.vendor.moonveil_vm.lparse import parse
from moonveil.vendor.moonveil_vm.luai import scope_type, returnex
from moonveil.vendor.moonveil_vm.strdec import lua
from moonveil.luatext import decode
from moonveil.vm import bounded_interpreter

def evaluate(source):

    def norm(n):
        if isinstance(n, tuple):
            if n and n[0] == 'str':
                return ('str', lua(decode(n[1])))
            return tuple((norm(x) for x in n))
        if isinstance(n, list):
            return [norm(x) for x in n]
        return n
    it, _ = bounded_interpreter(steps=200000)
    events = []

    def record(*args):
        events.append(args)
        return []
    it.g_value.set(b'print', record)
    try:
        it.block(norm(parse(source)), scope_type())
        ret = []
    except returnex as r:
        ret = r.v
    return (ret, events)

class exporttests(unittest.TestCase):

    def test_filename_keeps_original_extension(self):
        self.assertEqual(filename('sample.lua'), 'sample.lua.deobf.txt')

    def test_filename_rejects_paths(self):
        for n in ('../a.lua', 'a/b.lua', 'a\\b.lua', '.', '..', ''):
            with self.subTest(name=n), self.assertRaises(valueerror):
                filename(n)

    def test_exact_banner_and_no_other_comments(self):
        out, r = render('-- old header\n--[[old block]]\nlocal old=2; -- inline\nprint(old)')
        self.assertTrue(out.startswith(banner))
        self.assertNotIn('old header', out)
        self.assertNotIn('inline', out)
        self.assertIn('https://youtube.com/@axos0022', out)
        self.assertIn('https://discord.gg/Sps39CydcZ', out)
        check_source(out)
        self.assertFalse(r['recovery_complete'])

    def test_comment_looking_string_is_not_destroyed(self):
        src = 'print("-- not a comment", "--[[ literal ]]")'
        out, _ = render(src)
        self.assertEqual(evaluate(src), evaluate(out))
        check_source(out)

    def test_local_function_variable_and_parameter_style(self):
        src = 'local capturedValue=2; local function BigFunction(snake_parameter) return capturedValue+snake_parameter end; return BigFunction(4)'
        out, _ = render(src)
        validate_locals(parse(out))
        self.assertNotIn('capturedValue', out)
        self.assertNotIn('BigFunction', out)
        self.assertNotIn('snake_parameter', out)
        self.assertEqual(evaluate(src), evaluate(out))

    def test_globals_and_api_fields_preserved(self):
        out, _ = render('local playerObject=game:GetService("Players").LocalPlayer; return playerObject')
        self.assertIn('GetService', out)
        self.assertIn('LocalPlayer', out)
        self.assertNotIn('playerObject', out)

    def test_utf8_bytes_preserved(self):
        src = 'print("B\\197\\130\\196\\133d po\\197\\130\\196\\133czenia")'
        out, _ = render(src)
        self.assertIn('Błąd połączenia', out)
        self.assertEqual(evaluate(src), evaluate(out))

    def test_binary_stage_not_mislabeled_as_source(self):
        with self.assertRaisesRegex(valueerror, 'large opaque'):
            render('return ' + lua(b'\xff' * 600))

    def test_unresolved_capture_not_exported(self):
        with self.assertRaisesRegex(valueerror, 'unresolved VM'):
            render('return u0(u1)')

    def test_unknown_vm_frame_not_exported(self):
        with self.assertRaisesRegex(valueerror, 'unresolved VM'):
            render('return R[1]')

    def test_intermediate_not_exported(self):
        with self.assertRaisesRegex(valueerror, 'analysis intermediate'):
            render('-- ANALYSIS INTERMEDIATE\nreturn 1')

    def test_empty_candidate_rejected(self):
        with self.assertRaisesRegex(valueerror, 'no recovered'):
            render('-- only comments')

    def test_unsupported_unstructured_source_rejected(self):
        with self.assertRaises(exception):
            render('::x:: goto x')

    def test_deepest_readable_candidate_preferred(self):
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            a = root / 'analysis'
            a.mkdir()
            out = root / 'exports'
            (a / 'vm-candidate.lua').write_text('return u0("encoded")')
            (a / 'inner-candidate.lua').write_text('-- warning\nprint("clean")')
            r = export_recovered('x.lua', a, out)
            self.assertEqual(r['selected_candidate'], 'inner-candidate.lua')
            self.assertEqual(len(list(out.glob('*.deobf.txt'))), 1)
            self.assertIn('warning', str(r['original_candidate_headers']))
            self.assertNotIn('warning', (out / r['filename']).read_text())

    def test_bad_preferred_candidate_can_fall_back(self):
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            (root / 'v2-cfg-candidate.lua').write_text('return u0')
            (root / 'v2-candidate.lua').write_text('print("ok")')
            r = export_recovered('x.lua', root, root)
            self.assertEqual(r['selected_candidate'], 'v2-candidate.lua')
            self.assertEqual(len(r['rejected_candidates']), 1)

    def test_differing_key_hypotheses_not_silently_selected(self):
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            (root / 'v2-keyed-1-candidate.lua').write_text('print("a")')
            (root / 'v2-keyed-2-candidate.lua').write_text('print("b")')
            r = export_recovered('x.lua', root, root)
            self.assertEqual(r['status'], 'not_exported')
            self.assertFalse((root / 'x.lua.deobf.txt').exists())

    def test_missing_recovery_has_no_fake_script(self):
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            (root / 'normalized.lua').write_text('print("still a VM")')
            r = export_recovered('x.lua', root, root)
            self.assertEqual(r['status'], 'not_exported')
            self.assertFalse(list(root.glob('*.deobf.txt')))

    def test_stale_export_removed_on_failure(self):
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            (root / 'x.lua.deobf.txt').write_text('old success')
            (root / 'x.lua.deobf.txt.tmp').write_text('partial')
            export_recovered('x.lua', root, root)
            self.assertFalse((root / 'x.lua.deobf.txt').exists())
            self.assertFalse((root / 'x.lua.deobf.txt.tmp').exists())

    def test_core_default_has_only_export_and_report(self):
        from moonveil.core import analyze

        def fake(src, out):
            (path_value(out) / 'v2-candidate.lua').write_text('-- internal warning\nprint("ok")')
            return {'artifacts': ['v2-candidate.lua'], 'status': 'straightline_candidate'}
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            inp = root / 'sample.lua'
            inp.write_text('-- MoonVeil 2.0.26\nreturn 1')
            out = root / 'out'
            with patch('moonveil.v2.recover', fake):
                r = analyze(inp, out)
            self.assertEqual({p.name for p in out.iterdir()}, {'sample.lua.deobf.txt', 'report.json'})
            self.assertEqual(r['artifacts'], ['sample.lua.deobf.txt'])
            self.assertFalse(r['analysis_retained'])
            self.assertFalse(r['recovery_complete'])
            check_source((out / 'sample.lua.deobf.txt').read_text())

    def test_core_keep_analysis_is_explicit(self):
        from moonveil.core import analyze

        def fake(src, out):
            (path_value(out) / 'v2-candidate.lua').write_text('print("ok")')
            return {'artifacts': ['v2-candidate.lua'], 'status': 'straightline_candidate'}
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            inp = root / 'sample.lua'
            inp.write_text('-- MoonVeil 2.0.26\nreturn 1')
            out = root / 'out'
            with patch('moonveil.v2.recover', fake):
                r = analyze(inp, out, keep_analysis=True)
            self.assertTrue((out / 'normalized.lua').exists())
            self.assertTrue((out / 'v2-candidate.lua').exists())
            self.assertTrue((out / 'sample.lua.deobf.txt').exists())

    def test_core_parse_failure_removes_stale_named_export(self):
        from moonveil.core import analyze
        with tempfile.TemporaryDirectory() as d:
            root = path_value(d)
            inp = root / 'x.lua'
            inp.write_text('local = broken')
            out = root / 'out'
            out.mkdir()
            (out / 'x.lua.deobf.txt').write_text('stale')
            r = analyze(inp, out)
            self.assertFalse((out / 'x.lua.deobf.txt').exists())
            self.assertEqual(r['deobfuscated_output']['status'], 'not_exported')

    def test_nested_functions_and_table_callbacks_indented(self):
        src = 'local t={Callback=function(x) if x then print(x) end end}; t.Callback(3)'
        out, _ = render(src)
        self.assertIn('    if p1 then\n      print(p1)\n    end', out)
        self.assertEqual(evaluate(src), evaluate(out))

    def test_method_receiver_evaluated_once(self):
        src = 'local n=0; local function get() n=n+1; return {f=function(self,x) return x end} end; local v=get():f(4); return n,v'
        out, _ = render(src)
        self.assertEqual(evaluate(src), evaluate(out))

    def test_multiple_return_parentheses_preserved(self):
        src = 'local function g() return 2,3 end; return (g())'
        out, _ = render(src)
        self.assertEqual(evaluate(src), evaluate(out))

    def test_statement_boundary_before_iife(self):
        src = 'print("a"); (function() print("b") end)()'
        out, _ = render(src)
        self.assertEqual(evaluate(src), evaluate(out))
        self.assertIn(';(', out)

    def test_right_associative_power_and_concatenation(self):
        src = 'local function f(a,b,c) return a^b^c,(a^b)^c end; return f(2,3,2)'
        out, _ = render(src)
        self.assertEqual(evaluate(src), evaluate(out))

    def test_keyword_field_is_bracketed(self):
        src = 'local t={};t["end"]=3;return t["end"]'
        out, _ = render(src)
        self.assertNotIn('.end', out)
        self.assertEqual(evaluate(src), evaluate(out))

    def test_comment_guard_rejects_extra_comment(self):
        with self.assertRaises(valueerror):
            check_source(banner + '-- forbidden\nprint(1)\n')
