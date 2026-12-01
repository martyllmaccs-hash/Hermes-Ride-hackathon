"""R8: the adaptive VAD (A1) and the per-second mic levels in the ride log (A0).

A1: one setting, ``vad_floor_db``. 0 (the default) keeps the speed formula min(base + k*speed, cap). 3 to 20 makes the
phone's loud threshold max(base, noise floor + vad_floor_db): the floor follows the wind, so a rider whose voice the
phone pins near the same level at every speed is still heard at 40-70 km/h. Live-tunable like the VAD (``ride_tune.py
floor up|down|set|off``). A0: the page adds ``mic`` (p20/p50/p90 dB, threshold, floor, longest loud run under the rule
in use and under the other rule, ms of zero audio) to each 1 Hz record, so wind-only stretches can be replayed offline
without keeping any audio."""
import asyncio
import json
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))
from harness import Phone, read_jsonl, start_core, stop_core, tmpdir  # noqa: E402
import ride_core  # noqa: E402
import ride_telemetry  # noqa: E402

TOOL = os.path.join(os.path.dirname(HERE), 'tools', 'ride_tune.py')


class Setting(unittest.TestCase):                 # the adapter's clamp is in test_adapter.test_vad_floor_setting
    def test_default_and_tune_key(self):
        self.assertEqual(ride_core.DEFAULTS['vad_floor_db'], 0.0)
        self.assertEqual(ride_core.TUNE_KEYS['vad_floor_db'], ('vad_floor_db', 0.0, 20.0))


class Live(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tmpdir()
        self.tmp = self._tmp.name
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
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 10_000_000))

    async def test_hello_carries_floor_db_and_a_tune_pushes_only_it(self):
        self.assertEqual(self.phone.hello['cfg']['vad']['floor_db'], 0.0)
        self.write({'vad_floor_db': 6})
        m = dict(await self.phone.wait({'t': 'tune'}))
        m.pop('epoch', None)
        self.assertEqual(m, {'t': 'tune', 'vad': {'floor_db': 6.0}})
        ev = [r for r in read_jsonl(os.path.join(self.tmp, 'logs', 'turns.jsonl')) if r.get('event') == 'tune']
        self.assertEqual(ev[-1]['changes'], {'vad_floor_db': [0.0, 6.0]})
        with open(os.path.join(self.tmp, 'tune_state.json')) as f:
            self.assertEqual(json.load(f)['effective']['vad_floor_db'], 6.0)
        await self.phone.send({'t': 'tuned', 'ok': True, 'vad_base_db': -38, 'vad_floor_db': 6, 'wake_threshold': 0.25})
        tuned = []
        for _ in range(100):
            tuned = [r for r in read_jsonl(os.path.join(self.tmp, 'logs', 'turns.jsonl')) if r.get('event') == 'tuned']
            if tuned:
                break
            await asyncio.sleep(0.02)
        self.assertEqual(tuned[-1]['vad_floor_db'], 6)
        p2 = await Phone(self.base).connect()
        try:
            self.assertEqual(p2.hello['cfg']['vad']['floor_db'], 6.0)
        finally:
            await p2.close()

    async def test_base_and_floor_together(self):
        self.write({'mic_base_db': -20, 'vad_floor_db': 30})
        m = await self.phone.wait({'t': 'tune'})
        self.assertEqual(m['vad'], {'base_db': -20.0, 'cap_db': -7.0, 'floor_db': 20.0})   # clamped to 20

    async def test_a_margin_under_3_is_off(self):
        self.write({'vad_floor_db': 6})
        await self.phone.wait({'t': 'tune'})
        self.write({'vad_floor_db': 2})
        for _ in range(100):
            if self.core.cfg['vad_floor_db'] == 0.0:
                break
            await asyncio.sleep(0.02)
        self.assertEqual(self.core.cfg['vad_floor_db'], 0.0)
        self.assertEqual(ride_core.floor_margin('nan'), 0.0)
        self.assertEqual(ride_core.floor_margin(None), 0.0)
        self.assertEqual(ride_core.floor_margin(25), 20.0)


class Tool(unittest.TestCase):
    def setUp(self):
        self._tmp = tmpdir()
        self.dir = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def run_tool(self, *args):
        r = subprocess.run([sys.executable, TOOL, '--dir', self.dir, *args], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def floor(self):
        with open(os.path.join(self.dir, 'tune.json')) as f:
            return json.load(f)['vad_floor_db']

    def test_floor_steps(self):
        self.run_tool('floor', 'up')
        self.assertEqual(self.floor(), 6.0)                 # off -> on at the starting margin
        self.run_tool('floor', 'up')
        self.assertEqual(self.floor(), 7.0)                 # up = stricter, 1 dB a step
        self.run_tool('floor', 'down')
        self.run_tool('floor', 'down')
        self.assertEqual(self.floor(), 5.0)
        self.run_tool('floor', 'set', '3')
        self.run_tool('floor', 'down')
        self.assertEqual(self.floor(), 0.0)                 # under 3 dB means off
        self.run_tool('floor', 'set', '40')
        self.assertEqual(self.floor(), 20.0)
        self.assertIn('off', self.run_tool('floor', 'set', '2'))
        self.assertEqual(self.floor(), 0.0)
        self.run_tool('floor', 'off')
        self.assertEqual(self.floor(), 0.0)
        self.assertIn('vad_floor_db', self.run_tool('show'))


class RideLog(unittest.TestCase):
    def test_mic_levels_are_kept_in_the_1hz_record(self):
        mic = {'p20': -20.1, 'p50': -15.2, 'p90': -8.3, 'thr': -9.0, 'floor': -20.1, 'run': 0, 'alt': 400, 'zero': 100}
        c = ride_telemetry.clean_record({'t': 1796017615955, 'spd': 60.0, 'mic': mic})
        self.assertEqual(c['mic'], mic)


if __name__ == '__main__':
    unittest.main()
