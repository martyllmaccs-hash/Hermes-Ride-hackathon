"""Adapter tests against the real Hermes gateway base class (skipped when Hermes isn't importable).

Hermes is found through $HERMES_ROOT (default /opt/hermes) and its venv site-packages; nothing is installed.
"""
import asyncio
import glob
import importlib
import importlib.util
import os
import re
import site
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
HERMES_ROOT = os.environ.get('HERMES_ROOT', '/opt/hermes')


def _load():
    """Import the plugin as a package (the way Hermes loads it), with Hermes on sys.path."""
    if os.path.isdir(HERMES_ROOT) and HERMES_ROOT not in sys.path:
        sys.path.insert(0, HERMES_ROOT)
        for sp in glob.glob(os.path.join(HERMES_ROOT, '.venv', 'lib', 'python3*', 'site-packages')):
            site.addsitedir(sp)
    try:
        importlib.import_module('gateway.platforms.base')
    except Exception as e:  # pragma: no cover - environment dependent
        return None, f'Hermes not importable: {e!r}'
    if 'hermes_ride_pkg' not in sys.modules:
        spec = importlib.util.spec_from_file_location('hermes_ride_pkg', os.path.join(ROOT, '__init__.py'),
                                                      submodule_search_locations=[ROOT])
        mod = importlib.util.module_from_spec(spec)
        sys.modules['hermes_ride_pkg'] = mod
        spec.loader.exec_module(mod)
    return importlib.import_module('hermes_ride_pkg.adapter'), None


adapter, SKIP = _load()
if adapter is not None:   # what register(ctx) does at plugin load: makes Platform('ride') resolvable
    from gateway.platform_registry import PlatformEntry, platform_registry
    if not platform_registry.is_registered('ride'):
        platform_registry.register(PlatformEntry(name='ride', label='Ride', adapter_factory=adapter.RideAdapter,
                                                 check_fn=adapter.check_requirements, source='plugin'))
SECRETS = {'RIDE_ACCESS_KEY': 'test-access-key-0123456789', 'ELEVENLABS_API_KEY': 'dummy-test-value'}


@unittest.skipIf(adapter is None, SKIP or '')
class Registration(unittest.TestCase):
    def test_register_kwargs(self):
        calls = []

        hooks = []

        class Ctx:
            def register_platform(self, **kw):
                calls.append(kw)

            def register_hook(self, name, fn):
                hooks.append(name)
        adapter.register(Ctx())
        kw = calls[0]
        self.assertEqual(hooks, ['pre_llm_call', 'pre_tool_call', 'post_tool_call', 'post_api_request', 'on_session_reset'])
        import re
        with open(os.path.join(ROOT, 'plugin.yaml')) as f:
            block = re.search(r'^provides_hooks:\n((?:  - .+\n)+)', f.read(), re.M).group(1)
        self.assertEqual(sorted(re.findall(r'- (\S+)', block)), sorted(hooks))
        self.assertEqual((kw['name'], kw['label'], kw['adapter_factory']), ('ride', 'Ride', adapter.RideAdapter))
        self.assertEqual(kw['allowed_users_env'], 'RIDE_ALLOWED_USERS')
        self.assertEqual(kw['display_tier'], 'minimal')
        self.assertEqual(kw['display_overrides'], {'interim_assistant_messages': True, 'streaming': False})
        self.assertIn('1 to 3 short spoken sentences', kw['platform_hint'])
        self.assertNotIn('trusted_inbound', kw)
        self.assertTrue(kw['check_fn']())

    def test_engine_resolution(self):
        self.assertEqual(adapter.resolve_engine('direct', {'provider': 'elevenlabs'}), 'direct')
        self.assertEqual(adapter.resolve_engine('HERMES', {}), 'hermes')
        self.assertEqual(adapter.resolve_engine('auto', {'provider': 'edge'}), 'direct')
        with mock.patch.object(adapter.importlib.util, 'find_spec', return_value=object()):
            self.assertEqual(adapter.resolve_engine(None, {'provider': 'elevenlabs'}), 'hermes')
        with mock.patch.object(adapter.importlib.util, 'find_spec', return_value=None):
            self.assertEqual(adapter.resolve_engine('auto', {'provider': 'elevenlabs'}), 'direct')

    def test_config_follows_hermes_voice(self):
        cfg = adapter.core_config({}, {'tts': {'elevenlabs': {'voice_id': 'V123', 'streaming_model_id': 'M9'}}})
        self.assertEqual((cfg['voice_id'], cfg['tts_model_id'], cfg['port'], cfg['host']),
                         ('V123', 'M9', 8790, '127.0.0.1'))
        cfg = adapter.core_config({'voice_id': 'X', 'port': '9999', 'language': 'auto', 'end_of_turn_s': 9}, {})
        self.assertEqual((cfg['voice_id'], cfg['port'], cfg['stt_language'], cfg['end_of_turn_silence_s']),
                         ('X', 9999, '', 5.0))

    def test_config_v2_defaults_and_overrides(self):
        cfg = adapter.core_config({}, {})
        self.assertEqual((cfg['stt_route'], cfg['stt_language'], cfg['languages'], cfg['keyterms'],
                          cfg['end_of_turn_silence_s'], cfg['window_s'], cfg['wake_engine'], cfg['cue_dir']),
                         ('phone', 'en', 'en', '', 1.2, 15.0, 'sherpa', None))   # English locked; R9: window 15 s
        cfg = adapter.core_config({'stt_route': 'SERVER', 'keyterms': 'Lana', 'wake_engine': 'transcript',
                                   'window_s': 999, 'language': 'fr'}, {})
        self.assertEqual((cfg['stt_route'], cfg['keyterms'], cfg['wake_engine'], cfg['window_s'], cfg['stt_language']),
                         ('server', 'Lana', 'transcript', 300.0, 'fr'))
        self.assertEqual(adapter.core_config({'stt_route': 'bogus', 'wake_engine': 'oww'}, {})['stt_route'], 'phone')

    def test_min_phrase_s_is_off_by_default_and_clamped(self):
        self.assertEqual(adapter.core_config({}, {}).get('min_phrase_s'), 0.0)
        self.assertEqual(adapter.core_config({'min_phrase_s': 3.2}, {}).get('min_phrase_s'), 3.2)
        self.assertEqual(adapter.core_config({'min_phrase_s': 'junk'}, {}).get('min_phrase_s'), 0.0)
        self.assertEqual(adapter.core_config({'min_phrase_s': -1}, {}).get('min_phrase_s'), 0.0)
        self.assertEqual(adapter.core_config({'min_phrase_s': 99}, {}).get('min_phrase_s'), 10.0)

    def test_vad_hangover_setting_preserves_default_and_accepts_two_seconds(self):
        self.assertEqual(adapter.core_config({}, {}).get('vad_hangover_ms'), 2000)
        self.assertEqual(adapter.core_config({'vad_hangover_ms': 2000}, {}).get('vad_hangover_ms'), 2000)
        self.assertEqual(adapter.core_config({'vad_hangover_ms': 'junk'}, {}).get('vad_hangover_ms'), 2000)
        self.assertEqual(adapter.core_config({'vad_hangover_ms': -1}, {}).get('vad_hangover_ms'), 0)
        self.assertEqual(adapter.core_config({'vad_hangover_ms': 99999}, {}).get('vad_hangover_ms'), 5000)

    def test_wake_word_setting(self):                 # 10 Nov, Hermes-Ride: public default "Hey Hermes"
        self.assertEqual(adapter.core_config({}, {})['wake_word'], 'hey hermes')
        self.assertEqual(adapter.core_config({'wake_word': 'Hey Lana'}, {})['wake_word'], 'hey lana')
        self.assertEqual(adapter.core_config({'wake_word': 'hey bogus'}, {})['wake_word'], 'hey hermes')

    def test_hermes_phrase_cap_setting(self):         # R9: the Hermes engine's own cap, longer than the Whistle 28 s
        self.assertEqual(adapter.core_config({}, {})['hermes_phrase_cap_s'], 60.0)
        self.assertEqual(adapter.core_config({'hermes_phrase_cap_s': '999'}, {})['hermes_phrase_cap_s'], 300.0)   # clamped
        self.assertEqual(adapter.core_config({'hermes_phrase_cap_s': '1'}, {})['hermes_phrase_cap_s'], 10.0)

    def test_stt_engine_settings(self):               # round 3, B2: Whistle on the host, Scribe stays the default
        cfg = adapter.core_config({}, {})
        self.assertEqual((cfg['stt_engine'], cfg['stt_fallback'], cfg['whistle_python'], cfg['whistle_weights'],
                          cfg['whistle_language'], cfg['whistle_end_s'], cfg['whistle_timeout_s']),
                         ('scribe', 'scribe', 'python3', '', 'en', 0.9, 20.0))
        self.assertEqual(adapter.core_config({'whistle_end_s': '9'}, {})['whistle_end_s'], 3.0)   # clamped
        self.assertEqual(adapter.core_config({'whistle_end_s': '0'}, {})['whistle_end_s'], 0.3)
        cfg = adapter.core_config({'stt_engine': 'WHISTLE', 'stt_fallback': 'NONE', 'whistle_python': '/opt/x/python',
                                   'whistle_weights': '/w.cact', 'whistle_language': 'de',
                                   'whistle_timeout_s': '0'}, {})
        self.assertEqual((cfg['stt_engine'], cfg['stt_fallback'], cfg['whistle_python'], cfg['whistle_weights'],
                          cfg['whistle_language'], cfg['whistle_timeout_s']),
                         ('whistle', 'none', '/opt/x/python', '/w.cact', 'de', 1.0))
        with mock.patch.dict(os.environ, {'RIDE_STT_ENGINE': 'whistle', 'RIDE_WHISTLE_PYTHON': '/env/python'}):
            cfg = adapter.core_config({}, {})
            self.assertEqual((cfg['stt_engine'], cfg['whistle_python']), ('whistle', '/env/python'))
        self.assertEqual(adapter.core_config({'stt_engine': 'vosk'}, {})['stt_engine'], 'vosk')   # RideCore: scribe

    def test_whistle_paths_come_from_hermes_own_provider(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ('py', 'transcribe.py', 'whistle.cact'):
                open(os.path.join(tmp, name), 'w').close()
            cmd = f"{tmp}/py {tmp}/transcribe.py {{input_path}} {{output_path}} --language {{language}}"
            hermes = {'stt': {'providers': {'whistle': {'type': 'command', 'command': cmd}}}}
            cfg = adapter.core_config({}, hermes)
            self.assertEqual((cfg['whistle_python'], cfg['whistle_weights']),
                             (f'{tmp}/py', f'{tmp}/whistle.cact'))
            cfg = adapter.core_config({'whistle_weights': '/mine.cact'}, hermes)   # the setting wins
            self.assertEqual(cfg['whistle_weights'], '/mine.cact')
            os.remove(os.path.join(tmp, 'whistle.cact'))
            self.assertEqual(adapter.core_config({}, hermes)['whistle_weights'], '')

    def test_trusted_proxy_setting(self):             # catalog review: X-Forwarded-For only behind a configured proxy
        self.assertIs(adapter.core_config({}, {})['trusted_proxy'], False)
        self.assertIs(adapter.core_config({'trusted_proxy': 'true'}, {})['trusted_proxy'], True)
        self.assertIs(adapter.core_config({'trusted_proxy': 'junk'}, {})['trusted_proxy'], False)

    def test_summary_prompt_setting(self):            # the Ride Summary card at a reset, default on
        self.assertIs(adapter.core_config({}, {})['summary_prompt'], True)
        self.assertIs(adapter.core_config({'summary_prompt': 'false'}, {})['summary_prompt'], False)
        self.assertIs(adapter.core_config({'summary_prompt': 'off'}, {})['summary_prompt'], False)

    def test_cue_gain_setting(self):                  # fix round 3, R3-2
        self.assertEqual(adapter.core_config({}, {}).get('cue_gain'), 0.5)
        self.assertEqual(adapter.core_config({'cue_gain': '0.3'}, {}).get('cue_gain'), 0.3)
        self.assertEqual(adapter.core_config({'cue_gain': 7}, {}).get('cue_gain'), 1.0)
        self.assertEqual(adapter.core_config({'cue_gain': -1}, {}).get('cue_gain'), 0.0)

    def test_mic_base_db_setting(self):               # Fix E: "mic is too damn sensitive": the gate's loud threshold
        cc = lambda e: adapter.core_config(e, {}).get('vad_base_db')
        self.assertEqual(cc({}), -38.0)
        self.assertEqual(cc({'mic_base_db': '-42'}), -42.0)
        self.assertEqual(cc({'mic_base_db': -90}), -70.0)
        self.assertEqual(cc({'mic_base_db': 0}), -5.0)
        self.assertEqual(cc({'mic_base_db': 'junk'}), -38.0)
        self.assertEqual(cc({'mic_base_db': 'nan'}), -38.0)
        with mock.patch.dict(os.environ, {'RIDE_MIC_BASE_DB': '-33'}):
            self.assertEqual(cc({}), -33.0)

    def test_wake_threshold_setting(self):           # R6: the wake word's sensitivity (lower = wakes more easily)
        cc = lambda e: adapter.core_config(e, {}).get('wake_threshold')
        self.assertEqual(cc({}), 0.25)
        self.assertEqual(cc({'wake_threshold': '0.2'}), 0.2)
        self.assertEqual(cc({'wake_threshold': 0}), 0.05)
        self.assertEqual(cc({'wake_threshold': 3}), 0.9)
        self.assertEqual(cc({'wake_threshold': 'junk'}), 0.25)
        self.assertEqual(cc({'wake_threshold': 'nan'}), 0.25)
        with mock.patch.dict(os.environ, {'RIDE_WAKE_THRESHOLD': '0.3'}):
            self.assertEqual(cc({}), 0.3)

    def test_vad_floor_setting(self):                # R8: adaptive VAD margin over the noise floor (0 = off)
        cc = lambda e: adapter.core_config(e, {}).get('vad_floor_db')
        self.assertEqual(cc({}), 0.0)
        self.assertEqual(cc({'vad_floor_db': '6'}), 6.0)
        self.assertEqual(cc({'vad_floor_db': 50}), 20.0)
        self.assertEqual(cc({'vad_floor_db': -3}), 0.0)
        self.assertEqual(cc({'vad_floor_db': 2}), 0.0)               # under 3 dB is off, as in the tool and the page
        self.assertEqual(cc({'vad_floor_db': 'junk'}), 0.0)
        self.assertEqual(cc({'vad_floor_db': 'nan'}), 0.0)
        with mock.patch.dict(os.environ, {'RIDE_VAD_FLOOR_DB': '8'}):
            self.assertEqual(cc({}), 8.0)

    def test_tone_first_setting(self):                # WP2, P3: the doo-doo lead-in after 'thinking'
        self.assertEqual(adapter.core_config({}, {}).get('tone_first_s'), 1.2)
        self.assertEqual(adapter.core_config({'tone_first_s': '3'}, {}).get('tone_first_s'), 3.0)
        self.assertEqual(adapter.core_config({'tone_first_s': 99}, {}).get('tone_first_s'), 30.0)
        self.assertEqual(adapter.core_config({'tone_first_s': -1}, {}).get('tone_first_s'), 0.0)
        self.assertEqual(adapter.core_config({'tone_first_s': 'junk'}, {}).get('tone_first_s'), 1.2)

    def test_play_buffer_setting(self):               # the phone holds the first segment of a reply this long (ms)
        cc = lambda e: adapter.core_config(e, {}).get('play_buffer_ms')
        self.assertEqual(cc({}), 250)
        self.assertEqual(cc({'play_buffer_ms': '400'}), 400)
        self.assertEqual(cc({'play_buffer_ms': 0}), 0)
        self.assertEqual(cc({'play_buffer_ms': 99999}), 1000)
        self.assertEqual(cc({'play_buffer_ms': -5}), 0)
        self.assertEqual(cc({'play_buffer_ms': 'junk'}), 250)
        self.assertEqual(cc({'play_buffer_ms': 'nan'}), 250)
        self.assertIsInstance(cc({'play_buffer_ms': '120.7'}), int)
        with mock.patch.dict(os.environ, {'RIDE_PLAY_BUFFER_MS': '600'}):
            self.assertEqual(cc({}), 600)

    def test_orb_settings(self):                     # WP5: orb design (unknown names fall back on the phone), debug word
        self.assertEqual(adapter.core_config({}, {}).get('orb_design'), 'simple')
        self.assertEqual(adapter.core_config({'orb_design': ' Plasma '}, {}).get('orb_design'), 'plasma')
        self.assertEqual(adapter.core_config({'orb_design': ''}, {}).get('orb_design'), 'simple')
        self.assertIs(adapter.core_config({}, {}).get('show_word'), False)
        self.assertIs(adapter.core_config({'show_word': 'true'}, {}).get('show_word'), True)

    def test_orb_motion_setting(self):                # P4: how much the orb moves with the bike (0 = off, 1, up to 2)
        cc = lambda e: adapter.core_config(e, {}).get('orb_motion')
        self.assertEqual(cc({}), 1.0)
        self.assertEqual(cc({'orb_motion': '0'}), 0.0)
        self.assertEqual(cc({'orb_motion': 1.5}), 1.5)
        self.assertEqual(cc({'orb_motion': 9}), 2.0)
        self.assertEqual(cc({'orb_motion': -1}), 0.0)
        self.assertEqual(cc({'orb_motion': 'junk'}), 1.0)
        self.assertEqual(cc({'orb_motion': 'nan'}), 1.0)
        from unittest import mock
        with mock.patch.dict(os.environ, {'RIDE_ORB_MOTION': '0.5'}):
            self.assertEqual(cc({}), 0.5)

    def test_double_tap_setting(self):               # WP4, D4: two taps within this many ms toggle the mute
        self.assertEqual(adapter.core_config({}, {}).get('double_tap_ms'), 350)
        self.assertEqual(adapter.core_config({'double_tap_ms': '500'}, {}).get('double_tap_ms'), 500)
        self.assertEqual(adapter.core_config({'double_tap_ms': 5000}, {}).get('double_tap_ms'), 1000)
        self.assertEqual(adapter.core_config({'double_tap_ms': 10}, {}).get('double_tap_ms'), 150)
        self.assertEqual(adapter.core_config({'double_tap_ms': 'junk'}, {}).get('double_tap_ms'), 350)


@unittest.skipIf(adapter is None, SKIP or '')
class ToolHooks(unittest.IsolatedAsyncioTestCase):
    """W11 + AUD-V2-13: hooks with fake payloads; only ride sessions reach a core, only the core that owns the
    session, and only the tool name."""

    def fake(self, name, user='rider', active=True):
        test = self

        class Core:
            loop = asyncio.get_running_loop()

            def __init__(self):
                self.active = object() if active else None

            def bind_hook_turn(self, turn_id, turn=None):
                test.calls.append((name, 'bind', turn_id))

            def on_tool(self, tool, turn_id=None):
                test.calls.append((name, 'tool', tool, turn_id))

            def on_tool_done(self, tool, turn_id=None):
                test.calls.append((name, 'done', tool, turn_id))

            def on_llm_usage(self, u, turn_id=None):
                test.calls.append((name, 'usage', u, turn_id))

        class FakeAdapter:
            core = Core()
            user_id = user
        a = FakeAdapter()
        self.adapters.append(a)
        adapter._ADAPTERS.add(a)
        return a

    async def asyncSetUp(self):
        self.calls, self.adapters = [], []
        adapter._RIDE_SESSIONS.clear()

    async def asyncTearDown(self):
        for a in self.adapters:
            adapter._ADAPTERS.discard(a)
        adapter._RIDE_SESSIONS.clear()

    async def flush(self):
        for _ in range(3):
            await asyncio.sleep(0)

    async def test_only_ride_sessions(self):
        self.fake('A')
        secret_args = {'query': 'private search terms', 'api_key': 'sk-should-never-travel'}
        adapter._on_pre_tool_call(tool_name='web_search', args=secret_args, session_id='s-tg', turn_id='t1')
        adapter._on_pre_llm_call(session_id='s-tg', platform='telegram', turn_id='t1')
        adapter._on_pre_tool_call(tool_name='web_search', args=secret_args, session_id='s-tg', turn_id='t1')
        await self.flush()
        self.assertEqual(self.calls, [])                       # unknown / non-ride sessions are ignored
        adapter._on_pre_llm_call(session_id='s-ride', platform='ride', turn_id='t2', sender_id='rider')
        adapter._on_pre_tool_call(tool_name='delegate_task', args=secret_args, session_id='s-ride', turn_id='t2')
        adapter._on_post_tool_call(tool_name='delegate_task', args=secret_args, result='secret result',
                                   session_id='s-ride', turn_id='t2', status='ok')
        adapter._on_post_api_request(session_id='s-ride', platform='ride', turn_id='t2', usage={
            'input_tokens': 1200, 'output_tokens': 40, 'cache_read_tokens': 800, 'raw': 'x'})
        adapter._on_post_api_request(session_id='s-tg', platform='telegram', usage={'input_tokens': 5})
        await self.flush()
        self.assertEqual(self.calls, [('A', 'bind', 't2'), ('A', 'tool', 'delegate_task', 't2'),
                                      ('A', 'done', 'delegate_task', 't2'),
                                      ('A', 'usage', {'input_tokens': 1200, 'output_tokens': 40,
                                                      'cache_read_tokens': 800}, 't2')])
        self.assertNotIn('private', repr(self.calls))

    async def test_learned_session_with_explicit_other_platform_is_rejected(self):     # AUD-V2-13
        self.fake('A')
        adapter._on_pre_llm_call(session_id='s1', platform='ride', turn_id='t1', sender_id='rider')
        await self.flush()
        self.calls.clear()
        adapter._on_post_api_request(session_id='s1', platform='telegram', turn_id='t1', usage={'input_tokens': 5})
        adapter._on_pre_tool_call(tool_name='terminal', session_id='s1', platform='telegram', turn_id='t1')
        await self.flush()
        self.assertEqual(self.calls, [])

    async def test_events_go_to_the_owning_core_only(self):                            # AUD-V2-13
        self.fake('A', user='rider')
        self.fake('B', user='rider', active=False)               # another profile's ride adapter, idle
        self.fake('C', user='someone_else')                       # busy, but not this sender's
        adapter._on_pre_llm_call(session_id='s1', platform='ride', turn_id='t1', sender_id='rider')
        adapter._on_pre_tool_call(tool_name='web_search', session_id='s1', turn_id='t1')
        await self.flush()
        self.assertEqual([c[0] for c in self.calls], ['A', 'A'])
        self.calls.clear()
        self.adapters[1].core.active = object()                  # now ambiguous: two busy adapters for 'rider'
        adapter._on_pre_llm_call(session_id='s2', platform='ride', turn_id='t9', sender_id='rider')
        adapter._on_pre_tool_call(tool_name='web_search', session_id='s2', turn_id='t9')
        await self.flush()
        self.assertEqual(self.calls, [])                         # never broadcast
        adapter._on_pre_tool_call(tool_name='terminal', session_id='s1', turn_id='t1')
        await self.flush()
        self.assertEqual([c[0] for c in self.calls], ['A'])      # the bound session still goes to its owner

    async def test_hook_from_another_thread(self):
        import threading
        self.fake('A')
        adapter._on_pre_llm_call(session_id='s-r', platform='ride', sender_id='rider')
        th = threading.Thread(target=lambda: adapter._on_pre_tool_call(tool_name='web_extract', session_id='s-r'))
        th.start()
        th.join()
        for _ in range(20):
            if any(c[1] == 'tool' for c in self.calls):
                break
            await asyncio.sleep(0.01)
        self.assertEqual([c for c in self.calls if c[1] == 'tool'], [('A', 'tool', 'web_extract', None)])


class _Turn:
    def __init__(self, tid=1):
        self.id, self.rec = tid, {}


@unittest.skipIf(adapter is None, SKIP or '')
class Lifecycle(unittest.IsolatedAsyncioTestCase):
    engine = 'direct'

    async def asyncSetUp(self):
        from gateway.config import PlatformConfig
        self._tmp = tempfile.TemporaryDirectory(prefix='hermes-ride-adapter-', ignore_cleanup_errors=True)
        self.secrets = dict(SECRETS)
        self.patches = [
            mock.patch.object(adapter, '_secret', lambda n: self.secrets.get(n)),
            mock.patch.object(adapter, '_hermes_config', lambda: {'approvals': {'timeout': 120}}),
            mock.patch.dict(os.environ, {'HERMES_HOME': self._tmp.name}),
        ]
        for p in self.patches:
            p.start()
        self.a = adapter.RideAdapter(PlatformConfig(enabled=True, extra={'port': 0, 'tts_engine': self.engine}))
        self.events = []

        async def capture(event):
            self.events.append(event)
        self.a.handle_message = capture

    async def asyncTearDown(self):
        await self.a.disconnect()
        for p in self.patches:
            p.stop()
        self._tmp.cleanup()   # TemporaryDirectory(ignore_cleanup_errors=True)

    async def test_connect_serves_page_and_stops(self):
        self.assertTrue(await self.a.connect())
        from aiohttp import ClientSession
        async with ClientSession() as s:
            async with s.get(f'http://127.0.0.1:{self.a.server.port}/healthz') as r:
                self.assertEqual(r.status, 200)
            async with s.get(f'http://127.0.0.1:{self.a.server.port}/worklet.js') as r:
                self.assertEqual(r.status, 403)
        self.assertEqual(self.a.engine, self.engine)
        self.assertTrue(os.path.isdir(os.path.join(self._tmp.name, 'plugin-data', 'hermes-ride', 'logs')))

    async def test_missing_access_key_is_fatal(self):
        self.secrets.pop('RIDE_ACCESS_KEY')
        self.assertFalse(await self.a.connect())
        self.assertIsNone(self.a.server)

    async def test_submit_builds_gateway_event_and_completion_ends_turn(self):
        from gateway.platforms.event import MessageType, ProcessingOutcome
        self.assertTrue(await self.a.connect())
        turn = _Turn(7)
        done = []
        self.a.core.turn_done = lambda t, ok=True: done.append((t, ok))
        await self.a._submit(turn, '[Ride voice mode: ...]\nhow fast', {'rider_text': 'how fast', 'sensors': {}})
        ev = self.events[0]
        self.assertEqual((ev.text, ev.source.chat_id, ev.source.user_id, ev.source.chat_type),
                         ('[Ride voice mode: ...]\nhow fast', 'ride', 'rider', 'dm'))
        self.assertEqual(ev.message_type, MessageType.VOICE if self.engine == 'hermes' else MessageType.TEXT)
        self.assertEqual(ev.metadata, {})     # native admission refuses unknown metadata keys
        await self.a.on_processing_start(ev)
        self.assertIn('agent_start', turn.rec)
        await self.a.on_processing_complete(ev, ProcessingOutcome.SUCCESS)
        self.assertEqual(done, [(turn, True)])
        await self.a._submit(turn, 'two', {'clarify_answer': True})     # clarify answers are not turns
        self.assertEqual(self.events[1].message_type, MessageType.TEXT)
        self.assertNotIn(self.events[1].message_id, self.a._event_turns)

    async def test_approval_is_spoken_never_resolved(self):
        self.assertTrue(await self.a.connect())
        said = []

        async def reply_text(text, speak=True):
            said.append((text, speak))
            return True
        self.a.core.reply_text = reply_text
        from gateway.platforms.base import ExecApprovalPrompt
        self.assertTrue(type(self.a).supports_exec_approval_buttons())
        prompt = ExecApprovalPrompt(chat_id='ride', session_key='k', text='rm -rf x', actions=[], command='rm -rf x',
                                    description='dangerous', smart_denied=False, request_id='r1')
        with mock.patch('tools.approval.resolve_gateway_approval') as resolve:
            res = await self.a._send_exec_approval_prompt(prompt)
            resolve.assert_not_called()
        self.assertTrue(res.success)
        self.assertIn("can't take approvals by voice", said[0][0])
        self.assertIn('about 2 minutes', said[0][0])
        self.assertTrue(said[0][1])

    async def test_clarify_is_spoken_and_opens_passthrough(self):
        self.assertTrue(await self.a.connect())
        said = []

        async def reply_text(text, speak=True):
            said.append(text)
            return True
        self.a.core.reply_text = reply_text
        with mock.patch('tools.clarify_gateway.mark_awaiting_text') as mark:
            res = await self.a.send_clarify('ride', 'Which **route**?', ['Coast', 'Hills'], 'c1', 'k')
            mark.assert_called_once_with('c1')
        self.assertTrue(res.success)
        self.assertEqual(said, ['Which route? Options: 1: Coast; 2: Hills. Say the one you want.'])
        self.assertTrue(self.a.core.passthrough)

    async def test_send_and_voice_files(self):
        self.assertTrue(await self.a.connect())
        got = []

        async def reply_text(text, speak=True):
            got.append(('text', text, speak))
            return True

        async def audio_segment(data, mime):
            got.append(('seg', data, mime))
            return True
        self.a.core.reply_text, self.a.core.audio_segment = reply_text, audio_segment
        self.a.core.active = object()     # a turn is running
        self.assertTrue((await self.a.send('ride', 'Hello there.')).success)
        p = os.path.join(self._tmp.name, 'reply.mp3')
        with open(p, 'wb') as f:
            f.write(b'ID3fake')
        self.assertTrue((await self.a.send_voice('ride', p)).success)
        self.assertFalse((await self.a.send_voice('ride', p + '.missing')).success)
        self.assertEqual(got, [('text', 'Hello there.', self.engine != 'hermes'), ('seg', b'ID3fake', 'audio/mpeg')])

    async def test_tts_gates(self):
        from gateway.platforms.base import AudioFormat
        self.assertTrue(await self.a.connect())
        hermes = self.engine == 'hermes'
        self.assertEqual(self.a._should_auto_tts_for_chat('ride'), hermes)
        self.assertFalse(self.a._should_auto_tts_for_chat('other'))
        self.assertEqual(self.a.supports_streaming_tts('ride', AudioFormat()), hermes)
        self.assertIsNone(await self.a.begin_streaming_tts('ride', AudioFormat()))   # no turn running

    async def test_not_connected_send_fails_cleanly(self):
        res = await self.a.send('ride', 'hi')
        self.assertFalse(res.success)


def read_jsonl(path):
    import json
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


async def _gateway_status_send(a, chat_id, status_key, content, metadata=None):
    """Hermes's agent-status egress, as in gateway/run.py ``_send_or_update_status_coro`` (copied, not imported:
    importing gateway.run loads the host's secret manager into the test process). The source check below keeps
    this copy honest."""
    sender = getattr(a, 'send_or_update_status', None)
    if callable(sender):
        return await sender(chat_id, status_key, content, metadata=metadata)
    return await a.send(chat_id, content, metadata=metadata)


@unittest.skipIf(adapter is None, SKIP or '')
class InternalNotices(unittest.IsolatedAsyncioTestCase):      # fix round 3, R3-1
    """Status lines (memory recall indicator, retry diagnostics) and the background review summary are never
    spoken; the agent's answers, its interim lines and real errors are."""

    async def asyncSetUp(self):
        from gateway.config import PlatformConfig
        self._tmp = tempfile.TemporaryDirectory(prefix='hermes-ride-adapter-', ignore_cleanup_errors=True)
        self.patches = [mock.patch.object(adapter, '_secret', lambda n: SECRETS.get(n)),
                        mock.patch.object(adapter, '_hermes_config', lambda: {}),
                        mock.patch.dict(os.environ, {'HERMES_HOME': self._tmp.name})]
        for p in self.patches:
            p.start()
        self.a = adapter.RideAdapter(PlatformConfig(enabled=True, extra={'port': 0, 'tts_engine': 'direct'}))
        self.assertTrue(await self.a.connect())
        self.said = []

        async def reply_text(text, speak=True):
            self.said.append(text)
            return True
        self.a.core.reply_text = reply_text

    async def asyncTearDown(self):
        await self.a.disconnect()
        for p in self.patches:
            p.stop()
        self._tmp.cleanup()

    def test_hermes_still_routes_status_through_send_or_update_status(self):
        with open(os.path.join(HERMES_ROOT, 'gateway', 'run.py')) as f:
            src = f.read()
        self.assertRegex(src, r'getattr\(adapter, "send_or_update_status", None\)')
        with open(os.path.join(HERMES_ROOT, 'gateway', 'run_turn_progress.py')) as f:
            self.assertIn('_send_or_update_status_coro(ctx._status_adapter', f.read())

    async def test_status_lines_and_review_are_not_spoken(self):
        from gateway.warning_notifications import DiagnosticText
        await _gateway_status_send(self.a, 'ride', 'lifecycle', '\U0001f9e0 Hindsight — recalled 3 memories')
        await _gateway_status_send(self.a, 'ride', 'lifecycle', DiagnosticText(
            '⚠️ Empty response from model — retrying (1/3) in 5s'))
        for text in ("\U0001f4be Self-improvement review: Skill 'hermes-agent' patched", '\U0001f4be Memory updated'):
            r = await self.a.send('ride', text, metadata={'_interim_send': True})   # the review's public metadata
            self.assertTrue(r.success)
        self.assertEqual(self.said, [])
        notes = [rec for rec in read_jsonl(os.path.join(self._tmp.name, 'plugin-data', 'hermes-ride', 'logs',
                                                        'turns.jsonl')) if rec.get('event') == 'internal_notice']
        self.assertEqual([n['kind'] for n in notes], ['status', 'status', 'review', 'review'])
        self.assertTrue(all('text' not in n and 'reply' not in n for n in notes))   # never the text itself

    async def test_answers_interim_lines_and_errors_are_spoken(self):
        await self.a.send('ride', 'Let me check the forecast.', metadata={'_interim_send': True})
        await self.a.send('ride', 'Tomorrow is sunny, high of 24.')
        await self.a.send('ride', '⚠️ Sorry, the model provider failed. Try again in a minute.')
        await self.a.send('ride', 'Saving to disk \U0001f4be is done.')     # glyph not at the start: an answer
        await self.a.send('ride', '\U0001f4be Saved.')                       # glyph, but a final answer: spoken
        self.assertEqual(len(self.said), 5)

    # ---- catalog review item 3: classified from public send metadata only (no producer inspection, no stack walk)
    def test_review_rule_reads_only_metadata_and_text(self):
        self.assertEqual(adapter._notice_kind({'_interim_send': True}, '\U0001f4be Memory updated'), 'review')
        self.assertEqual(adapter._notice_kind({'_interim_send': True}, '  \U0001f4be Memory updated'), 'review')
        self.assertIsNone(adapter._notice_kind({'_interim_send': True}, 'Memory updated'))   # known gap: spoken
        self.assertIsNone(adapter._notice_kind(None, '\U0001f4be Memory updated'))
        self.assertIsNone(adapter._notice_kind({}, '\U0001f4be Memory updated'))
        with open(adapter.__file__, encoding='utf-8') as f:
            src = f.read()
        for gone in ('_getframe', 'co_consts', 'co_qualname', '_make_bg_review_callbacks', 'markcoroutinefunction'):
            self.assertNotIn(gone, src)

    def test_the_review_still_arrives_as_an_interim_send(self):    # the metadata the rule reads, pinned in core
        with open(os.path.join(HERMES_ROOT, 'gateway', 'run.py')) as f:
            src = f.read()
        self.assertIn('merged["_interim_send"] = True', src)


@unittest.skipIf(adapter is None, SKIP or '')
class LifecycleHermesEngine(Lifecycle):
    engine = 'hermes'

    async def test_streaming_handle_round_trip(self):
        from gateway.platforms.base import AudioFormat
        self.assertTrue(await self.a.connect())
        core = self.a.core
        stream = {'turn': None}
        calls = []
        core.pcm_begin = lambda r, c, w: calls.append(('begin', r, c, w)) or stream
        core.pcm_write = lambda s, chunk: calls.append(('write', len(chunk)))
        core.pcm_end = lambda s, flush=True: calls.append(('end', flush))
        h = await self.a.begin_streaming_tts('ride', AudioFormat(sample_rate=24000))
        await self.a.write_streaming_tts(h, b'\x00' * 480)
        await self.a.finish_streaming_tts(h)
        await self.a.abort_streaming_tts(h, error='late')      # idempotent after finish
        self.assertEqual(calls, [('begin', 24000, 1, 2), ('write', 480), ('end', True)])


class _Runner:
    """The gateway runner as far as the base adapter's own ``build_source`` asks it (the plugin calls nothing on it)."""
    def _profile_name_for_source(self, source, adapter_profile=None):
        return adapter_profile


class _Gateway:
    """Fake gateway behind ``handle_message``, as far as the phone's reset uses it. Like the base adapter it returns
    at once and works in a task. An inbound ``/new`` runs the gateway's own slash handling: when ``confirm`` is on it
    first registers a confirmation in the real ``tools.slash_confirm`` and asks the adapter's ``send_slash_confirm``
    (text fallback through ``send()`` if refused); the reset itself switches the lane to S2, fires the public
    ``on_session_reset`` hook off the loop, and the banner goes back through ``send()`` as a reply to the event."""
    def __init__(self, a, order):
        self.a, self.order = a, order
        self.ids = {'agent:main:ride:dm:ride': 'S1'}
        self.events, self.tasks, self.choices = [], set(), []
        self.fail = self.confirm = self.silent = False
        self.hook_platform = 'ride'
        self.card = 'reply'                              # the agent's answer to the card request: reply/silent/fail
        self.card_seen = []                              # (session the card turn ran in, quiet flags) per card turn

    async def handle_message(self, event):
        self.events.append(event)
        t = asyncio.ensure_future(self._run(event))
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)

    async def _run(self, event):
        import functools
        if event.text != '/new':
            await self._card(event)
            return
        key = self.a._event_session_key(event)

        async def execute():
            self.order.append('new')
            if self.silent:
                return None
            if self.fail:
                return '\u274c Reset failed: store locked'
            old, self.ids[key] = self.ids.get(key), 'S2'
            await asyncio.get_running_loop().run_in_executor(None, functools.partial(
                adapter._on_session_reset, session_id='S2', reason='new_session', platform=self.hook_platform,
                old_session_id=old, new_session_id='S2'))
            return 'Session reset! (banner the rider must not hear)'

        if self.confirm:
            from tools import slash_confirm

            async def handler(choice):
                self.choices.append(choice)
                return await execute() if choice in ('once', 'always') else 'Cancelled.'
            slash_confirm.register(key, 'c7', 'new', handler, authority={})
            r = await self.a.send_slash_confirm(chat_id=event.source.chat_id, title='/new', message='Confirm /new?',
                                                session_key=key, confirm_id='c7')
            if not r.success:
                await self.a.send(event.source.chat_id, 'Reply /approve to confirm /new', reply_to=event.message_id)
            return
        reply = await execute()
        if reply:
            await self.a.send(event.source.chat_id, reply, reply_to=event.message_id)


    async def _card(self, event):
        """The agent's turn for the Ride Summary card request: it answers with the card (a reply to the event, which
        the real gateway also stores in the session), or never answers, or fails."""
        from gateway.platforms.base import AudioFormat
        from gateway.platforms.event import ProcessingOutcome
        if not event.text.startswith('[Ride]'):
            return
        self.order.append('card')
        key = self.a._event_session_key(event)
        self.card_seen.append((self.ids.get(key), self.a.supports_streaming_tts('ride', AudioFormat()),
                               self.a._should_auto_tts_for_chat('ride')))
        if self.card == 'silent':
            return
        if self.card == 'reply':
            card = event.text.split('-----\n', 1)[1].rsplit('\n-----', 1)[0]
            await self.a.send(event.source.chat_id, card, reply_to=event.message_id)
            await self.a.send(event.source.chat_id, card)          # an unanchored send in the card turn: quiet too
        await self.a.on_processing_complete(event, ProcessingOutcome.SUCCESS if self.card == 'reply'
                                            else ProcessingOutcome.FAILURE)


@unittest.skipIf(adapter is None, SKIP or '')
class ResetLane(unittest.IsolatedAsyncioTestCase):
    """WP6 (D5, P6) through the adapter: the phone's {t:'reset'} on the real page socket -> interrupt the lane's turn
    (cancel_session_processing) -> an ordinary inbound /new (handle_message) -> the on_session_reset hook -> RideCore
    state reset -> {t:'reset_done'}. Catalog review items 1 and 2: no private runner calls, nothing written into the
    old session."""

    engine = 'direct'

    async def asyncSetUp(self):
        await Lifecycle.asyncSetUp(self)               # the same adapter, secrets and data dir as Lifecycle
        self.order = []
        self.cancels = []

        async def cancel(key, **kw):
            self.order.append('interrupt')
            self.cancels.append((key, kw))
            if getattr(self, 'cancel_fails', False):
                raise RuntimeError('task stuck')
        self.a.cancel_session_processing = cancel
        self.a.gateway_runner = _Runner()
        self.gw = _Gateway(self.a, self.order)
        self.a.handle_message = self.gw.handle_message
        self.assertTrue(await self.a.connect())
        real_reset = self.a.core.reset_state

        def reset_state():
            self.order.append('state')
            return real_reset()
        self.a.core.reset_state = reset_state
        self.said = []

        async def reply_text(text, speak=True):
            self.said.append(text)
            return True
        self.a.core.reply_text = reply_text

    async def page(self):
        from aiohttp import ClientSession
        self.http = ClientSession()
        port = self.a.server.port
        ws = await self.http.ws_connect(f'ws://127.0.0.1:{port}/ws', headers={'Cookie': 'rk=' + SECRETS['RIDE_ACCESS_KEY']})
        hello = await ws.receive_json(timeout=5)
        return ws, hello['epoch']

    async def asyncTearDown(self):
        for t in list(self.gw.tasks):
            t.cancel()
        if getattr(self, 'http', None) is not None:
            await self.http.close()
        await Lifecycle.asyncTearDown(self)

    async def answer(self, ws, timeout=5.0):
        while True:
            m = await ws.receive_json(timeout=timeout)
            if m.get('t') in ('reset_done', 'reset_failed'):
                self.order.append(m['t'])
                return m

    def resets(self):
        return [r for r in read_jsonl(os.path.join(self._tmp.name, 'plugin-data', 'hermes-ride', 'logs', 'turns.jsonl'))
                if r.get('event') in ('reset', 'reset_refused')]

    async def reset(self):
        ws, epoch = await self.page()
        await ws.send_json({'t': 'reset', 'epoch': epoch})
        return await self.answer(ws)

    async def test_order_interrupt_new_state_done(self):
        m = await self.reset()
        self.assertEqual(m['t'], 'reset_done')
        self.assertEqual(self.order, ['interrupt', 'new', 'state', 'reset_done'])
        self.assertEqual(self.cancels, [('agent:main:ride:dm:ride', {'release_guard': True, 'discard_pending': True})])
        ev = self.gw.events[0]                           # an ordinary inbound /new, for the Ride lane, no title
        self.assertEqual((ev.text, ev.get_command(), ev.get_command_args(), ev.source.chat_id, ev.source.user_id,
                          ev.source.chat_type), ('/new', 'new', '', 'ride', 'rider', 'dm'))
        self.assertEqual(self.said, [])                  # the /new banner is never spoken
        r = self.resets()
        self.assertEqual([(x['event'], x['ok'], x['old'], x['new']) for x in r], [('reset', True, 'S1', 'S2')])
        self.assertEqual(self.gw.ids['agent:main:ride:dm:ride'], 'S2')

    def test_the_reset_waits_fit_inside_the_cores_limit(self):
        worst = 5.0 + self.a._card_wait_s + 5.0 + self.a._reset_wait_s
        self.assertGreaterEqual(self.a._reset_wait_s, 30.0)          # the gateway's /new cleanup can take 30 s
        self.assertLess(worst, importlib.import_module('hermes_ride_pkg.ride_core').DEFAULTS['reset_timeout_s'])

    async def test_the_page_hears_resetting_first(self):   # so it waits for the result instead of 5 s
        ws, epoch = await self.page()
        await ws.send_json({'t': 'reset', 'epoch': epoch})
        seen = []
        while not seen or seen[-1] not in ('reset_done', 'reset_failed'):
            m = await ws.receive_json(timeout=5)
            if m.get('t') in ('resetting', 'reset_done', 'reset_failed'):
                seen.append(m['t'])
                self.assertEqual(m['epoch'], epoch)
        self.assertEqual(seen, ['resetting', 'reset_done'])

    async def test_the_gateways_confirm_for_this_reset_is_answered_once(self):
        self.gw.confirm = True                           # approvals.destructive_slash_confirm on (Hermes's default)
        m = await self.reset()
        self.assertEqual(m['t'], 'reset_done')
        self.assertEqual(self.gw.choices, ['once'])      # never "always": the rider's setting is not changed
        self.assertEqual(self.order, ['interrupt', 'new', 'state', 'reset_done'])
        self.assertEqual(self.said, [])                  # neither the confirm prompt nor the banner is spoken
        self.assertEqual([(x['ok'], x['new']) for x in self.resets()], [(True, 'S2')])

    async def test_other_confirms_are_left_to_the_gateways_text_prompt(self):
        r = await self.a.send_slash_confirm(chat_id='ride', title='/new', message='Confirm /new?',
                                            session_key='agent:main:ride:dm:ride', confirm_id='c1')
        self.assertFalse(r.success)                      # no phone reset waiting: not answered for the rider
        self.a._reset_waiting = asyncio.get_running_loop().create_future()
        r = await self.a.send_slash_confirm(chat_id='ride', title='/undo', message='Confirm /undo?',
                                            session_key='agent:main:ride:dm:ride', confirm_id='c2')
        self.assertFalse(r.success)                      # only /new, even during a reset
        self.a._reset_waiting = None

    async def test_stale_epoch_runs_nothing(self):
        ws, epoch = await self.page()
        await ws.send_json({'t': 'reset', 'epoch': epoch + '0'})
        await ws.send_json({'t': 'reset'})
        for _ in range(100):
            if len(self.resets()) == 2:
                break
            await asyncio.sleep(0.02)
        self.assertEqual(self.order, [])
        self.assertEqual([x['why'] for x in self.resets()], ['stale_epoch', 'stale_epoch'])
        self.assertEqual(self.gw.ids['agent:main:ride:dm:ride'], 'S1')

    async def test_interrupt_failure_stops_before_new(self):
        self.cancel_fails = True
        m = await self.reset()
        self.assertEqual((m['t'], m['step']), ('reset_failed', 'interrupt'))
        self.assertEqual(self.order, ['interrupt', 'state', 'reset_failed'])   # the lane is freed, /new never ran
        self.assertEqual(self.gw.events, [])
        self.assertEqual(self.gw.ids['agent:main:ride:dm:ride'], 'S1')   # old session as it was

    async def test_new_failure_is_reported_and_not_spoken(self):
        self.gw.fail = True                              # the gateway answers /new with an error, no reset hook
        m = await self.reset()
        self.assertEqual((m['t'], m['step']), ('reset_failed', 'new'))
        self.assertEqual(self.order, ['interrupt', 'new', 'state', 'reset_failed'])
        self.assertEqual(self.said, [])
        self.assertEqual([(x['ok'], x['step']) for x in self.resets()], [(False, 'new')])
        self.assertEqual(self.gw.ids['agent:main:ride:dm:ride'], 'S1')

    async def test_no_answer_from_the_gateway_times_out_as_new(self):
        self.gw.silent = True
        self.a._reset_wait_s = 0.3
        m = await self.reset()
        self.assertEqual((m['t'], m['step']), ('reset_failed', 'new'))
        self.assertIsNone(self.a._reset_waiting)

    async def test_a_reset_hook_from_another_platform_is_not_this_reset(self):
        self.gw.hook_platform = 'telegram'               # someone's /new on Telegram during the phone's reset
        self.a._reset_wait_s = 0.5
        m = await self.reset()
        self.assertEqual((m['t'], m['step']), ('reset_failed', 'new'))   # its banner reply is still not spoken
        self.assertEqual(self.said, [])

    async def test_no_gateway_runner_interrupts_nothing(self):
        self.a.gateway_runner = None
        m = await self.reset()
        self.assertEqual((m['t'], m['step']), ('reset_failed', 'unsupported'))
        self.assertEqual(self.order, ['state', 'reset_failed'])

    async def test_ordinary_replies_are_still_spoken_after_a_reset(self):
        await self.reset()
        await self.a.send('ride', 'Fresh start. Where are we heading?', reply_to='ride-x-t1')
        self.assertEqual(self.said, ['Fresh start. Where are we heading?'])

    # ---- R7: the new session is titled Ride-YYYY-MM-DD-HHMM (local time), through an ordinary /title (public path)
    async def test_the_new_session_gets_a_ride_date_time_title(self):
        import re
        m = await self.reset()
        self.assertEqual(m['t'], 'reset_done')
        for _ in range(100):
            if len(self.gw.events) >= 2:
                break
            await asyncio.sleep(0.02)
        titles = [e for e in self.gw.events if e.text.startswith('/title')]
        self.assertEqual(len(titles), 1)
        ev = titles[0]
        self.assertEqual((ev.get_command(), ev.source.chat_id, ev.source.chat_type), ('title', 'ride', 'dm'))
        self.assertRegex(ev.get_command_args(), r'^Ride-\d{4}-\d{2}-\d{2}-\d{4}$')
        self.assertIn(ev.message_id, [r[0] for r in self.a._title_ids])   # its reply ("Title set") is never spoken
        await self.a.send('ride', 'Session title set: ' + ev.get_command_args(), reply_to=ev.message_id)
        self.assertEqual(self.said, [])
        self.assertEqual(self.order, ['interrupt', 'new', 'state', 'reset_done'])

    async def test_a_failed_reset_titles_nothing(self):
        self.gw.fail = True
        await self.reset()
        await asyncio.sleep(0.2)
        self.assertEqual([e for e in self.gw.events if e.text.startswith('/title')], [])

    async def test_a_title_already_taken_is_retried_with_a_suffix(self):   # two resets in one minute
        await self.reset()
        for _ in range(100):
            if any(e.text.startswith('/title') for e in self.gw.events):
                break
            await asyncio.sleep(0.02)
        (ev,) = [e for e in self.gw.events if e.text.startswith('/title')]
        first = ev.get_command_args()
        await self.a.send('ride', f"Title '{first}' is already in use by session x", reply_to=ev.message_id)
        for _ in range(100):
            if len([e for e in self.gw.events if e.text.startswith('/title')]) >= 2:
                break
            await asyncio.sleep(0.02)
        titles = [e.get_command_args() for e in self.gw.events if e.text.startswith('/title')]
        self.assertEqual(titles, [first, first + '-2'])
        self.assertEqual(self.said, [])

    def test_the_title_uses_local_time(self):
        import datetime
        when = datetime.datetime(2026, 11, 30, 8, 42, tzinfo=datetime.timezone.utc)
        tz = datetime.timezone(datetime.timedelta(hours=11))
        self.assertEqual(adapter.ride_session_title(when, tz), 'Ride-2026-11-30-1942')

    # ---- 0.4.1 (catalog rule 9): the title's local time is the phone's clock, not Hermes's private hermes_time
    def test_the_title_uses_the_phones_utc_offset(self):
        import datetime
        when = datetime.datetime(2026, 11, 30, 8, 42, tzinfo=datetime.timezone.utc)
        self.assertEqual(adapter.ride_session_title(when, adapter.rider_tz(660)), 'Ride-2026-11-30-1942')   # UTC+11
        self.assertEqual(adapter.ride_session_title(when, adapter.rider_tz(-300)), 'Ride-2026-11-30-0342')  # UTC-5
        self.assertEqual(adapter.ride_session_title(when, adapter.rider_tz(330)), 'Ride-2026-11-30-1412')   # UTC+5:30

    def test_no_or_a_bad_phone_offset_falls_back_to_the_host_clock(self):
        import datetime
        for bad in (None, '660', 841, -841, 1.5, True, float('nan')):
            self.assertIsNone(adapter.rider_tz(bad), bad)
        when = datetime.datetime(2026, 11, 30, 8, 42, tzinfo=datetime.timezone.utc)
        self.assertEqual(adapter.ride_session_title(when, None), when.astimezone().strftime('Ride-%Y-%m-%d-%H%M'))

    async def test_the_new_session_is_titled_in_the_phones_local_time(self):
        import datetime
        ws, epoch = await self.page()
        await ws.send_json({'t': 'hello', 'v': 2, 'ua': 'test', 'caps': {'wake': 'transcript', 'stt': 'phone'},
                            'tzo': 660})
        await asyncio.sleep(0.05)
        self.assertEqual(self.a.core.rider_tzo, 660)
        fixed = datetime.datetime(2026, 11, 30, 8, 42, tzinfo=datetime.timezone.utc)
        real = adapter.ride_session_title
        with mock.patch.object(adapter, 'ride_session_title', lambda when=None, tz=None: real(when or fixed, tz)):
            await ws.send_json({'t': 'reset', 'epoch': epoch})
            m = await self.answer(ws)
            self.assertEqual(m['t'], 'reset_done')
            for _ in range(100):
                if any(e.text.startswith('/title') for e in self.gw.events):
                    break
                await asyncio.sleep(0.02)
        (ev,) = [e for e in self.gw.events if e.text.startswith('/title')]
        self.assertEqual(ev.get_command_args(), 'Ride-2026-11-30-1942')

    async def test_a_bad_offset_in_the_hello_is_ignored(self):
        ws, epoch = await self.page()
        for bad in ('660', 5000, None, [660]):
            await ws.send_json({'t': 'hello', 'v': 2, 'ua': 'test', 'caps': {}, 'tzo': bad})
        await asyncio.sleep(0.05)
        self.assertIsNone(self.a.core.rider_tzo)

    async def test_a_later_hello_without_an_offset_keeps_the_known_one(self):
        ws, epoch = await self.page()
        await ws.send_json({'t': 'hello', 'v': 2, 'ua': 'test', 'caps': {}, 'tzo': 660})
        await ws.send_json({'t': 'hello', 'v': 2, 'ua': 'test', 'caps': {}})
        await ws.send_json({'t': 'hello', 'v': 2, 'ua': 'test', 'caps': {}, 'tzo': '600'})
        await asyncio.sleep(0.05)
        self.assertEqual(self.a.core.rider_tzo, 660)

    # ---- R7: cron deliveries never reach the helmet
    async def test_a_cron_delivery_is_not_spoken(self):
        r = await self.a.send('ride', 'UFC odds snapshot: 14 fights, 3 moved', metadata={'job_id': 'j1', 'notify': True})
        self.assertTrue(r.success)                                # delivered as far as the scheduler knows: no retry
        self.assertEqual(self.said, [])
        notes = [x for x in read_jsonl(os.path.join(self._tmp.name, 'plugin-data', 'hermes-ride', 'logs',
                                                    'turns.jsonl')) if x.get('event') == 'internal_notice']
        self.assertEqual([n['kind'] for n in notes], ['cron'])
        await self.a.send('ride', 'An ordinary reply.')
        self.assertEqual(self.said, ['An ordinary reply.'])

    # 0.4.1 (catalog rule 9): no cron.jobs lookup. A job is known to be for Ride when it was created or updated by
    # the agent's cronjob tool (public post_tool_call hook: args + result) with a Ride target, or with deliver
    # 'origin' from a Ride session. Unknown ids stay silent.
    def cron_tool(self, action, result, args=None, ride=True, tool='cronjob_manage'):
        import json, weakref
        sid = 's-ride-cron' if ride else 's-desktop-cron'
        if ride:
            adapter._RIDE_SESSIONS[sid] = weakref.ref(self.a)
        adapter._on_post_tool_call(tool_name=tool, args=dict(args or {}, action=action),
                                   result=json.dumps(result), session_id=sid, turn_id='t1', status='ok')

    def created(self, jid, deliver):
        return {'success': True, 'job_id': jid, 'name': jid, 'deliver': deliver,
                'job': {'job_id': jid, 'name': jid, 'deliver': deliver}}

    async def test_a_cron_the_rider_set_up_from_ride_is_spoken(self):   # 'remind me in 20 minutes' on the bike
        self.cron_tool('create', self.created('mine', 'origin'), {'deliver': 'origin'})
        self.cron_tool('create', self.created('aimed', 'ride:ride'), ride=False)     # aimed at Ride from anywhere
        self.cron_tool('create', self.created('both', 'telegram,ride'), ride=False, tool='cronjob')
        self.cron_tool('create', self.created('fan', 'origin,all'), ride=False)      # fan-out from Telegram
        self.cron_tool('create', self.created('desk', 'origin'), ride=False)         # origin is the Desktop
        for jid in ('mine', 'aimed', 'both', 'fan', 'desk', 'never-seen'):
            await self.a.send('ride', f'Job {jid}.', metadata={'job_id': jid})
        self.assertEqual(self.said, ['Job mine.', 'Job aimed.', 'Job both.'])

    async def test_a_ride_session_fan_out_is_still_silent(self):
        self.cron_tool('create', self.created('fan', 'all'), {'deliver': 'all'})
        await self.a.send('ride', 'Odds table.', metadata={'job_id': 'fan'})
        self.assertEqual(self.said, [])

    async def test_a_removed_or_repointed_job_is_forgotten(self):
        self.cron_tool('create', self.created('a', 'origin'))
        self.cron_tool('create', self.created('b', 'ride'))
        self.cron_tool('remove', {'success': True, 'removed_job': {'id': 'a', 'name': 'a'}}, {'job_id': 'a'})
        self.cron_tool('update', {'success': True, 'job': {'job_id': 'b', 'deliver': 'all'}}, {'job_id': 'b',
                                                                                              'deliver': 'all'})
        await self.a.send('ride', 'A.', metadata={'job_id': 'a'})
        await self.a.send('ride', 'B.', metadata={'job_id': 'b'})
        self.assertEqual(self.said, [])

    async def test_an_update_keeps_or_learns_a_ride_job(self):
        self.cron_tool('create', self.created('k', 'origin'))
        self.cron_tool('update', {'success': True, 'job': {'job_id': 'k', 'deliver': 'origin'}}, {'job_id': 'k',
                       'schedule': 'every 2h'}, ride=False)                    # a schedule change from the desk
        self.cron_tool('update', {'success': True, 'job': {'job_id': 'old', 'deliver': 'origin,ride'}},
                       {'job_id': 'old', 'deliver': 'origin,ride'}, ride=False)   # an old job re-saved for Ride
        self.cron_tool('update', {'success': True, 'job': {'job_id': 'o2', 'deliver': 'origin'}},
                       {'job_id': 'o2'})          # an unknown origin job: its origin can't be read publicly
        for jid in ('k', 'old', 'o2'):
            await self.a.send('ride', f'Job {jid}.', metadata={'job_id': jid})
        self.assertEqual(self.said, ['Job k.', 'Job old.'])

    async def test_failed_or_foreign_tool_results_learn_nothing(self):
        import json
        self.cron_tool('create', {'success': False, 'error': 'bad schedule', 'job_id': 'x'})
        self.cron_tool('create', self.created('y', 'ride'), tool='todo_list')
        adapter._on_post_tool_call(tool_name='cronjob_manage', args={'action': 'create'}, result='not json',
                                   session_id='s-ride-cron')
        adapter._on_post_tool_call(tool_name='cronjob_manage', args=None, result=None, session_id='s-ride-cron')
        adapter._on_post_tool_call(tool_name='cronjob_manage', args={'action': 'create'},
                                   result=json.dumps(['x']), session_id='s-ride-cron')
        for jid in ('x', 'y'):
            await self.a.send('ride', f'Job {jid}.', metadata={'job_id': jid})
        self.assertEqual(self.said, [])

    async def test_known_ride_jobs_survive_a_restart(self):
        self.cron_tool('create', self.created('keep', 'origin'))
        path = os.path.join(self._tmp.name, 'plugin-data', 'hermes-ride', 'cron_ride_jobs.json')
        self.assertTrue(os.path.isfile(path))
        import json
        with open(path) as f:
            self.assertEqual(json.load(f)['jobs'], ['keep'])
        self.assertTrue(adapter._cron_meant_for_ride('keep'))      # read from the file on every delivery
        self.assertFalse(adapter._cron_meant_for_ride('other'))

    async def test_an_unreadable_job_list_is_never_overwritten(self):   # review: a bad read must not wipe it
        self.cron_tool('create', self.created('keep', 'ride'))
        path = os.path.join(self._tmp.name, 'plugin-data', 'hermes-ride', 'cron_ride_jobs.json')
        with open(path, 'w') as f:
            f.write('{"jobs": ["keep"')                            # torn by someone else
        self.cron_tool('create', self.created('new', 'ride'))
        with open(path) as f:
            self.assertEqual(f.read(), '{"jobs": ["keep"')
        self.assertFalse(adapter._cron_meant_for_ride('keep'))     # unreadable = silent, no exception
        await self.a.send('ride', 'Job keep.', metadata={'job_id': 'keep'})
        self.assertEqual(self.said, [])
        left = [n for n in os.listdir(os.path.dirname(path)) if n.endswith('.tmp')]
        self.assertEqual(left, [])

    async def test_a_cron_call_that_changes_nothing_writes_nothing(self):
        path = os.path.join(self._tmp.name, 'plugin-data', 'hermes-ride', 'cron_ride_jobs.json')
        self.cron_tool('create', self.created('desk', 'origin'), ride=False)   # not Ride's, not known: no file
        self.cron_tool('remove', {'success': True, 'removed_job': {'id': 'desk'}}, {'job_id': 'desk'}, ride=False)
        self.assertFalse(os.path.exists(path))
        self.cron_tool('create', self.created('k', 'ride'))
        before = os.stat(path).st_mtime_ns
        import time; time.sleep(0.01)
        self.cron_tool('update', {'success': True, 'job': {'job_id': 'k', 'deliver': 'ride'}}, {'job_id': 'k'})
        self.assertEqual(os.stat(path).st_mtime_ns, before)

    async def test_a_silenced_crons_audio_is_not_played(self):   # MEDIA: attachments carry no job_id
        path = os.path.join(self._tmp.name, 'odds.mp3')
        with open(path, 'wb') as f:
            f.write(b'ID3' + b'\0' * 64)
        sent = []
        orig = self.a.core.audio_segment
        async def seg(data, mime):
            sent.append(mime); return await orig(data, mime)
        self.a.core.audio_segment = seg
        await self.a.send('ride', 'Odds table.', metadata={'job_id': 'gone'})
        r = await self.a.send_voice('ride', path, metadata={'notify': True})
        self.assertTrue(r.success)
        self.assertEqual(sent, [])

    # ---- the Ride Summary card: the agent's own reply in the old session, just before the /new (public path)
    def prompt_logs(self):
        return [r for r in read_jsonl(os.path.join(self._tmp.name, 'plugin-data', 'hermes-ride', 'logs', 'turns.jsonl'))
                if r.get('event') == 'summary_prompt']

    async def test_the_card_is_the_old_sessions_last_reply_before_new(self):
        self.a.core.session_turns = 1                    # the rider talked in this session
        m = await self.reset()
        self.assertEqual(m['t'], 'reset_done')
        self.assertEqual(self.order, ['interrupt', 'card', 'new', 'state', 'reset_done'])
        self.assertEqual(self.gw.card_seen, [('S1', False, False)])   # ran in the OLD session, no Hermes TTS for it
        req = self.gw.events[0]
        self.assertEqual((req.source.chat_id, req.source.user_id, req.get_command()), ('ride', 'rider', None))
        self.assertTrue(req.text.startswith('[Ride] The rider held the reset bar'))
        self.assertIn('**Ride summary available.** Want it?', req.text)
        widget = re.search(r'::preview\{file="([^"]+)"\}', req.text).group(1)
        with open(widget, encoding='utf-8') as f:
            page = f.read()
        self.assertIn('data-hermes-send=', page)
        self.assertIn('Yes, make the summary', page)
        self.assertIn('No ride summary, thanks.', page)
        self.assertEqual(self.gw.events[1].text, '/new')
        self.assertEqual(self.said, [])                  # neither the card nor the banner is spoken
        self.assertEqual([(x['ok'], x['rides']) for x in self.prompt_logs()], [(True, 0)])
        self.assertEqual(self.a.core.session_turns, 0)   # the new session starts clean
        self.assertFalse(self.a._quiet)
        await self.a.send('ride', 'Fresh start.', reply_to='ride-x-t9')
        self.assertEqual(self.said, ['Fresh start.'])    # quiet ends with the card turn

    async def test_a_card_turn_that_never_ends_is_cancelled_and_the_reset_goes_on(self):
        self.a.core.session_turns = 1
        self.gw.card = 'silent'
        self.a._card_wait_s = 0.3
        m = await self.reset()
        self.assertEqual(m['t'], 'reset_done')
        self.assertEqual(self.order, ['interrupt', 'card', 'interrupt', 'new', 'state', 'reset_done'])
        self.assertEqual([(x['ok'], x['why']) for x in self.prompt_logs()], [(False, 'timeout')])
        self.assertIsNone(self.a._card_waiting)

    async def test_a_failed_card_turn_never_blocks_the_reset(self):
        self.a.core.session_turns = 1
        self.gw.card = 'fail'
        m = await self.reset()
        self.assertEqual(m['t'], 'reset_done')
        self.assertEqual(self.order, ['interrupt', 'card', 'new', 'state', 'reset_done'])
        self.assertEqual([(x['ok'], x['why']) for x in self.prompt_logs()], [(False, 'turn_failed')])

    async def test_no_card_for_a_session_without_turns_or_with_the_setting_off(self):
        await self.reset()                               # session_turns 0: nothing to summarise
        self.a.core.session_turns = 1
        self.a._summary_prompt = False
        await self.reset()
        self.assertNotIn('card', self.order)
        self.assertEqual(self.prompt_logs(), [])

    def test_summary_yes_prompt_has_the_three_parts_and_no_names(self):
        text = adapter.summary_yes_prompt(['/x/ride-1.jsonl'], '/x/poster.html')
        self.assertIn(adapter.ride_character_tool_path(), text)
        self.assertTrue(adapter.ride_character_tool_path().endswith(os.path.join('tools', 'ride_character.py')))
        for part in ('1. **Ride character**', '2. **The ride**', '3. **Ideas / Fix / Maintain**'):
            self.assertIn(part, text)
        self.assertIn('--rides-dir', text)
        self.assertIn('baseline', text.lower())
        self.assertIn('nothing to any file', text)
        self.assertNotIn('poster', text.lower())
        self.assertNotIn('::preview', text)
        self.assertNotIn('Mar' + 'tin', text)                                  # the public repo says "the rider"
        self.assertIn('the rider', text)
        none = adapter.summary_yes_prompt([], None)
        self.assertIn('no telemetry', none.lower())
        self.assertIn('parts 2 and 3', none)

    def test_no_private_runner_api_and_no_write_into_another_session(self):   # catalog review items 1 and 2
        with open(adapter.__file__, encoding='utf-8') as f:
            src = f.read()
        for gone in ('_handle_reset_command', '_session_key_for_source', '_session_model_override', 'peek_session_id',
                     'append_to_transcript', 'async_session_store', 'session_store', 'mirror_to_session'):
            self.assertNotIn(gone, src)

    async def test_the_gateway_still_has_what_the_reset_uses(self):   # the public surfaces P6 relies on
        import inspect as _inspect
        from gateway.platforms.base import BasePlatformAdapter, _reply_anchor_for_event
        sig = _inspect.signature(BasePlatformAdapter.cancel_session_processing)
        self.assertIn('release_guard', sig.parameters)
        self.assertIn('discard_pending', sig.parameters)
        self.assertEqual(list(_inspect.signature(BasePlatformAdapter.send_slash_confirm).parameters)[1:6],
                         ['chat_id', 'title', 'message', 'session_key', 'confirm_id'])
        from tools import slash_confirm
        self.assertEqual(list(_inspect.signature(slash_confirm.resolve).parameters)[:3],
                         ['session_key', 'confirm_id', 'choice'])
        from hermes_cli import plugins
        self.assertIn('on_session_reset', plugins.VALID_HOOKS)
        with open(os.path.join(HERMES_ROOT, 'gateway', 'slash_commands_session.py')) as f:
            src = f.read()
        self.assertIn('old_session_id=old_sid, new_session_id=new_sid', src)   # the hook names both sessions
        self.assertIn('platform=source.platform.value', src)
        source = self.a.build_source(chat_id='ride', chat_name='Ride', chat_type='dm', user_id='rider',
                                     user_name='rider', message_id='ride-b-reset1')
        from gateway.platforms.event import MessageEvent, MessageType
        ev = MessageEvent(text='/new', message_type=MessageType.TEXT, source=source, message_id='ride-b-reset1')
        self.assertEqual(_reply_anchor_for_event(ev), 'ride-b-reset1')   # the banner is a reply to this event


@unittest.skipIf(adapter is None, SKIP or '')
class R5EchoSetting(unittest.TestCase):
    """R5: the empty-clip rule needs the gateway's transcript echo; read the same keys the gateway does."""

    def test_echo_setting(self):
        on = adapter.stt_echo_on
        self.assertTrue(on({}))
        self.assertFalse(on({'stt_echo_transcripts': False}))
        self.assertFalse(on({'stt': {'echo_transcripts': 'off'}}))
        self.assertTrue(on({'stt_echo_transcripts': True, 'stt': {'echo_transcripts': False}}))
        self.assertFalse(adapter.core_config({}, {'stt_echo_transcripts': False})['echo_transcripts'])
        self.assertTrue(adapter.core_config({}, {})['echo_transcripts'])


class R4Settings(unittest.TestCase):
    """Round 4, package 1: voice_mode and live_provider exist, with a default and a logged fallback."""

    def test_defaults(self):
        cfg = adapter.core_config({}, {})
        self.assertEqual((cfg['voice_mode'], cfg['live_provider']), ('chained', 'elevenlabs'))

    def test_known_values(self):
        cfg = adapter.core_config({'voice_mode': ' LIVE ', 'live_provider': 'OpenAI'}, {})
        self.assertEqual((cfg['voice_mode'], cfg['live_provider']), ('live', 'openai'))
        with mock.patch.dict(os.environ, {'RIDE_VOICE_MODE': 'live', 'RIDE_LIVE_PROVIDER': 'openai'}):
            cfg = adapter.core_config({}, {})
            self.assertEqual((cfg['voice_mode'], cfg['live_provider']), ('live', 'openai'))

    def test_unknown_values_fall_back_with_a_warning(self):
        with self.assertLogs('hermes_ride', 'WARNING') as logs:
            cfg = adapter.core_config({'voice_mode': 'duplex', 'live_provider': 'gemini'}, {})
        self.assertEqual((cfg['voice_mode'], cfg['live_provider']), ('chained', 'elevenlabs'))
        text = '\n'.join(logs.output)
        self.assertIn('voice_mode', text)
        self.assertIn('live_provider', text)

    def test_stt_engine_hermes_passes_through(self):
        self.assertEqual(adapter.core_config({'stt_engine': 'Hermes'}, {})['stt_engine'], 'hermes')

    def test_elevenlabs_agent_id(self):
        # R4-4: the ElevenLabs agent for live_provider elevenlabs (empty = live refused with 'config')
        self.assertEqual(adapter.core_config({}, {})['elevenlabs_agent_id'], '')
        self.assertEqual(adapter.core_config({'elevenlabs_agent_id': ' agent_abc '}, {})['elevenlabs_agent_id'],
                         'agent_abc')
        with mock.patch.dict(os.environ, {'RIDE_ELEVENLABS_AGENT_ID': 'agent_env'}):
            self.assertEqual(adapter.core_config({}, {})['elevenlabs_agent_id'], 'agent_env')

    def test_live_model_default_and_setting(self):
        # R4-3: empty = ride_live.DEFAULT_OPENAI_MODEL (gpt-realtime)
        self.assertEqual(adapter.core_config({}, {})['live_model'], '')
        self.assertEqual(adapter.core_config({'live_model': 'gpt-realtime-2.1'}, {})['live_model'], 'gpt-realtime-2.1')
        with mock.patch.dict(os.environ, {'RIDE_LIVE_MODEL': 'gpt-realtime-2'}):
            self.assertEqual(adapter.core_config({}, {})['live_model'], 'gpt-realtime-2')


@unittest.skipIf(adapter is None, SKIP or '')
class HermesStt(unittest.IsolatedAsyncioTestCase):
    """Round 4, package 1: a clip turn is an ordinary inbound VOICE MessageEvent (the Housemate shape), and the
    gateway's transcript echo for it is logged, never spoken."""
    engine = 'direct'
    asyncTearDown = Lifecycle.asyncTearDown

    async def asyncSetUp(self):
        await Lifecycle.asyncSetUp(self)
        self.cached = []

        async def cache(data, ext='.ogg'):
            path = os.path.join(self._tmp.name, f'clip{len(self.cached)}{ext}')
            with open(path, 'wb') as f:
                f.write(data)
            self.cached.append(path)
            return path
        self.patches.append(mock.patch.object(adapter, 'cache_audio_from_bytes_async', cache))
        self.patches[-1].start()

    async def test_submit_with_audio_builds_a_voice_event_with_the_cached_wav_and_channel_context(self):
        from gateway.platforms.event import MessageType
        self.assertTrue(await self.a.connect())
        import ride_logic as rl_
        wav = rl_.pcm_to_wav(b'\x01\x00' * 1600)
        turn = _Turn(3)
        await self.a._submit(turn, '', {'audio': [wav], 'context': '[Ride voice mode: x. Sensors: none]',
                                        'rider_text': '', 'sensors': None})
        (ev,) = self.events
        self.assertEqual(ev.message_type, MessageType.VOICE)
        self.assertEqual(ev.text, '')
        self.assertEqual(ev.media_urls, self.cached)
        self.assertEqual(ev.media_types, ['audio/wav'])
        self.assertEqual(ev.channel_context, '[Ride voice mode: x. Sensors: none]')
        with open(self.cached[0], 'rb') as f:
            self.assertEqual(f.read(), wav)
        self.assertEqual(ev.metadata, {})
        self.assertIs(self.a._event_turns[ev.message_id], turn)

    async def test_the_transcript_echo_of_a_clip_turn_is_not_spoken(self):
        self.assertTrue(await self.a.connect())
        got, said = [], []
        self.a.core.awaiting_transcript = lambda: True
        self.a.core.hermes_transcript = lambda text: got.append(text)

        async def reply_text(text, speak=True):
            said.append(text)
            return True
        self.a.core.reply_text = reply_text
        res = await self.a.send('ride', '\U0001f399️ "how fast am I going?"')
        self.assertTrue(res.success)
        self.assertEqual((got, said), (['how fast am I going?'], []))
        self.a.core.awaiting_transcript = lambda: False      # not a clip turn: an ordinary reply, spoken
        await self.a.send('ride', '\U0001f399️ "a quoted line"')
        self.assertEqual(said, ['\U0001f399️ "a quoted line"'])

    def test_the_public_surfaces_package_1_uses(self):
        import inspect as _inspect
        from gateway.platforms import base
        from gateway.platforms.event import MessageEvent
        self.assertTrue(_inspect.iscoroutinefunction(base.cache_audio_from_bytes_async))
        fields = {f.name for f in __import__('dataclasses').fields(MessageEvent)}
        self.assertTrue({'media_urls', 'media_types', 'channel_context'} <= fields)
        with open(os.path.join(HERMES_ROOT, 'locales', 'en.yaml'), encoding='utf-8') as f:
            en = f.read()
        self.assertIn('transcript_echo_short: "\U0001f399️ \\"{text}\\""', en)
        with open(os.path.join(HERMES_ROOT, 'gateway', 'run_inbound_transcription.py')) as f:
            src = f.read()
        self.assertIn('_echo_stt_transcripts(_echo_adapter', src)


if __name__ == '__main__':
    unittest.main()
