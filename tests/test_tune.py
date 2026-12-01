"""Round 6: live tuning of the mic gate (VAD) and the wake word's threshold. The rider's method: turn the VAD up until it
starts missing him, the wake word's sensitivity up until false wakes appear, then back each off a step. So both change
in small steps mid-ride with no code change and no gateway restart: ``tools/ride_tune.py`` writes ``tune.json`` beside
the logs; the core notices it, pushes {t:'tune'} to the page, logs a ``tune`` event, and the page answers {t:'tuned'}."""
import asyncio
import json
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from harness import Phone, read_jsonl, start_core, stop_core, tmpdir  # noqa: E402

TOOL = os.path.join(os.path.dirname(HERE), 'tools', 'ride_tune.py')


class Live(unittest.IsolatedAsyncioTestCase):
    pre = None

    async def asyncSetUp(self):
        self._tmp = tmpdir()
        self.tmp = self._tmp.name
        if self.pre is not None:
            self.write(self.pre)
        self.srv, self.core, _ = await start_core(self.tmp, tune_poll_s=0.05)
        self.base = str(self.srv.make_url('')).rstrip('/')
        self.phone = await Phone(self.base).connect()

    async def asyncTearDown(self):
        await self.phone.close()
        await stop_core(self.srv, self.core)
        self._tmp.cleanup()

    def write(self, d):
        path = os.path.join(self.tmp, 'tune.json')
        with open(path + '.tmp', 'w') as f:
            json.dump(d, f)
        os.replace(path + '.tmp', path)
        st = os.stat(path)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 10_000_000))   # a new mtime even inside one tick

    def log(self, event):
        return [r for r in read_jsonl(os.path.join(self.tmp, 'logs', 'turns.jsonl')) if r.get('event') == event]

    def state(self):
        with open(os.path.join(self.tmp, 'tune_state.json')) as f:
            return json.load(f)


class Push(Live):
    async def test_a_change_is_pushed_logged_and_used_in_the_next_hello(self):
        self.assertEqual(self.phone.hello['cfg']['vad']['base_db'], -38.0)
        self.write({'mic_base_db': -35, 'wake_threshold': 0.2})
        m = await self.phone.wait({'t': 'tune'})
        self.assertEqual((m['vad'], m['wake']), ({'base_db': -35.0, 'cap_db': -22.0}, {'threshold': 0.2}))   # the ceiling moves too
        (ev,) = self.log('tune')
        self.assertEqual(ev['changes'], {'mic_base_db': [-38.0, -35.0], 'wake_threshold': [0.25, 0.2]})
        # R8: vad_floor_db is a third tunable value (unchanged here, so at its config value 0)
        self.assertEqual(self.state()['effective'], {'mic_base_db': -35.0, 'wake_threshold': 0.2, 'vad_floor_db': 0.0})
        self.assertEqual(self.state()['config'], {'mic_base_db': -38.0, 'wake_threshold': 0.25, 'vad_floor_db': 0.0})
        await self.phone.send({'t': 'tuned', 'ok': True, 'vad_base_db': -35, 'wake_threshold': 0.2})
        for _ in range(100):
            if self.log('tuned'):
                break
            await asyncio.sleep(0.02)
        (t,) = self.log('tuned')
        self.assertEqual((t['ok'], t['vad_base_db'], t['wake_threshold']), (True, -35, 0.2))
        p2 = await Phone(self.base).connect()
        try:
            self.assertEqual((p2.hello['cfg']['vad']['base_db'], p2.hello['cfg']['wake']['threshold']), (-35.0, 0.2))
        finally:
            await p2.close()

    async def test_only_what_changed_is_sent_and_junk_is_clamped_or_ignored(self):
        self.write({'mic_base_db': 5})
        m = dict(await self.phone.wait({'t': 'tune'}))
        m.pop('epoch', None)
        self.assertEqual(m, {'t': 'tune', 'vad': {'base_db': -5.0, 'cap_db': -3.0}})   # clamped, wake unchanged
        self.write({'mic_base_db': 'junk', 'wake_threshold': 0.2})
        await asyncio.sleep(0.3)
        self.assertEqual(self.core.cfg['vad_base_db'], -38.0)               # junk: back to the config value
        self.assertEqual(self.core.cfg['wake_threshold'], 0.2)

    async def test_removing_the_file_goes_back_to_the_config(self):
        self.write({'mic_base_db': -32})
        await self.phone.wait({'t': 'tune'})
        os.remove(os.path.join(self.tmp, 'tune.json'))
        for _ in range(100):
            if self.core.cfg['vad_base_db'] == -38.0:
                break
            await asyncio.sleep(0.02)
        self.assertEqual(self.core.cfg['vad_base_db'], -38.0)
        self.assertEqual(self.log('tune')[-1]['changes'], {'mic_base_db': [-32.0, -38.0]})
        self.assertEqual(self.core.cfg['vad_cap_db'], -25.0)


class AtStart(Live):
    pre = {'mic_base_db': -33}

    async def test_a_tune_file_from_before_the_restart_applies(self):
        self.assertEqual(self.phone.hello['cfg']['vad']['base_db'], -33.0)
        self.assertEqual(self.phone.hello['cfg']['vad']['cap_db'], -20.0)     # the ceiling keeps its distance
        self.assertEqual(self.state()['effective']['mic_base_db'], -33.0)


class Tool(unittest.TestCase):
    """tools/ride_tune.py: the steps the rider asks for by voice. Up = stricter VAD (+3 dB), more sensitive wake (-0.05)."""

    def setUp(self):
        self._tmp = tmpdir()
        self.dir = self._tmp.name
        with open(os.path.join(self.dir, 'tune_state.json'), 'w') as f:
            json.dump({'config': {'mic_base_db': -38.0, 'wake_threshold': 0.25},
                       'effective': {'mic_base_db': -38.0, 'wake_threshold': 0.25}}, f)

    def tearDown(self):
        self._tmp.cleanup()

    def run_tool(self, *args):
        r = subprocess.run([sys.executable, TOOL, '--dir', self.dir, *args], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def tune(self):
        with open(os.path.join(self.dir, 'tune.json')) as f:
            return json.load(f)

    def test_steps(self):
        out = self.run_tool('vad', 'up')
        self.assertEqual(self.tune(), {'mic_base_db': -35.0})
        self.assertIn('-38', out)
        self.assertIn('-35', out)
        self.run_tool('vad', 'up')
        self.assertEqual(self.tune()['mic_base_db'], -32.0)
        self.run_tool('vad', 'down')
        self.assertEqual(self.tune()['mic_base_db'], -35.0)
        self.run_tool('wake', 'up')
        self.assertEqual(self.tune(), {'mic_base_db': -35.0, 'wake_threshold': 0.2})
        self.run_tool('wake', 'down')
        self.assertEqual(self.tune()['wake_threshold'], 0.25)

    def test_the_step_starts_from_the_last_written_value_not_the_stale_state(self):
        self.run_tool('vad', 'up')
        self.run_tool('vad', 'up')                       # the core may not have rewritten tune_state.json yet
        self.assertEqual(self.tune()['mic_base_db'], -32.0)

    def test_limits_set_show_and_reset(self):
        self.run_tool('vad', 'set', '-15')
        self.assertEqual(self.tune()['mic_base_db'], -15.0)
        self.run_tool('vad', 'set', '-6')
        self.run_tool('vad', 'up')
        self.assertEqual(self.tune()['mic_base_db'], -5.0)
        self.run_tool('wake', 'set', '0.07')
        self.run_tool('wake', 'up')
        self.assertEqual(self.tune()['wake_threshold'], 0.05)
        self.assertIn('mic_base_db', self.run_tool('show'))
        self.run_tool('reset')
        self.assertFalse(os.path.exists(os.path.join(self.dir, 'tune.json')))

    def test_bad_arguments_fail(self):
        r = subprocess.run([sys.executable, TOOL, '--dir', self.dir, 'vad', 'sideways'], capture_output=True, text=True,
                           timeout=30)
        self.assertNotEqual(r.returncode, 0)


if __name__ == '__main__':
    unittest.main()
