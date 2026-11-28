"""Round 4, packages 3 and 4: voice_mode live. The server mints the live credential (OpenAI ephemeral client secret,
ElevenLabs signed conversation URL) so no API key reaches the phone; the live model's ask_hermes tool call comes back
over the WebSocket and runs as an ordinary Ride turn whose reply text is the tool result (never spoken by Ride's own
TTS); sensor context goes as context updates. Fake OpenAI / ElevenLabs servers only."""
import asyncio
import json
import os
import sys
import unittest

from aiohttp import web
from aiohttp.test_utils import TestServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import FakeAgent, FakeElevenLabs, Phone, read_jsonl, start_core, stop_core, tmpdir  # noqa: E402
import ride_live  # noqa: E402

OPENAI_KEY = 'sk-test-openai-' + 'k' * 30
EL_KEY = 'test-elevenlabs-key'


class FakeProviders:
    """POST /v1/realtime/client_secrets (OpenAI) and GET /v1/convai/conversation/get-signed-url (ElevenLabs)."""

    def __init__(self):
        self.secrets, self.signed = [], []
        self.status = 200

    async def _secret(self, request):
        self.secrets.append({'auth': request.headers.get('Authorization'), 'body': await request.json()})
        if self.status != 200:
            return web.json_response({'error': {'message': 'quota ' + OPENAI_KEY}}, status=self.status)
        return web.json_response({'value': 'ek_test_' + 'e' * 24, 'expires_at': 1794000600})

    async def _signed(self, request):
        self.signed.append({'key': request.headers.get('xi-api-key'), 'query': dict(request.query)})
        if self.status != 200:
            return web.json_response({'detail': 'nope'}, status=self.status)
        return web.json_response({'signed_url': 'wss://api.elevenlabs.test/v1/convai/conversation?agent_id=a1&'
                                                'conversation_signature=sig' + 's' * 20})

    async def start(self):
        app = web.Application()
        app.router.add_post('/v1/realtime/client_secrets', self._secret)
        app.router.add_get('/v1/convai/conversation/get-signed-url', self._signed)
        self.srv = TestServer(app, host='127.0.0.1')
        await self.srv.start_server()
        return self

    def url(self):
        return str(self.srv.make_url('')).rstrip('/')


class LiveBase(unittest.IsolatedAsyncioTestCase):
    cfg = {'voice_mode': 'live', 'live_provider': 'openai'}
    secrets = {'OPENAI_API_KEY': OPENAI_KEY, 'ELEVENLABS_API_KEY': EL_KEY, 'ELEVENLABS_AGENT_ID': None}

    async def asyncSetUp(self):
        self._tmp = tmpdir()
        self.tmp = self._tmp.name
        self.prov = await FakeProviders().start()
        self.fake = await FakeElevenLabs().start()
        self.agent = FakeAgent(reply='Fuel is 12 km ahead, on the left.')
        cfg = {'openai_base_url': self.prov.url(), 'eleven_api_base_url': self.prov.url(), **self.cfg}
        self.srv, self.core, _ = await start_core(self.tmp, self.fake, self.agent,
                                                  secret=lambda n: self.secrets.get(n), **cfg)
        self.phone = await Phone(str(self.srv.make_url('')).rstrip('/'), caps={'wake': 'sherpa', 'stt': 'phone'}).connect()
        await self.phone.wait({'t': 'state', 's': 'listening'})

    async def asyncTearDown(self):
        await self.phone.close()
        await stop_core(self.srv, self.core)
        await self.fake.close()
        await self.prov.srv.close()
        self._tmp.cleanup()

    def log(self, event=None):
        recs = read_jsonl(os.path.join(self.tmp, 'logs', 'turns.jsonl'))
        return recs if event is None else [r for r in recs if r.get('event') == event]


class Hello(LiveBase):
    async def test_hello_names_the_mode_and_provider_and_no_key(self):
        cfg = self.phone.hello['cfg']
        self.assertEqual((cfg['voice_mode'], cfg['live_provider']), ('live', 'openai'))
        self.assertNotIn(OPENAI_KEY, json.dumps(self.phone.hello))


class Chained(LiveBase):
    cfg = {'voice_mode': 'chained'}

    async def test_live_start_in_chained_mode_is_refused(self):
        await self.phone.send({'t': 'live_start'})
        m = await self.phone.wait({'t': 'live_failed'})
        self.assertEqual(m['why'], 'off')
        self.assertEqual(self.prov.secrets, [])


class OpenAI(LiveBase):
    async def test_the_server_mints_an_ephemeral_client_secret_and_the_key_stays_here(self):
        await self.phone.send({'t': 'sensors', 'spd': 80.0, 'lean': 5.0})
        await self.phone.send({'t': 'live_start'})
        m = await self.phone.wait({'t': 'live'})
        self.assertEqual((m['provider'], m['token'], m['url']),
                         ('openai', 'ek_test_' + 'e' * 24, 'https://api.openai.com/v1/realtime/calls'))
        (req,) = self.prov.secrets
        self.assertEqual(req['auth'], f'Bearer {OPENAI_KEY}')
        s = req['body']['session']
        self.assertEqual((s['type'], s['model']), ('realtime', ride_live.DEFAULT_OPENAI_MODEL))
        self.assertEqual([t['name'] for t in s['tools']], ['ask_hermes'])
        self.assertIn('ask_hermes', s['instructions'])
        self.assertIn('faithfully', s['instructions'])
        self.assertIn('Sensors', s['instructions'])                # the sensor context, not a user turn
        self.assertNotIn(OPENAI_KEY, json.dumps(m))
        self.assertIn('ask_hermes', m['instructions'])           # the page re-sends them with each context update
        self.assertNotIn('Live ride context', m['instructions'])
        (ev,) = self.log('live')
        self.assertEqual((ev['provider'], ev['ok']), ('openai', True))
        with open(os.path.join(self.tmp, 'logs', 'turns.jsonl')) as f:
            dump = f.read()
        self.assertNotIn('ek_test_', dump)
        self.assertNotIn(OPENAI_KEY, dump)

    async def test_a_failure_backs_off_is_logged_once_and_says_so(self):
        self.prov.status = 429
        await self.phone.send({'t': 'live_start'})
        m = await self.phone.wait({'t': 'live_failed'})
        self.assertEqual(m['why'], 'provider')
        self.assertGreater(m['retry_in'], 0)
        self.assertTrue(m['notice'])                               # the page plays the status clip once
        await self.phone.send({'t': 'live_start'})
        m2 = await self.phone.wait(lambda x: x.get('t') == 'live_failed' and x is not m)
        self.assertEqual((m2['why'], m2['notice']), ('backoff', False))
        self.assertEqual(len(self.prov.secrets), 1)                # no second request while backing off
        with open(os.path.join(self.tmp, 'logs', 'turns.jsonl')) as f:
            self.assertNotIn(OPENAI_KEY, f.read())

    async def test_the_tool_call_is_an_ordinary_ride_turn_and_its_reply_text_the_result(self):
        await self.phone.send({'t': 'sensors', 'spd': 80.0})
        await self.phone.send({'t': 'live_start'})
        await self.phone.wait({'t': 'live'})
        await self.phone.send({'t': 'live_tool', 'id': 'call_1', 'name': 'ask_hermes',
                               'request': 'Where is the next fuel stop?'})
        res = await self.phone.wait({'t': 'live_result'})
        self.assertEqual((res['id'], res['text']), ('call_1', 'Fuel is 12 km ahead, on the left.'))
        ((turn, text, meta),) = self.agent.turns
        self.assertTrue(text.startswith('[Ride voice mode:'))
        self.assertIn('Where is the next fuel stop?', text)
        self.assertIn('Sensors', text)
        self.assertEqual(meta['rider_text'], 'Where is the next fuel stop?')
        await asyncio.sleep(0.3)
        self.assertEqual(self.fake.tts_texts, [])                  # the live model speaks, not Ride's TTS
        self.assertEqual(self.phone.of('audio'), [])
        self.assertEqual(self.phone.of('state', s='thinking'), [])  # no thinking tone over the live voice
        rec = [r for r in self.log('turn')]
        self.assertTrue(rec and rec[0]['live'] and rec[0]['text'] == 'Where is the next fuel stop?')

    async def test_a_bad_tool_call_is_dropped(self):
        await self.phone.send({'t': 'live_start'})
        await self.phone.wait({'t': 'live'})
        await self.phone.send({'t': 'live_tool', 'id': 'c', 'name': 'rm_rf', 'request': 'x'})
        await self.phone.send({'t': 'live_tool', 'id': 'c2', 'name': 'ask_hermes', 'request': 'y' * 5000})
        await asyncio.sleep(0.3)
        self.assertEqual(self.agent.turns, [])
        self.assertEqual(len([r for r in self.log('dropped') if r.get('reason') == 'bad_live_tool']), 2)

    async def test_a_tool_call_without_an_open_live_session_is_dropped(self):
        await self.phone.send({'t': 'live_tool', 'id': 'c', 'name': 'ask_hermes', 'request': 'hello there'})
        await asyncio.sleep(0.3)
        self.assertEqual(self.agent.turns, [])

    async def test_sensor_updates_while_live_go_as_context_not_turns(self):
        self.core.cfg['live_context_s'] = 0
        await self.phone.send({'t': 'live_start'})
        await self.phone.wait({'t': 'live'})
        await self.phone.send({'t': 'sensors', 'spd': 95.0, 'lean': 22.0})
        m = await self.phone.wait({'t': 'live_context'})
        self.assertIn('Sensors', m['text'])
        self.assertEqual(self.agent.turns, [])
        await self.phone.send({'t': 'live_end', 'why': 'window'})
        await asyncio.sleep(0.2)
        (end,) = self.log('live_end')
        self.assertEqual(end['why'], 'window')


class ElevenLabs(LiveBase):
    cfg = {'voice_mode': 'live', 'live_provider': 'elevenlabs', 'elevenlabs_agent_id': 'agent_test1'}

    async def test_the_server_mints_a_signed_url_and_the_key_stays_here(self):
        await self.phone.send({'t': 'sensors', 'spd': 80.0, 'lean': 5.0})
        await self.phone.send({'t': 'live_start'})
        m = await self.phone.wait({'t': 'live'})
        self.assertEqual(m['provider'], 'elevenlabs')
        self.assertTrue(m['url'].startswith('wss://api.elevenlabs.test/v1/convai/conversation?'))
        self.assertIn('Sensors', m['context'])                    # sent by the page as a contextual_update
        (req,) = self.prov.signed
        self.assertEqual((req['key'], req['query']), (EL_KEY, {'agent_id': 'agent_test1'}))
        self.assertNotIn(EL_KEY, json.dumps(m))
        with open(os.path.join(self.tmp, 'logs', 'turns.jsonl')) as f:
            dump = f.read()
        self.assertNotIn('conversation_signature', dump)
        self.assertNotIn(EL_KEY, dump)

    async def test_the_client_tool_call_is_an_ordinary_ride_turn(self):
        await self.phone.send({'t': 'live_start'})
        await self.phone.wait({'t': 'live'})
        await self.phone.send({'t': 'live_tool', 'id': 'tc_1', 'name': 'ask_hermes', 'request': 'Where is fuel?'})
        res = await self.phone.wait({'t': 'live_result'})
        self.assertEqual((res['id'], res['text'], res['ok']), ('tc_1', 'Fuel is 12 km ahead, on the left.', True))
        ((turn, text, meta),) = self.agent.turns
        self.assertIn('Sensors', text)
        await asyncio.sleep(0.3)
        self.assertEqual(self.fake.tts_texts, [])
        self.assertEqual(self.phone.of('audio'), [])

    async def test_a_failure_backs_off_and_says_so_once(self):
        self.prov.status = 401
        await self.phone.send({'t': 'live_start'})
        m = await self.phone.wait({'t': 'live_failed'})
        self.assertEqual((m['why'], m['notice']), ('provider', True))


class ElevenLabsNoAgent(LiveBase):
    cfg = {'voice_mode': 'live', 'live_provider': 'elevenlabs'}

    async def test_no_agent_id_is_refused_without_a_request(self):
        await self.phone.send({'t': 'live_start'})
        m = await self.phone.wait({'t': 'live_failed'})
        self.assertEqual((m['why'], m['notice']), ('config', True))
        self.assertEqual(self.prov.signed, [])


class NoInboundRoute(unittest.TestCase):
    def test_no_route_a_provider_could_call(self):
        import ride_core
        src = open(ride_core.__file__, encoding='utf-8').read()
        for bad in ('/v1/chat/completions', 'add_post(\'/v1', 'custom_llm', 'LIVE_LLM'):
            self.assertNotIn(bad, src)


class NoKey(LiveBase):
    secrets = {'ELEVENLABS_API_KEY': EL_KEY}

    async def test_no_openai_key_is_refused_without_a_request(self):
        await self.phone.send({'t': 'live_start'})
        m = await self.phone.wait({'t': 'live_failed'})
        self.assertEqual(m['why'], 'no_key')
        self.assertEqual(self.prov.secrets, [])


class Instructions(unittest.TestCase):
    def test_the_live_model_delegates_and_repeats_faithfully(self):
        text = ride_live.openai_instructions('the rider', 'Sensors: none')
        for must in ('ask_hermes', 'faithfully', 'holding line', 'approv'):
            self.assertIn(must, text)
        tool = ride_live.ASK_HERMES_TOOL
        self.assertEqual((tool['type'], tool['name'], tool['parameters']['required']), ('function', 'ask_hermes', ['request']))


if __name__ == '__main__':
    unittest.main()
