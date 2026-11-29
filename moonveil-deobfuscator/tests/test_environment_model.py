from builtins import Exception as exception
import copy, math, os, tempfile, unittest
from pathlib import Path as path_value
from moonveil.envmodel import environment_type, table
from moonveil.v2cfg import unsupported
from moonveil.v2model import xor_prefix, capture
from moonveil.vm import bounded_interpreter
from moonveil.v2helpers import install

class geometrymodeltests(unittest.TestCase):

    def setup_fn(self):
        self.m = environment_type()
        self.world = self.m.new(b'WorldModel')[0]

    def part(self, z=10, size=2):
        p = self.m.new(b'Part')[0]
        p.h.update({b'Anchored': True, b'CanCollide': False, b'Parent': self.world, b'CFrame': self.m.frame(0, 0, z)[0], b'Size': self.m.vector(size, size, size)[0]})
        return p

    def ray(self, parts, origin=(0, 0, 20), direction=(0, 0, -20)):
        included = table()
        for n, part in enumerate(parts, 1):
            included.set(n, part)
        return self.m.raycast(self.world, self.m.vector(*origin)[0], self.m.vector(*direction)[0], table(IncludeInstances=included))[0]

    def test_entry_face(self):
        self.assertEqual(self.ray([self.part()]).get(b'Position').get(b'Z'), 11)

    def test_nearest_filtered_hit(self):
        self.assertEqual(self.ray([self.part(5), self.part(12)]).get(b'Position').get(b'Z'), 13)

    def test_exclusion_filter(self):
        self.part(12)
        self.assertEqual(self.ray([self.part(5)]).get(b'Position').get(b'Z'), 6)

    def test_miss(self):
        self.assertIsNone(self.ray([self.part()], origin=(5, 0, 20)))

    def test_segment_not_infinite_ray(self):
        self.assertIsNone(self.ray([self.part()], direction=(0, 0, -1)))

    def test_reverse_direction(self):
        self.assertEqual(self.ray([self.part()], origin=(0, 0, 0), direction=(0, 0, 20)).get(b'Position').get(b'Z'), 9)

    def test_unanchored_rejected(self):
        p = self.part()
        p.set(b'Anchored', False)
        with self.assertRaises(unsupported):
            self.ray([p])

    def test_unmodeled_property_rejected(self):
        p = self.part()
        p.set(b'Shape', b'Ball')
        with self.assertRaises(unsupported):
            self.ray([p])

    def test_destroyed_world_rejected(self):
        p = self.part()
        self.m.destroy(self.world)
        with self.assertRaises(unsupported):
            self.ray([p])

    def test_rotated_frame_rejected(self):
        with self.assertRaises(unsupported):
            self.m.frame(0, 0, 0, 1)

    def test_nonfinite_coordinates_rejected(self):
        for v in (math.nan, math.inf, True):
            with self.assertRaises(unsupported):
                self.m.vector(v, 0, 0)

    def test_zero_extent_rejected(self):
        with self.assertRaises(unsupported):
            self.ray([self.part(size=0)])

    def test_unknown_class_service_rejected(self):
        with self.assertRaises(unsupported):
            self.m.new(b'Script')
        with self.assertRaises(unsupported):
            self.m.service(None, b'HttpService')

    def test_no_external_services(self):
        a = self.m.service(None, b'ReplicatedStorage')[0]
        b = self.m.service(None, b'ReplicatedStorage')[0]
        self.assertIs(a, b)
        self.assertEqual(a.h, {})
    locals()['setUp'] = setup_fn

class prefixhypothesistests(unittest.TestCase):

    def proto(self, parts=None):
        parts = parts or ['A' * 16, 'B' * 16, 'C' * 16]
        return {'instructions': [{'pc': 1, 'flow': {'kind': 'next', 'target': 2, 'statements': ['R[' + str(n) + '] = ' + repr(v) for n, v in enumerate(parts, 1)]}}, {'pc': 2, 'flow': {'kind': 'return', 'values': [], 'statements': ["local v = _ENV['debug']"]}}]}

    def test_xor_derived_not_embedded(self):
        self.assertEqual(xor_prefix(self.proto()), b'@' * 16)
        self.assertEqual(xor_prefix(self.proto(['D' * 16, 'E' * 16, 'F' * 16])), b'G' * 16)

    def test_mixed_width_rejected(self):
        self.assertIsNone(xor_prefix(self.proto(['A' * 16, 'B' * 32, 'C' * 16])))

    def test_two_or_four_parts_rejected(self):
        for n in (2, 4):
            self.assertIsNone(xor_prefix(self.proto(['A' * 16] * n)))

    def test_different_environment_boundary_rejected(self):
        p = self.proto()
        p['instructions'][1]['flow']['statements'] = ["local v = _ENV['game']"]
        self.assertIsNone(xor_prefix(p))

    def test_branching_prefix_rejected(self):
        p = self.proto()
        p['instructions'][0]['flow']['kind'] = 'branch'
        self.assertIsNone(xor_prefix(p))

    def test_loop_bounded(self):
        p = self.proto()
        p['instructions'][0]['flow']['target'] = 1
        self.assertIsNone(xor_prefix(p))

    def test_inapplicable_capture_no_state_change(self):
        it, c = bounded_interpreter()
        before = dict(it.g_value.h)
        remaining = c['remaining']
        with tempfile.TemporaryDirectory() as folder:
            result = capture(it, None, [], {'prototypes': []}, folder, c)
        self.assertEqual(result['status'], 'not_applicable')
        self.assertEqual(it.g_value.h, before)
        self.assertEqual(c['remaining'], remaining)

class gmatchadaptertests(unittest.TestCase):

    def setup_fn(self):
        self.it, _ = bounded_interpreter()
        install(self.it)

    def test_bytes_and_termination(self):
        f = self.it.g_value.get(b'string').get(b'gmatch')
        iterator = self.it.call(f, [b'a\x00\xff\n', b'.'])[0]
        self.assertEqual([self.it.call(iterator, []) for _ in range(6)], [[b'a'], [b'\x00'], [b'\xff'], [b'\n'], [None], [None]])

    def test_reject_other_patterns(self):
        f = self.it.g_value.get(b'string').get(b'gmatch')
        with self.assertRaises(exception):
            self.it.call(f, [b'a', b'%d+'])

    def test_independent_iterators(self):
        f = self.it.g_value.get(b'string').get(b'gmatch')
        a = self.it.call(f, [b'ab', b'.'])[0]
        b = self.it.call(f, [b'xy', b'.'])[0]
        self.assertEqual(self.it.call(a, []), [b'a'])
        self.assertEqual(self.it.call(b, []), [b'x'])
        self.assertEqual(self.it.call(a, []), [b'b'])
    locals()['setUp'] = setup_fn

class modelcaptureguardtests(unittest.TestCase):

    def exercise(self, mode):
        from unittest.mock import patch
        from types import SimpleNamespace as simplenamespace
        from moonveil.vendor.moonveil_vm.luai import luafunction, scope_type
        it, c = bounded_interpreter()
        oldglobals = dict(it.g_value.h)
        keycode = table()
        keycode.set(1, 11)
        scope = scope_type()
        scope.v['proto'] = keycode
        body = [('return', [])]
        keyfn = luafunction([], False, body, scope, it)
        scope2 = scope_type()
        scope2.v['keyfn'] = keyfn
        entry = luafunction([], False, body, scope2, it)
        callback = luafunction([], False, body, scope_type(), it)
        called = []

        def saved(fn, args):
            self.assertIsNot(fn, callback, 'protected application callback executed')
            if mode == 'global':
                it.index(it.g_value, b'HttpService')
            if mode == 'mutation':
                it.setindex(it.g_value.get(b'string'), b'byte', None)
            if mode == 'native':
                it.call(it.g_value.get(b'setmetatable'), [it.g_value.get(b'string'), table()])
            self.assertIsNot(fn, keyfn, 'key check callback executed')
            key = it.call(fn.sc.v['keyfn'], [])
            self.assertEqual(key, [b'@' * 16])
            flags = [it.call(oldglobals[b'pcall'], [callback])[0] for _ in range(4 if mode == 'domain' else 3)]
            if mode == 'none' or (mode == 'one' and flags != [True, False, False]):
                raise unsupported('invalid key')
            newcode = table()
            newcode.set(1, int(flags[0]) if mode == 'ambiguous' else 99)
            sc = scope_type()
            sc.v['proto'] = newcode
            return [luafunction([], False, body, sc, it)]
        it.call = saved
        originalmethods = {n: getattr(it, n) for n in ('call', 'index', 'setindex', 'getvar')}
        proto = prefixhypothesistests().proto()
        proto.update(id=1, total_instructions=1)
        cfg = {'prototypes': [{'id': 0}, proto], 'closure_bindings': [{'name': '0.closure_7_1', 'prototype': 1}], 'model_tokens': ['Raycast', 'IncludeInstances', 'WorldModel', 'ReplicatedStorage']}
        fake = simplenamespace(all_closures=[('closure_7_1', keyfn)], tree=lambda pc: None)

        def values(fn):
            return [fn.sc.v['proto']] if 'proto' in fn.sc.v else []
        with tempfile.TemporaryDirectory() as folder:
            with patch('moonveil.v2model.snapshot', return_value={'code': keycode}), patch('moonveil.v2model.stepper_type', return_value=fake), patch('moonveil.v2.capture_values', side_effect=values), patch('moonveil.v2.code_tables', side_effect=lambda value: [value]), patch('moonveil.v2model.recover_cfg', return_value={'decoded_instructions': 1, 'total_serialized_instructions': 1}), patch('moonveil.v2source.emit', return_value={'source': "print('ok')\n"}):
                result = capture(it, entry, [keycode], cfg, folder, c)
            files = [p.name for p in path_value(folder).iterdir()]
        self.assertEqual(it.g_value.h, oldglobals)
        self.assertEqual({n: getattr(it, n) for n in originalmethods}, originalmethods)
        self.assertFalse(result['payload_executed'])
        self.assertEqual(result['host_api_calls_executed'], 0)
        return (result, files)

    def test_one_image_exports_and_restores(self):
        result, files = self.exercise('one')
        self.assertEqual(result['status'], 'keyed_source_candidate', result)
        self.assertIn('v2-keyed-model-candidate.lua', files)

    def test_no_image_no_export(self):
        result, files = self.exercise('none')
        self.assertEqual(files, [])
        self.assertNotEqual(result['status'], 'keyed_source_candidate')

    def test_differing_images_no_export(self):
        result, files = self.exercise('ambiguous')
        self.assertEqual(files, [])
        self.assertIn('unique', result['blocked_by'])

    def test_excess_protected_calls_refuse(self):
        result, files = self.exercise('domain')
        self.assertEqual(files, [])
        self.assertTrue(all(('domain exhausted' in a['blocked_by'] for a in result['attempts'])))

    def test_unmodeled_global_refuses_and_restores(self):
        result, files = self.exercise('global')
        self.assertEqual(files, [])
        self.assertTrue(all(('unmodeled constructor global' in a['blocked_by'] for a in result['attempts'])))

    def test_library_mutation_refuses_and_restores(self):
        result, files = self.exercise('mutation')
        self.assertEqual(files, [])
        self.assertTrue(all(('mutates global/library' in a['blocked_by'] for a in result['attempts'])))

    def test_native_library_mutation_refuses_and_restores(self):
        result, files = self.exercise('native')
        self.assertEqual(files, [])
        self.assertTrue(all(('mutates global/library' in a['blocked_by'] for a in result['attempts'])))
