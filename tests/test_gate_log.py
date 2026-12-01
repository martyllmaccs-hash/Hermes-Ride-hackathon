"""Round 6c: a timeline of the mic gate for the rider's "falls asleep mid-sentence" reports. Every gate change and every
VAD edge the phone sends is written to ``logs/turns.jsonl`` as a ``gate_log`` event, so a sleep can be lined up with the
speech around it: how long since the last VAD-on, whether the VAD was on at that moment, how long the gate had been
awake, and (when the phone reports it) the mic level. A sleep with the VAD on, or just after it went off, is a cut."""
import asyncio
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from harness import Phone, read_jsonl, start_core, stop_core, tmpdir  # noqa: E402


class GateLog(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tmpdir()
        self.tmp = self._tmp.name
        self.srv, self.core, _ = await start_core(self.tmp)
        self.base = str(self.srv.make_url('')).rstrip('/')
        self.phone = await Phone(self.base).connect()

    async def asyncTearDown(self):
        await self.phone.close()
        await stop_core(self.srv, self.core)
        self._tmp.cleanup()

    def rows(self):
        return [r for r in read_jsonl(os.path.join(self.tmp, 'logs', 'turns.jsonl')) if r.get('event') == 'gate_log']

    async def settle(self, n):
        for _ in range(100):
            if len(self.rows()) >= n:
                return
            await asyncio.sleep(0.02)

    async def test_gate_changes_and_vad_edges_are_logged_in_order(self):
        await self.phone.send({'t': 'gate', 's': 'awake'})
        await self.phone.send({'t': 'vad', 's': 1})
        await self.phone.send({'t': 'vad', 's': 0})
        await self.phone.send({'t': 'gate', 's': 'sleep', 'db': -41.5})
        await self.settle(4)
        rows = self.rows()
        self.assertEqual([(r['kind'], r.get('to') or r.get('vad')) for r in rows],
                         [('gate', 'awake'), ('vad', 1), ('vad', 0), ('gate', 'sleep')])

    async def test_a_sleep_says_whether_speech_was_on_and_how_recent(self):
        await self.phone.send({'t': 'gate', 's': 'awake'})
        await self.phone.send({'t': 'vad', 's': 1})
        await self.phone.send({'t': 'gate', 's': 'sleep', 'db': -41.5})      # asleep while the VAD is on: a cut
        await self.settle(3)
        sleep = [r for r in self.rows() if r['kind'] == 'gate' and r['to'] == 'sleep'][0]
        self.assertEqual(sleep['from'], 'awake')
        self.assertTrue(sleep['vad_on'])
        self.assertEqual(sleep['db'], -41.5)
        self.assertGreaterEqual(sleep['awake_s'], 0)
        self.assertIsNotNone(sleep['since_vad_s'])

    async def test_a_quiet_sleep_is_not_a_cut(self):
        await self.phone.send({'t': 'gate', 's': 'awake'})
        await self.phone.send({'t': 'vad', 's': 1})
        await self.phone.send({'t': 'vad', 's': 0})
        await self.phone.send({'t': 'gate', 's': 'sleep'})
        await self.settle(4)
        sleep = [r for r in self.rows() if r['kind'] == 'gate' and r['to'] == 'sleep'][0]
        self.assertFalse(sleep['vad_on'])
        self.assertNotIn('db', sleep)                                          # the phone sent no level

    async def test_the_same_state_twice_and_junk_log_nothing_extra(self):
        await self.phone.send({'t': 'gate', 's': 'awake'})
        await self.phone.send({'t': 'gate', 's': 'awake'})
        await self.phone.send({'t': 'gate', 's': 'sleep', 'db': 'loud'})        # a junk level is dropped, not logged
        await self.settle(2)
        await asyncio.sleep(0.2)
        rows = self.rows()
        self.assertEqual([r['to'] for r in rows], ['awake', 'sleep'])
        self.assertNotIn('db', rows[1])

    async def test_nothing_in_the_log_names_the_words_spoken(self):
        await self.phone.send({'t': 'gate', 's': 'awake'})
        await self.phone.send({'t': 'vad', 's': 1})
        await self.settle(2)
        for r in self.rows():
            self.assertFalse({'text', 'transcript', 'words'} & set(r))


if __name__ == '__main__':
    unittest.main()
