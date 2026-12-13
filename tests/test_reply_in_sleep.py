"""0.4.3, reply in sleep: the page opens its gate from sleep straight into 'speaking' when a reply to the rider's own
turn starts while asleep (no wake). The audio streamed during her reply and the window after it must not become a
turn of its own: that buffer is not the first phrase after a wake (it is never transcribed without speech, it is
trimmed like any later buffer, and it is not kept at the window's sleep), or her own echo could become rider input and
each answer would open the gate again for the next."""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_hermes_stt import HermesBase  # noqa: E402


class ReplyInSleep(HermesBase):
    transcripts = ['thank you', 'thank you', 'thank you']

    async def test_reply_and_window_with_no_speech_make_no_turn(self):
        await self.gate('sleep')               # the page reports its sleeping gate on connect
        await self.gate('speaking', 'reply')   # the page's replyOpen: sleep -> speaking, no wake, no VAD edge
        await self.frames(80)                  # her reply (echo, wind under the bar)
        await self.gate('window')
        await self.frames(50)                  # the quiet window
        await self.gate('sleep', 'window')
        await asyncio.sleep(1.0)
        self.assertEqual(self.log('sleep_kept'), [])
        self.assertEqual(len(self.agent.turns), 0)

    async def test_a_long_reply_reaching_the_phrase_cap_makes_no_turn(self):
        self.core.cfg['hermes_phrase_cap_s'] = 5.0
        await self.gate('sleep')               # the page reports its sleeping gate on connect
        await self.gate('speaking', 'reply')
        await self.frames(70)
        await asyncio.sleep(1.0)
        self.assertEqual([c for c in self.log('clip')], [])
        self.assertEqual(len(self.agent.turns), 0)

    async def test_real_speech_in_the_window_is_still_a_turn(self):
        await self.gate('sleep')               # the page reports its sleeping gate on connect
        await self.gate('speaking', 'reply')
        await self.frames(30)
        await self.gate('window')
        await self.phrase(12)                  # he answers her in the window
        await self.until(lambda: len(self.agent.turns) == 1)


if __name__ == '__main__':
    unittest.main()
