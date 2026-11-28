"""hermes-ride live voice (round 4, packages 3 and 4): the server side of ``voice_mode: live``. No Hermes imports.

The wake word stays on the phone. After a wake the page asks for a live session ({t:'live_start'}); the server mints
the credential here, so no API key ever reaches the phone, and the phone talks to the provider directly:

    openai      POST {openai_base_url}/v1/realtime/client_secrets (Bearer OPENAI_API_KEY) -> an ephemeral client
                secret ``value``; the phone does WebRTC with it at /v1/realtime/calls. OpenAI's model talks and gets
                ONE tool, ask_hermes(request); the page forwards each call ({t:'live_tool'}) and the server runs it as
                an ordinary Ride turn, the reply text being the tool result. It can reword that reply.
    elevenlabs  GET {eleven_api_base_url}/v1/convai/conversation/get-signed-url?agent_id=... (xi-api-key) -> a
                signed conversation URL; the phone opens the agent's WebSocket with it. The agent's own LLM talks and
                has ONE client tool, ask_hermes(request), run on the phone page and forwarded the same way. It can
                reword the reply. No vendor ever calls into this host: every connection is outbound.

Endpoints and event names: docs/live-providers.md (each marked VERIFIED or UNVERIFIED, with its URL).
"""
import json

from aiohttp import ClientTimeout

DEFAULT_OPENAI_MODEL = 'gpt-realtime'          # UNVERIFIED as the current alias: docs/live-providers.md
OPENAI_CALLS_URL = 'https://api.openai.com/v1/realtime/calls'

ASK_HERMES_TOOL = {
    'type': 'function',
    'name': 'ask_hermes',
    'description': ('Ask Hermes, the rider\'s own assistant, and get its answer. Hermes has the rider\'s memory, '
                    'tools, web search, the conversation so far and the live ride data. Use it for anything '
                    'factual, personal, tool-shaped or about the ride.'),
    'parameters': {'type': 'object', 'properties': {
        'request': {'type': 'string', 'description': 'What the rider asked or said, in their words.'}},
        'required': ['request']},
}


def openai_instructions(rider_name, context=''):
    return (
        f'You are the voice of Hermes, talking with {rider_name} who is riding a motorcycle and hears you through '
        'the helmet. You are only the voice: for anything factual, personal, tool-shaped (search, messages, '
        'reminders, files, the calendar) or about the ride (speed, lean, route, fuel, what happened), call '
        'ask_hermes with what they said and wait for its answer. Then say Hermes\'s answer faithfully: its words, '
        'shortened only if it is long, with no added filler, no opinions of your own and no extra offers. While '
        'waiting say at most one short holding line ("One moment.") and nothing else. Greetings and "say that '
        'again" you may answer yourself. Never approve, confirm or deny anything that needs approval: approvals '
        'are given in another Hermes app, not by voice. Keep replies to one to three short spoken sentences. '
        'Never encourage looking at the phone. ' + (f'Live ride context (not said by the rider): {context}' if context
                                                    else ''))


def openai_session(model, rider_name, context=''):
    """The client-secret request body: the session the phone's WebRTC call starts with."""
    return {'session': {'type': 'realtime', 'model': model or DEFAULT_OPENAI_MODEL,
                        'instructions': openai_instructions(rider_name, context),
                        'tools': [ASK_HERMES_TOOL], 'tool_choice': 'auto'}}


class LiveError(Exception):
    """A credential could not be minted (why: no_key, provider, network, config)."""

    def __init__(self, why, detail=''):
        super().__init__(f'{why}: {detail}' if detail else why)
        self.why, self.detail = why, detail


async def openai_client_secret(http, base_url, key, model, rider_name, context='', timeout=10.0):
    """-> (ephemeral value, expires_at or None)."""
    if not key:
        raise LiveError('no_key')
    try:
        async with http.post(base_url.rstrip('/') + '/v1/realtime/client_secrets',
                             headers={'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'},
                             data=json.dumps(openai_session(model, rider_name, context)),
                             timeout=ClientTimeout(total=timeout)) as r:
            body = await r.json(content_type=None) if r.status == 200 else None
            if r.status != 200:
                raise LiveError('provider', f'HTTP {r.status}')
    except LiveError:
        raise
    except Exception as e:
        raise LiveError('network', type(e).__name__)
    value = body.get('value') if isinstance(body, dict) else None
    if not isinstance(value, str) or not value:
        raise LiveError('provider', 'no value in the answer')
    exp = body.get('expires_at')
    return value, exp if isinstance(exp, (int, float)) and not isinstance(exp, bool) else None


async def elevenlabs_signed_url(http, base_url, key, agent_id, timeout=10.0):
    """-> the signed wss conversation URL for one conversation (its validity is not stated in ElevenLabs' docs)."""
    if not key:
        raise LiveError('no_key')
    if not agent_id:
        raise LiveError('config', 'no elevenlabs_agent_id')
    try:
        async with http.get(base_url.rstrip('/') + '/v1/convai/conversation/get-signed-url',
                            params={'agent_id': agent_id}, headers={'xi-api-key': key},
                            timeout=ClientTimeout(total=timeout)) as r:
            body = await r.json(content_type=None) if r.status == 200 else None
            if r.status != 200:
                raise LiveError('provider', f'HTTP {r.status}')
    except LiveError:
        raise
    except Exception as e:
        raise LiveError('network', type(e).__name__)
    url = body.get('signed_url') if isinstance(body, dict) else None
    if not isinstance(url, str) or not url.startswith('wss://'):
        raise LiveError('provider', 'no signed_url in the answer')
    return url
