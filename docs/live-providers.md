# Live providers: wire details (round 4)

Read 27-28 Nov 2026. **VERIFIED** = read in the provider's docs at the URL given. **UNVERIFIED** = not found in
verbatim doc text (a summary, an inference, or not stated); treat it as a guess until it has been run against the real
service. Nothing here has been run against the real services yet: every test uses fake servers.

Shape for both: the wake word stays on the phone. After a wake the page sends `{t:'live_start'}`; the server mints a
credential (the API key never leaves the server) and answers `{t:'live', ...}` or `{t:'live_failed', why, notice,
retry_in}`. The provider's model talks and has one tool, `ask_hermes(request)`. The page forwards each call as
`{t:'live_tool', id, name, request}`; the server runs it as an ordinary Ride turn and answers
`{t:'live_result', id, text, ok}`. Sensor context: `{t:'live_context', text}` at most every `live_context_s` (10 s).
The page closes the session when the conversation window ends and sends `{t:'live_end', why}`. **No inbound route:**
every connection to a provider is outbound, from the phone or from the server.

## OpenAI realtime (`live_provider: openai`)
Docs (the platform.openai.com URLs now redirect to developers.openai.com):
- WebRTC guide: https://developers.openai.com/api/docs/guides/realtime-webrtc
- Client secrets reference: https://developers.openai.com/api/reference/resources/realtime/subresources/client_secrets
- Conversations and function calling: https://developers.openai.com/api/docs/guides/realtime-conversations

| What | Value in Ride | Status |
|---|---|---|
| Mint the credential (server) | `POST {openai_base_url}/v1/realtime/client_secrets`, `Authorization: Bearer OPENAI_API_KEY`, JSON body | VERIFIED (client secrets reference) |
| Body | `{"session": {"type": "realtime", "model", "instructions", "tools": [ask_hermes], "tool_choice": "auto"}}` | VERIFIED: field names (reference) |
| `expires_after` | not sent (OpenAI's default: 600 s from creation) | VERIFIED (reference) |
| Answer | `value` (the ephemeral secret, `ek_...`), `expires_at` | `value` VERIFIED; `expires_at` UNVERIFIED (read in a summary) |
| Tool definition | `{"type": "function", "name": "ask_hermes", "description", "parameters": JSON Schema}` | VERIFIED (reference) |
| WebRTC (phone) | `POST https://api.openai.com/v1/realtime/calls`, `Authorization: Bearer <ephemeral>`, `Content-Type: application/sdp`, body = the SDP offer; the answer body is the SDP answer | UNVERIFIED in verbatim text for the ephemeral case (the guide's summary; the server-side variant on the same URL is verbatim) |
| Data channel | `oai-events`, created before the offer | VERIFIED (WebRTC guide) |
| Tool call arrives | `response.done` with `response.output[]` items `{type: "function_call", call_id, name, arguments}` (`arguments` a JSON string) | UNVERIFIED (read in a summary) |
| Also accepted | `response.function_call_arguments.done` with `call_id`, `name`, `arguments`; deduplicated by `call_id` | UNVERIFIED (not on any page read) |
| Tool result | `conversation.item.create` with `{type: "function_call_output", call_id, output: JSON string}`, then `response.create` | UNVERIFIED (read in a summary) |
| Context update | `session.update` with `{session: {type: "realtime", instructions: <base> + the sensor line}}`; the server sends the base instructions with the credential | VERIFIED (conversations guide: "Update the system instructions used by the model in this session") |
| Why not a system item | `conversation.item.create` with `role: "system"` is not documented on the pages read | n/a |
| Speech / talk events used to keep the window open | `input_audio_buffer.speech_started`, `response.created`, `output_audio_buffer.started`, `response.output_audio.delta` | first two VERIFIED (conversations guide's event list), last two UNVERIFIED |
| Default model | `gpt-realtime` (`live_model` empty); `gpt-realtime-2.1` is what the examples use | `gpt-realtime` VERIFIED as an enum value (reference); "current default" UNVERIFIED |
| Audio | WebRTC media track both ways (the mic track out, the remote stream into an `Audio` element); no format to set | VERIFIED (WebRTC guide) |

Note: the WebRTC guide now leads with "GPT-Live" (`POST /v1/live/sessions` from the server, model `gpt-live-1.1`).
Ride uses the older realtime ephemeral-key path above. Moving to GPT-Live is a later choice.

## ElevenLabs Agents (`live_provider: elevenlabs`)
Docs:
- WebSocket guide: https://elevenlabs.io/docs/agents-platform/libraries/web-sockets
- WebSocket reference (AsyncAPI): https://elevenlabs.io/docs/eleven-agents/api-reference/eleven-agents/websocket
- Signed URL: https://elevenlabs.io/docs/api-reference/conversations/get-signed-url
- Client tools: https://elevenlabs.io/docs/agents-platform/customization/tools/client-tools
- Overrides: https://elevenlabs.io/docs/agents-platform/customization/personalization/overrides

| What | Value in Ride | Status |
|---|---|---|
| Mint the credential (server) | `GET {eleven_api_base_url}/v1/convai/conversation/get-signed-url?agent_id=<elevenlabs_agent_id>`, header `xi-api-key` | VERIFIED (signed-URL reference; the header from the WebSocket guide's cURL) |
| Answer | `{"signed_url": "wss://api.elevenlabs.io/v1/convai/conversation?agent_id=...&token=..."}` | VERIFIED |
| Validity of the signed URL | not stated; Ride mints a fresh one per live conversation | UNVERIFIED |
| Private agents | need the signed URL ("obtain a signed URL from your server"); never put the API key on the client | VERIFIED (WebSocket guide) |
| First client message | `{"type": "conversation_initiation_client_data"}` with no override (the voice is set in the agent); the override shape `conversation_config_override.tts.voice_id` is not used | type VERIFIED (guide example); override shape UNVERIFIED (summary of a truncated part) |
| Overrides | disabled by default; enable the voice override in the agent's Security tab, otherwise the override is an error | VERIFIED (overrides page) |
| Init answer | `conversation_initiation_metadata` with `conversation_initiation_metadata_event.{conversation_id, agent_output_audio_format, user_input_audio_format}` (`pcm_16000`, `pcm_22050`, `pcm_24000`, ...) | VERIFIED (reference) |
| First context | the server's `live` frame carries the sensor line; the page sends it as the first `contextual_update` right after `conversation_initiation_metadata` | n/a (Ride) |
| Mic audio out | `{"user_audio_chunk": "<base64 PCM>"}` (no `type`), at `user_input_audio_format` (Ride sends 16 kHz 16-bit mono) | VERIFIED (guide and reference) |
| Agent audio in | `{"type": "audio", "audio_event": {"audio_base_64", "event_id"}}` | VERIFIED (reference) |
| Barge-in | `{"type": "interruption", "interruption_event": {"event_id"}}`: stop the agent audio | VERIFIED (reference) |
| Keep-alive | `{"type": "ping", "ping_event": {"event_id", "ping_ms"}}` -> `{"type": "pong", "event_id"}` | VERIFIED (reference) |
| Tool call | `{"type": "client_tool_call", "client_tool_call": {"tool_name", "tool_call_id", "parameters", "expects_response"}}` | VERIFIED (reference) |
| Tool result | `{"type": "client_tool_result", "tool_call_id", "result": string, "is_error": bool}` | VERIFIED (reference) |
| Any other tool name | answered on the phone with `is_error: true`, never forwarded | n/a (Ride) |
| Context update | `{"type": "contextual_update", "text"}` | VERIFIED (reference) |
| Tool setup in the agent | Tool type Client, name `ask_hermes`, parameter `request` (string, required), "Wait for response" on (`expects_response: true`) | VERIFIED (client tools page); the checkbox-to-field mapping is an inference |

Setup of the agent itself: `docs/elevenlabs-agent-setup.md`.
