"""Round 4, package 1: ``stt_engine: hermes``. A finished phrase (the Whistle phrase-end rules: VAD off +
``whistle_end_s``) goes to the gateway as an ordinary VOICE message (a WAV clip), so Hermes transcribes it with the
user's own ``stt`` provider; the sensor context travels as ``channel_context``; the transcript reaches Ride through the
gateway's public transcript echo (``adapter.send()`` with ``🎙️ "…"``), which is logged and never spoken."""
import asyncio
import io
import json
import os
import sys
import unittest
import wave

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import FakeAgent, FakeElevenLabs, Phone, read_jsonl, start_core, stop_core, tmpdir  # noqa: E402
import ride_core  # noqa: E402
import ride_logic as rl  # noqa: E402

FRAME = b'\x01\x00' * 1600            # 100 ms of PCM16 mono 16 kHz
SEC = 32000


class ClipAgent(FakeAgent):
    """The fake gateway for clip turns: the 'transcript' it hands back (as the gateway's echo would) before the reply."""

    def __init__(self, transcripts=(), **kw):
        super().__init__(**kw)
        self.transcripts = list(transcripts)

    async def _run(self, turn):
        meta = self.turns[-1][2] if self.turns else {}
        if meta.get('audio') and self.transcripts:
            await asyncio.sleep(0.02)
            self.core.hermes_transcript(self.transcripts.pop(0))
        await super()._run(turn)


class HermesBase(unittest.IsolatedAsyncioTestCase):
    cfg = {}
    transcripts = ()
    tts_delay = 0.0

    async def asyncSetUp(self):
        self._tmp = tmpdir()
        self.tmp = self._tmp.name
        self.fake = await FakeElevenLabs(self.tts_delay).start()
        self.agent = ClipAgent(self.transcripts)
        self.srv, self.core, _ = await start_core(
            self.tmp, self.fake, self.agent,
            **{'stt_engine': 'hermes', 'whistle_end_s': 0.3, 'eot_question_s': 0, 'eot_default_s': 0, 'eot_open_s': 0,
               'hold_resume_s': 0.3, 'vad_hangover_ms': 0, **self.cfg})
        self.base = str(self.srv.make_url('')).rstrip('/')
        self.phone = await Phone(self.base, caps={'wake': 'sherpa', 'stt': 'phone'}).connect()
        await self.phone.wait({'t': 'state', 's': 'listening'})
        await self.until(lambda: any(r.get('event') == 'hello' for r in self.log()))

    async def asyncTearDown(self):
        await self.phone.close()
        await stop_core(self.srv, self.core)
        await self.fake.close()
        self._tmp.cleanup()

    def log(self, event=None):
        recs = read_jsonl(os.path.join(self.tmp, 'logs', 'turns.jsonl'))
        return recs if event is None else [r for r in recs if r.get('event') == event]

    async def until(self, cond, timeout=5.0):
        for _ in range(int(timeout / 0.02)):
            if cond():
                return
            await asyncio.sleep(0.02)
        self.fail('condition not reached')

    async def frames(self, n):
        for _ in range(n):
            await self.phone.ws.send_bytes(FRAME)

    async def vad(self, s):
        await self.phone.send({'t': 'vad', 's': s})

    async def gate(self, s, why=None):
        await self.phone.send({'t': 'gate', 's': s, **({'why': why} if why else {})})

    async def wake_and_say(self, speech_frames=10):
        await self.gate('awake')
        await self.frames(15 + speech_frames)
        await self.vad(0)

    async def phrase(self, frames=10):
        await self.vad(1)
        await self.frames(frames)
        await self.vad(0)


class Hello(HermesBase):
    cfg = {'stt_route': 'phone'}

    async def test_hello_forces_the_server_route_and_names_the_engine(self):
        cfg = self.phone.hello['cfg']
        self.assertEqual((cfg['stt_route'], cfg['stt_engine']), ('server', 'hermes'))
        self.assertEqual(self.core.route, 'server')
        h = self.log('hello')[0]
        self.assertEqual((h['stt_engine'], h['route']), ('hermes', 'server'))
        await self.gate('awake')
        await self.frames(3)
        await self.phone.wait({'t': 'stt', 's': 'ready'})
        self.assertEqual(self.fake.sessions, 0)              # no Scribe session, ever
        self.assertIsNone(self.core.whistle)                 # and no Whistle helper


class Clips(HermesBase):
    transcripts = ['Hey Hermes, how fast am I going?']

    async def test_one_phrase_is_one_voice_turn_with_a_wav_clip_and_the_sensor_line_as_context(self):
        await self.phone.send({'t': 'sensors', 'spd': 62.0, 'lean': 12.0})
        await self.wake_and_say(10)
        await self.phone.wait({'t': 'reply', 'turn': 1})
        ((turn, text, meta),) = self.agent.turns
        self.assertEqual(text, '')                           # no text prefix: Hermes transcribes the clip
        self.assertEqual(len(meta['audio']), 1)
        with wave.open(io.BytesIO(meta['audio'][0])) as w:
            self.assertEqual((w.getframerate(), w.getnchannels(), w.getsampwidth()), (16000, 1, 2))
            self.assertEqual(w.getnframes() * 2, 25 * 3200)  # pre-roll + speech, as Whistle would get it
        self.assertTrue(meta['context'].startswith('[Ride voice mode:'))
        self.assertIn('Sensors', meta['context'])
        self.assertTrue(meta['context'].endswith(']'))
        self.assertEqual(self.fake.sessions, 0)

    async def test_a_long_dictation_is_not_cut_at_the_whistle_28_s_cap(self):
        # R9 (issue 3, 1 Dec): the 28 s cap is the Whistle helper's 30 s audio limit; the Hermes engine sends a WAV to
        # the gateway's own stt provider, so it has its own (longer) cap. 8 clips on the Hermes engine were cut at 28 s.
        await self.gate('awake')
        await self.vad(1)
        await self.frames(290)                               # 29 s with the VAD on
        await self.until(lambda: self.core.wh is not None and len(self.core.wh['pcm']) >= 29 * SEC)
        self.assertEqual([r for r in self.log('clip') if r.get('cut') == 'cap'], [])

    async def test_the_hermes_phrase_cap_is_a_setting_and_cuts_there(self):
        self.core.cfg['hermes_phrase_cap_s'] = 5.0
        await self.gate('awake')
        await self.vad(1)
        await self.frames(60)                                # 6 s with the VAD on
        await self.until(lambda: [r for r in self.log('clip') if r.get('cut') == 'cap'])
        self.assertEqual([r['audio_s'] for r in self.log('clip') if r.get('cut') == 'cap'], [5.0])

    async def test_the_echoed_transcript_is_logged_shown_as_final_and_the_wake_word_stripped(self):
        await self.wake_and_say(10)
        fin = await self.phone.wait({'t': 'final'})
        self.assertEqual(fin['text'], 'how fast am I going?')
        await self.phone.wait({'t': 'reply', 'turn': 1})
        await self.phone.send({'t': 'idle', 'turn': 1})
        await self.until(lambda: self.log('turn'))
        (s,) = self.log('stt')
        self.assertEqual((s['engine'], s['words'], s['audio_s']), ('hermes', 5, 2.5))
        self.assertNotIn('text', s)
        rec = self.log('turn')[0]
        self.assertEqual((rec['stt_engine'], rec['route'], rec['text'], rec['stt_audio_s']),
                         ('hermes', 'server', 'how fast am I going?', 0))
        self.assertEqual(self.fake.tts_texts, ['You are doing 62 km/h.', 'Keep it steady.'])   # the echo: not spoken


class Joined(HermesBase):
    cfg = {'eot_default_s': 1.0}
    transcripts = ['how fast am I going', 'and where is fuel']

    async def test_two_phrases_inside_the_end_of_turn_wait_are_one_turn_with_two_clips(self):
        await self.wake_and_say(10)
        await asyncio.sleep(0.45)                            # the first phrase ended (0.3 s), the turn waits 1 s
        await self.phrase(8)
        await self.phone.wait({'t': 'reply', 'turn': 1}, timeout=8)
        ((turn, text, meta),) = self.agent.turns
        self.assertEqual(len(meta['audio']), 2)


class Probe(HermesBase):
    async def test_a_transcript_wake_probe_can_not_be_checked_and_is_dropped(self):
        await self.gate('probe')
        await self.phrase(10)
        await self.phone.wait({'t': 'wake_miss'})
        await asyncio.sleep(0.3)
        self.assertEqual(self.agent.turns, [])
        (d,) = [r for r in self.log('dropped') if r.get('reason') == 'no_wake_check']
        self.assertEqual(d['engine'], 'hermes')


class MinPhrase(HermesBase):
    cfg = {'min_phrase_s': 3.0}

    async def test_a_clip_under_the_minimum_is_never_sent(self):
        await self.wake_and_say(5)                           # 2.0 s clip
        await self.until(lambda: any(r.get('reason') == 'too_short_audio' for r in self.log('dropped')))
        await asyncio.sleep(0.2)
        self.assertEqual(self.agent.turns, [])


class SleepKeep(HermesBase):
    """R7-A (the rider's 30 Nov ride): at 40-78 km/h the VAD bar sat at -9 to -6 dB, the rider's voice never crossed
    it, so no VAD edge came, the window closed 10 s after the wake and the whole buffer (11.5 s, the rider talking)
    was dropped as stale_gate. Now a buffer still open when a woken gate goes to sleep is transcribed if it holds more
    than sleep_keep_s of audio; shorter ones (the wake pre-roll alone) are dropped as before."""
    transcripts = ['what is the weather like at home']

    async def test_a_window_that_closes_on_unheard_speech_is_still_transcribed(self):
        await self.gate('awake')
        await self.frames(40)                                # 4 s, no VAD edge at all (voice under the bar)
        await self.gate('sleep', 'window')                   # the page's window timer put it to sleep
        await self.phone.wait({'t': 'reply', 'turn': 1})
        ((turn, text, meta),) = self.agent.turns
        self.assertEqual(len(meta['audio']), 1)
        with wave.open(io.BytesIO(meta['audio'][0])) as w:
            self.assertEqual(w.getnframes() * 2, 40 * 3200)
        (k,) = self.log('sleep_kept')
        self.assertEqual((k['engine'], k['audio_s']), ('hermes', 4.0))
        self.assertEqual([r for r in self.log('dropped') if r.get('reason') == 'stale_gate'], [])

    async def test_the_wake_pre_roll_alone_is_still_dropped(self):
        await self.gate('awake')
        await self.frames(15)                                # 1.5 s: the wake word's pre-roll, nothing after it
        await self.gate('sleep', 'window')
        await self.until(lambda: [r for r in self.log('dropped') if r.get('reason') == 'stale_gate'])
        await asyncio.sleep(0.3)
        self.assertEqual(self.agent.turns, [])
        self.assertEqual(self.log('sleep_kept'), [])

    async def test_mute_or_stop_never_sends_the_buffer(self):   # review blocker: MUTE promises nothing leaves the phone
        for why in (None, 'mute', 'stop'):
            await self.gate('awake')
            await self.frames(40)
            await self.gate('sleep', why)
            await asyncio.sleep(0.3)
        self.assertEqual(self.agent.turns, [])
        self.assertEqual(self.log('sleep_kept'), [])

    async def test_sleep_keep_s_zero_turns_it_off(self):
        self.core.cfg['sleep_keep_s'] = 0
        await self.gate('awake')
        await self.frames(40)
        await self.gate('sleep', 'window')
        await asyncio.sleep(0.4)
        self.assertEqual(self.agent.turns, [])

    async def test_a_probe_that_sleeps_is_never_kept(self):  # transcript wake engine: no wake check, no turn
        await self.gate('probe')
        await self.frames(40)
        await self.gate('sleep', 'window')
        await asyncio.sleep(0.4)
        self.assertEqual(self.agent.turns, [])
        self.assertEqual(self.log('sleep_kept'), [])


class ClipLevels(HermesBase):
    """R7-E: every phrase buffer's level is logged (dB of its 20 ms frames: median, 90th percentile, peak), sent or
    dropped, so a VAD step can be chosen from the rider's own voice; with the local KEEP_AUDIO switch the Hermes
    engine keeps the WAVs in whistle/retained/ too (the Whistle engine already did), dropped ones included."""
    transcripts = ['how fast am I going']

    async def test_retained_files_are_private_and_capped(self):
        os.makedirs(os.path.join(self.tmp, 'whistle'), exist_ok=True)
        open(os.path.join(self.tmp, 'whistle', 'KEEP_AUDIO'), 'w').close()
        await self.wake_and_say(10)
        await self.phone.wait({'t': 'reply', 'turn': 1})
        await self.until(lambda: self.retained())
        d = os.path.join(self.tmp, 'whistle', 'retained')
        self.assertEqual(os.stat(d).st_mode & 0o777, 0o700)
        self.assertEqual({os.stat(os.path.join(d, f)).st_mode & 0o777 for f in self.retained()}, {0o600})
        n = len(self.retained())
        self.core.cfg['keep_audio_mb'] = 0.000001             # already over the cap: nothing more is kept
        await self.gate('sleep')
        await self.wake_and_say(10)
        await asyncio.sleep(0.5)
        self.assertEqual(len(self.retained()), n)

    def retained(self):
        d = os.path.join(self.tmp, 'whistle', 'retained')
        return sorted(os.listdir(d)) if os.path.isdir(d) else []

    async def test_levels_are_logged_for_a_sent_clip_and_a_dropped_one(self):
        await self.wake_and_say(10)
        await self.phone.wait({'t': 'reply', 'turn': 1})
        await self.until(lambda: self.log('clip'))
        (c,) = self.log('clip')
        self.assertEqual((c['engine'], c['cut'], c['audio_s']), ('hermes', 'vad_end', 2.5))
        for key in ('db_p50', 'db_p90', 'peak_db'):
            self.assertIsInstance(c[key], float)
        self.assertLessEqual(c['db_p50'], c['db_p90'])
        self.assertLessEqual(c['db_p90'], c['peak_db'])
        await self.gate('sleep')
        await self.gate('awake')
        await self.frames(15)
        await self.gate('sleep')
        await self.until(lambda: [r for r in self.log('dropped') if r.get('reason') == 'stale_gate'])
        (d,) = [r for r in self.log('dropped') if r.get('reason') == 'stale_gate']
        self.assertIn('db_p90', d)
        self.assertEqual(self.retained(), [])                # no KEEP_AUDIO switch: nothing kept on disk

    async def test_keep_audio_retains_sent_and_dropped_clips(self):
        os.makedirs(os.path.join(self.tmp, 'whistle'), exist_ok=True)
        open(os.path.join(self.tmp, 'whistle', 'KEEP_AUDIO'), 'w').close()
        await self.wake_and_say(10)
        await self.phone.wait({'t': 'reply', 'turn': 1})
        await self.gate('sleep')
        await self.gate('awake')
        await self.frames(15)
        await self.gate('sleep')
        await self.until(lambda: len(self.retained()) == 2)
        names = self.retained()
        self.assertTrue(any(n.endswith('-hermes-vad_end.wav') for n in names), names)
        self.assertTrue(any(n.endswith('-hermes-dropped-gate_sleep.wav') for n in names), names)
        for n in names:
            with wave.open(os.path.join(self.tmp, 'whistle', 'retained', n)) as w:
                self.assertEqual((w.getframerate(), w.getnchannels()), (16000, 1))


class BargeIn(HermesBase):
    transcripts = ['how fast am I going', 'stop right there please']
    tts_delay = 0.05

    async def start_reply(self):
        self.agent.reply = 'One. Two. Three. Four. Five. Six.'
        await self.wake_and_say()
        await self.phone.wait({'t': 'audio', 'turn': 1, 'seq': 0})
        await self.phone.send({'t': 'play', 'turn': 1, 'seq': 0})
        await self.gate('speaking')
        await asyncio.sleep(0.2)

    async def barge(self):
        await self.phone.send({'t': 'barge', 'at': 0})

    async def talk(self, n):
        for _ in range(n):
            await self.frames(1)
            await asyncio.sleep(0.02)

    async def test_the_pages_barge_stops_her_at_once_with_the_done_cue(self):
        # Iteration 1 (the rider, 1 Dec, answer 2B): the page counts ~1 s of real voice while she talks (gate.js) and
        # sends {t:'barge'}; she stops AT ONCE, mid-phrase, and the stop carries the done cue ('your turn')
        await self.start_reply()
        await self.vad(1)
        await self.talk(10)
        await self.barge()
        stop = await self.phone.wait({'t': 'stop'})
        self.assertEqual((stop['turn'], stop.get('cue')), (1, 'done'))
        (b,) = self.log('barge_in')
        self.assertEqual((b['engine'], b.get('early')), ('hermes', True))

    async def test_the_interrupt_is_dropped_and_the_repeat_after_the_cue_is_the_turn(self):
        # answer 1B: what he said while she talked is dropped (also the rest of it after the stop); the page closes
        # that VAD run when the cue ends (vad 0, gate.js), and his repeat is a normal turn
        await self.start_reply()
        await self.vad(1)
        await self.talk(10)
        await self.barge()
        await self.phone.wait({'t': 'stop'})
        await self.talk(10)                                  # still talking after the stop: dropped too
        await self.vad(0)                                    # the cue ended: the page closes the run
        await self.until(lambda: [r for r in self.log('dropped') if r.get('reason') == 'barge_only'])
        await asyncio.sleep(0.5)
        self.assertEqual(len(self.agent.turns), 1)          # no turn from the interrupt
        await self.gate('window')
        await self.gate('awake')
        await self.phrase(10)
        await self.until(lambda: len(self.agent.turns) == 2)
        self.assertEqual(len(self.agent.turns[1][2]['audio']), 1)

    async def test_a_barge_that_never_gets_a_vad_off_stops_dropping_after_a_while(self):
        self.core.cfg  # (BARGE_DROP_MAX_S is the cap; patched short here)
        import ride_core
        old = ride_core.BARGE_DROP_MAX_S
        ride_core.BARGE_DROP_MAX_S = 0.3
        try:
            await self.start_reply()
            await self.vad(1)
            await self.talk(5)
            await self.barge()
            await self.phone.wait({'t': 'stop'})
            await asyncio.sleep(0.4)
            await self.gate('window')
            await self.gate('awake')
            await self.talk(10)                              # VAD never went off: past the cap this is his speech again
            await self.vad(0)
            await self.until(lambda: len(self.agent.turns) == 2)
        finally:
            ride_core.BARGE_DROP_MAX_S = old

    async def test_a_sleep_or_a_new_page_ends_the_drop(self):
        await self.start_reply()
        await self.vad(1)
        await self.talk(5)
        await self.barge()
        await self.phone.wait({'t': 'stop'})
        self.assertTrue(self.core.barge_drop)
        await self.gate('sleep')
        await self.until(lambda: not self.core.barge_drop)

    async def test_no_barge_when_nothing_plays_or_on_a_clarify_answer(self):
        await self.barge()                                   # nothing playing
        await asyncio.sleep(0.2)
        self.assertEqual(self.phone.of('stop'), [])
        await self.start_reply()
        self.core.passthrough = True                         # a clarify question waits for his answer
        await self.barge()
        await asyncio.sleep(0.2)
        self.assertEqual(self.phone.of('stop'), [])
        self.core.passthrough = False

    async def test_vad_edges_alone_never_stop_her(self):
        # review 3: a 40 ms cough holds the page's VAD on for 2 s; the server must not judge a barge from VAD edges
        await self.start_reply()
        await self.vad(1)
        await self.talk(3)
        await asyncio.sleep(1.5)                             # VAD on, no barge from the page
        await self.vad(0)
        await asyncio.sleep(0.5)
        self.assertEqual([s for s in self.phone.of('stop') if s.get('cue')], [])

    async def test_a_short_backchannel_length_phrase_does_not(self):
        await self.start_reply()
        await self.vad(1)
        await asyncio.sleep(0.3)
        await self.frames(3)
        await self.vad(0)
        await asyncio.sleep(0.8)
        self.assertEqual(self.phone.of('stop'), [])


class EmptyClip(HermesBase):
    """Round 5 (a 28 Nov bedroom test): Hermes's STT returned no words, the gateway still ran the turn with its
    "came through empty, ask to resend" note, and the reply was spoken. Rule: no words, no reply. The gateway echoes
    only a transcript with words, so a reply (or its audio) for a clip turn that got no echo at all means empty."""
    transcripts = ()

    async def test_a_reply_to_a_clip_with_no_transcript_is_not_spoken(self):
        self.agent.reply = "That came through empty on my end. Could you say it again?"
        await self.wake_and_say(10)
        await self.phone.wait({'t': 'reply', 'turn': 1})
        await self.phone.send({'t': 'idle', 'turn': 1})
        await self.until(lambda: self.log('turn'))
        self.assertEqual(self.fake.tts_texts, [])               # nothing spoken, not even the fallback line
        self.assertEqual(self.phone.of('audio'), [])
        (d,) = [r for r in self.log('dropped') if r.get('reason') == 'empty_transcript']
        self.assertEqual((d['engine'], d['turn']), ('hermes', 1))
        rec = self.log('turn')[0]
        self.assertEqual((rec['text'], rec['reply'], rec.get('empty_transcript')), ('', '', True))
        self.assertNotIn('fallback', rec)

    async def test_no_reply_at_all_gets_no_fallback_line_either(self):
        self.agent.reply = None                                  # the agent followed the rule and said nothing
        await self.wake_and_say(10)
        await self.phone.wait({'t': 'reply', 'turn': 1})
        await self.phone.send({'t': 'idle', 'turn': 1})
        await self.until(lambda: self.log('turn'))
        self.assertEqual(self.fake.tts_texts, [])
        self.assertNotIn('fallback', self.log('turn')[0])
        self.assertTrue(self.log('turn')[0].get('empty_transcript'))

    async def test_streaming_audio_for_it_is_refused(self):
        self.agent.reply = None
        self.agent.hold = asyncio.Event()
        await self.wake_and_say(10)
        await self.until(lambda: self.agent.turns)
        await self.until(lambda: self.core.active is not None and self.core.active.clips)
        self.assertIsNone(self.core.pcm_begin(16000, 1, 2))
        self.agent.hold.set()


class EmptyClipEchoOff(HermesBase):
    """With the gateway's transcript echo switched off Ride can not tell an empty clip from a good one: spoken."""
    cfg = {'echo_transcripts': False}
    transcripts = ()

    async def test_the_reply_is_spoken(self):
        await self.wake_and_say(10)
        await self.phone.wait({'t': 'reply', 'turn': 1})
        await self.until(lambda: self.fake.tts_texts)
        self.assertEqual([r for r in self.log('dropped') if r.get('reason') == 'empty_transcript'], [])


class OneOfTwoClipsEmpty(HermesBase):
    """Two phrases in one turn, only one with words: the turn has a transcript, so it is answered."""
    cfg = {'eot_default_s': 1.0}
    transcripts = ['how fast am I going']

    async def test_the_reply_is_spoken(self):
        await self.wake_and_say(10)
        await asyncio.sleep(0.45)
        await self.phrase(8)
        await self.phone.wait({'t': 'reply', 'turn': 1}, timeout=8)
        await self.until(lambda: self.fake.tts_texts)


class UnknownClipKeepsTheReply(HermesBase):
    """Round 6 (28 Nov rides): with Hermes's STT a clip has no text until its own turn runs, so a clip that arrived
    while the reply was being made can not be told from noise. All 16 discards on the three rides had a blank
    new_text, and in 10 the clip then came back empty: the answer was thrown away for nothing and never spoken.
    Rule: a clip whose words are unknown does not make the ready reply stale; the reply plays, and the clip is its
    own next turn (spoken if it had words, silent if empty)."""
    transcripts = ['did the updates go in']           # turn 1 only; the extra clip comes back empty

    async def test_the_reply_plays_and_the_empty_follow_up_stays_silent(self):
        self.agent.reply = 'Yes, both went in.'
        self.agent.hold = asyncio.Event()
        await self.wake_and_say(10)
        await self.until(lambda: self.agent.turns)
        await self.phrase(8)                               # wind noise while the answer is being made
        await self.until(lambda: self.core.pending or len(self.core.queue))
        await asyncio.sleep(0.1)
        self.agent.hold.set()
        await self.phone.wait({'t': 'audio', 'turn': 1, 'seq': 0}, timeout=8)
        await self.until(lambda: any(r.get('reason') == 'empty_transcript' for r in self.log('dropped')), timeout=8)
        self.assertEqual(self.log('discarded_stale'), [])
        self.assertEqual(self.fake.tts_texts, ['Yes, both went in.'])   # turn 2 (empty) said nothing
        (k,) = self.log('kept_reply')
        self.assertEqual((k['turn'], k['why'], k['clips']), (1, 'unknown_clip', 1))


class CarriedQuestionIsAnswered(HermesBase):
    """A question carried over from a discarded reply is answered even when the clip that came with it was empty
    (it was lost on 28 Nov: the carried turn was silenced as an empty clip)."""
    transcripts = ()

    async def test_a_stale_prefix_turn_with_an_empty_clip_is_spoken(self):
        self.core.stale_prefix = ['did the updates go in?']
        self.agent.reply = 'Yes, both went in.'
        await self.wake_and_say(10)
        await self.phone.wait({'t': 'audio', 'turn': 1, 'seq': 0}, timeout=8)
        self.assertEqual(self.fake.tts_texts, ['Yes, both went in.'])
        self.assertEqual([r for r in self.log('dropped') if r.get('reason') == 'empty_transcript'], [])


class Unknown(unittest.TestCase):
    def test_hermes_is_a_known_engine_and_bogus_is_still_scribe(self):
        loop = asyncio.new_event_loop()
        try:
            core = ride_core.RideCore({'stt_engine': 'hermes'}, None, lambda n: None)
            self.assertEqual((core.stt_engine, core.route), ('hermes', 'server'))
            core = ride_core.RideCore({'stt_engine': 'bogus'}, None, lambda n: None)
            self.assertEqual(core.stt_engine, 'scribe')
        finally:
            loop.close()

    def test_pcm_to_wav(self):
        wav = rl.pcm_to_wav(FRAME)
        with wave.open(io.BytesIO(wav)) as w:
            self.assertEqual((w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()), (16000, 1, 2, 1600))

    def test_echo_text(self):
        self.assertEqual(rl.echo_transcript('\U0001f399️ "how fast am I going?"'), 'how fast am I going?')
        self.assertEqual(rl.echo_transcript('\U0001f399 "a "quoted" word"'), 'a "quoted" word')
        self.assertIsNone(rl.echo_transcript('You are doing 62.'))
        self.assertIsNone(rl.echo_transcript('"just quotes"'))


if __name__ == '__main__':
    unittest.main()
