# ElevenLabs agent for `voice_mode: live` (`live_provider: elevenlabs`)

With this setup the ElevenLabs agent's own LLM talks to the rider. It has **one client tool**, `ask_hermes`, which the
Ride page on the phone runs: the page sends the request to your Hermes over Ride's own WebSocket, Hermes answers as
in any Ride turn (sensor line, same session, memory, tools), and the page hands the answer back as the tool result.
**No custom LLM, no webhook, no server tool**: nothing at ElevenLabs ever calls into your host. Every connection is
outbound: the server asks ElevenLabs for a signed URL, and the phone opens the conversation with it.

The agent can reword your agent's answer. If every word must be your agent's, stay on `voice_mode: chained`.

Sources (read 28 Nov 2026): https://elevenlabs.io/docs/agents-platform/customization/tools/client-tools ,
https://elevenlabs.io/docs/agents-platform/libraries/web-sockets ,
https://elevenlabs.io/docs/api-reference/conversations/get-signed-url ,
https://elevenlabs.io/docs/agents-platform/customization/personalization/overrides . Wire details:
`docs/live-providers.md`.

## 1. Create the agent
In the ElevenLabs dashboard: **Agents** -> **New agent** (blank). Keep the default LLM (any of ElevenLabs' built-in
models). Do **not** choose "Custom LLM".

## 2. System prompt
Paste this (replace *the rider* with the name you set as `rider_name`):

> You are the voice of Hermes, talking with the rider, who is riding a motorcycle and hears you through the helmet.
> You are only the voice: for anything factual, personal, tool-shaped (search, messages, reminders, files, the
> calendar) or about the ride (speed, lean, route, fuel, what happened), call `ask_hermes` with what they said and
> wait for its answer. Then say Hermes's answer faithfully: its words, shortened only if it is long, with no added
> filler, no opinions of your own and no extra offers. While waiting say at most one short holding line ("One
> moment.") and nothing else. Greetings and "say that again" you may answer yourself. Never approve, confirm or deny
> anything that needs approval: approvals are given in another Hermes app, not by voice. Keep replies to one to three
> short spoken sentences. Never encourage looking at the phone. Messages marked as context are live ride data, not
> something the rider said.

**First message:** leave it empty (the rider has just said the wake word and speaks first).

## 3. The `ask_hermes` client tool
**Tools** -> **Add tool** -> Tool type **Client**:

| Field | Value |
|---|---|
| Name | `ask_hermes` (exactly; names are case-sensitive and must match the page) |
| Description | Ask Hermes, the rider's own assistant, and get its answer. Hermes has the rider's memory, tools, web search, the conversation so far and the live ride data. Use it for anything factual, personal, tool-shaped or about the ride. |
| Wait for response | **on** (`expects_response: true`): the agent waits for the answer and adds it to the conversation |
| Parameter | `request`, type string, required, description: What the rider asked or said, in their words. |

As config JSON (the CLI / API route on the client-tools page):

```json
{"type": "client", "name": "ask_hermes",
 "description": "Ask Hermes, the rider's own assistant, and get its answer. Hermes has the rider's memory, tools, web search, the conversation so far and the live ride data. Use it for anything factual, personal, tool-shaped or about the ride.",
 "expects_response": true,
 "parameters": {"type": "object", "properties": {"request": {"type": "string", "description": "What the rider asked or said, in their words."}}, "required": ["request"]}}
```

Attach it to the agent. The page answers any other tool name with an error and never forwards it.

## 4. Voice and turn settings
- **Voice:** pick your Ride voice (the same id as Ride's `voice_id`) in the agent's voice settings. Ride sends no
  voice override: overrides are off by default and an override for a field that is not enabled is an error.
- **Audio formats:** user input **PCM 16000 Hz** (the page sends 16 kHz 16-bit mono and refuses anything else);
  agent output any `pcm_*` rate (the page plays it at that rate). `ulaw_8000` is not supported by the page.
- **Turn taking:** the defaults work; a longer turn timeout suits a rider who pauses between words.
- **Security / authentication:** keep the agent **private** (authentication on). Ride's server mints a signed URL per
  live conversation with `ELEVENLABS_API_KEY`; the key never reaches the phone.

## 5. Ride settings
In `platforms.ride.extra` (or the `RIDE_*` env):

```yaml
voice_mode: live
live_provider: elevenlabs
elevenlabs_agent_id: agent_...   # from the agent's page
```

Restart the gateway while parked. After the wake word the page opens the conversation; it closes when the conversation
window ends. If the signed URL cannot be minted (no agent id, a wrong key, quota, network), the page plays the
*reconnecting* clip once and that window runs chained; the server backs off before trying again.

## Not verified
Nothing here has been run against a real ElevenLabs agent yet (tests use fake servers): in particular the
`conversation_initiation_client_data` handshake without overrides, the dashboard's checkbox names, and the agent's
audio on iOS Safari through the page's AudioContext.
