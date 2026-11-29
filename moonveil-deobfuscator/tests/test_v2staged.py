import tempfile, unittest
from unittest.mock import patch
from types import SimpleNamespace as simplenamespace
from moonveil import v2staged as staged
from moonveil.vm import vmlimit
from moonveil.v2cfg import needchoice

class stagebudgettests(unittest.TestCase):

    def run_capture(self, choice=False, max_attempts=20):
        counter = {'remaining': 1}
        seen = []

        class fakestepper:

            def __init__(self, *args, **kwargs):
                self.register_reads = {3}
                self.closures = []
                self.operation_limit = 250000

            def run(self, pc, initial_registers=None):
                if initial_registers is None:
                    counter['remaining'] -= 100
                    raise vmlimit('probe stopped')
                seen.append(initial_registers[3])
                if choice:
                    raise needchoice('unknown application condition')
                counter['remaining'] = -1
                raise vmlimit('deserializer step limit')
        cfg = {'prototypes': [{'id': 0, 'instructions': [{'pc': 4, 'blocked_by': 'limit'}, {'pc': 5, 'flow': {}}]}]}
        keys = {'keys': [(b'a' * 16).hex(), (b'b' * 48).hex()], 'incomplete': True}
        with tempfile.TemporaryDirectory() as d, patch.object(staged, 'stepper_type', fakestepper), patch.object(staged, 'snapshot', return_value={}), patch.object(staged, 'literal_returns', return_value=keys):
            result = staged.capture(None, simplenamespace(body=[]), [], cfg, d, counter, max_attempts=max_attempts)
        return (result, seen)

    def test_retry_budgets_are_strict_and_separate(self):
        result, seen = self.run_capture()
        self.assertEqual(result['short_attempt_steps'], 4000000)
        self.assertEqual(result['extended_attempt_steps'], staged.extended_total)
        self.assertEqual(result['key_attempt_steps'], 4000000 + staged.extended_total)
        self.assertLessEqual(result['key_attempt_steps'], result['key_attempt_budget'])
        self.assertEqual(result['probe_steps'], 100)
        self.assertEqual(result['child_cfg_steps'], 0)
        self.assertEqual(seen[-1], b'b' * 48)
        self.assertEqual(result['attempts'][-1]['tier'], 'extended')

    def test_symbolic_constructor_choice_is_not_assumed_or_retried(self):
        result, seen = self.run_capture(choice=True)
        self.assertEqual(len(seen), 2)
        self.assertEqual(result['extended_attempt_steps'], 0)
        self.assertTrue(all((a['status'] == 'blocked' for a in result['attempts'])))
        self.assertFalse(result['images'])

    def test_max_attempts_includes_retries(self):
        result, seen = self.run_capture(max_attempts=1)
        self.assertEqual(len(seen), 1)
        self.assertEqual(result['extended_attempt_steps'], 0)
        self.assertTrue(result['attempt_limit_reached'])
