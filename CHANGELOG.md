# Changelog

## 0.3.0

### Speech-to-text through Hermes (local Whisper)
- **`stt_engine: hermes`**: Ride can hand speech-to-text to Hermes. Each finished phrase goes to the gateway as an ordinary
  `VOICE` `MessageEvent` with a 16 kHz WAV clip cached by the public `cache_audio_from_bytes_async`; the sensor line
  travels as `channel_context`. Hermes transcribes it with the user's `stt.provider`. Ride was ridden on local
  Whisper `base` (`stt.provider: local`, faster-whisper on the host: audio stays on the host, no STT credits). The
  transcript comes back through the gateway's public transcript echo (`stt_echo_transcripts`), is logged and shown,
  and is never spoken.
- **No words, no reply**: a clip turn that gets no transcript speaks nothing (no "nothing came through" line), logged
  `dropped: empty_transcript`.
- **Blank clips no longer discard the answer**: a clip still waiting for its transcript used to make a ready reply
  stale (`said_more_while_thinking`, `kept_talking`). Now only a clip with words does; otherwise the reply plays
  (`kept_reply`). A turn carrying a discarded question is answered even when its own clip is empty.

### Tunable VAD and wake sensitivity, live
- New setting `wake_threshold` (sherpa keyword threshold, default `0.25`, 0.05-0.9, `RIDE_WAKE_THRESHOLD`).
- `tools/ride_tune.py vad|wake up|down|set`, `show`, `reset`: small steps (VAD +/-3 dB, -70 to -5 dBFS; wake
  +/-0.05) written to `tune.json` in the plugin data folder. The server polls it every second, applies it over the
  config, logs a `tune` event and pushes `{t:'tune'}`; the page re-configures the gate at once, rebuilds the wake
  spotter beside the old one (the old one keeps listening until the new one is ready) and confirms with `tuned`.
  No restart. The gate's speed ceiling moves with a stricter VAD so a high value is not capped at speed.

### Braking and trail braking from the whole ride at 30 Hz
- The page samples motion at 30 Hz for the whole ride (chunks of up to 30 s, no position) through the existing
  outbox; stored as `rides/<ride>.hz30.jsonl`, about 2.2 MB per riding hour; malformed chunks dropped and logged.
- `ride_character.py` judges every braking event (set-up grab, abrupt release; an abrupt release while leaned is a
  pogo and ranks worst) and every corner (trail present, eased into the lean, drive out, coast gap). Never peak G;
  results are compared with the rider's own rides in words. Feedback only in the Ride Summary or when asked.

### Live voice mode (optional, off by default)
- `voice_mode: live` with `live_provider: openai` (realtime over WebRTC, ephemeral client secret minted on the
  server) or `elevenlabs` (an ElevenLabs agent over a signed-URL WebSocket; setup in
  `docs/elevenlabs-agent-setup.md`). Outbound only: the vendor model talks and reaches the agent through an
  `ask_hermes` client tool on the page, run as an ordinary Ride turn. No inbound route. `chained` stays the default.

### Docs and housekeeping
- `docs/VOICE-AND-MODELS.md`: the three STT engines, the local Whisper setup, live tuning, voice mode.
- `docs/MANUAL.md`: tuning by voice ("VAD up", "wake down"), braking feedback, empty clips.
- `tools/ride_tune.py` falls back to `~/.hermes` when `HERMES_HOME` is unset.

## 0.2.0 (catalog review fixes)

### Catalog review (PR #153414, from `37c4c678`)
- **Reset without private gateway internals**: the phone's reset now cancels the lane's turn with
  `cancel_session_processing(...)` and submits an ordinary inbound `/new` through `handle_message`, so the gateway's
  own slash handling runs it. When Hermes asks to confirm `/new` (`approvals.destructive_slash_confirm`), the adapter
  answers "once" for that one prompt through `send_slash_confirm` / `tools.slash_confirm.resolve` (the held bar is the
  rider's confirmation). Completion comes from the public `on_session_reset` plugin hook; the banner and any error
  text are replies to the reset event and are dropped in `send()`. Keys come from `self._event_session_key(event)`.
  No more `runner._handle_reset_command`, `_session_key_for_source`, `_session_model_override` or
  `session_store.peek_session_id`; the reset log no longer has `override_left`.
- **No write into another session**: the *Ride Summary?* card is no longer appended to the old session's
  transcript (`runner.async_session_store.append_to_transcript`, gone). Instead, just before the `/new`, the adapter
  sends the agent one ordinary inbound message through `handle_message` asking it to post a short *Ride summary
  available?* yes/no card as its reply; the gateway stores that reply in the old session like any turn, so the card
  is still the last thing there. The turn is never spoken (its replies, auto-TTS and streaming TTS are held back);
  it is skipped for a session with no turns, and after 15 s it is cancelled and the reset goes on. It costs one short
  model turn. `summary_prompt` / `RIDE_SUMMARY_PROMPT` (default on) switches it off. The Yes prompt and the
  `ride_character` tool are unchanged.
- **Reset wait on the phone**: the server now answers `{t:'resetting'}` as soon as it takes a reset, and the page
  then waits up to 65 s (`busy_ms`) for `reset_done` / `reset_failed` instead of reloading after 5 s, so a reset
  that is slow because of the card turn is not cut short. The server's own reset limit goes from 45 s to 60 s for
  the same reason. With no answer at all it still reloads after 5 s.
- **Background review from public metadata only**: the `TurnRunner._make_bg_review_callbacks` code-object
  inspection and the `sys._getframe` stack walk are gone. An interim send whose text starts with the 💾 glyph is the
  review (not spoken); any other review line is spoken until core tags review sends in their metadata.
- **Whistle helper environment**: the third-party `needle` helper no longer inherits the gateway's environment
  (`dict(os.environ, ...)`, which held every provider key). It gets PATH, HOME, LANG, `LC_*` and `PYTHON*`, plus
  `NEEDLE_TELEMETRY=0`, `DO_NOT_TRACK=1`, `PYTHONUNBUFFERED=1`.
- **Login lockout and `X-Forwarded-For`** (recommended item): the header is trusted only with the new
  `trusted_proxy` setting (`RIDE_TRUSTED_PROXY`, default off) and a loopback peer. Behind `tailscale serve`, set it
  to `true`.

### Changed
- Increased the microphone VAD's default silence hangover from **600 ms to 2000 ms** in both the browser gate and server-provided configuration. Riders can pause longer between words before the phone declares the utterance ended. This is a shared/public default, not a hidden per-install adjustment.
- Exposed `platforms.ride.extra.vad_hangover_ms` (`RIDE_VAD_HANGOVER_MS`), range 0–5000 ms, so installers can tune or revert the hangover. The default and invalid-value fallback are 2000 ms; setting 600 restores the previous timing. Gateway restart and phone reload are required for a changed configuration.
- With Whistle's unchanged 0.9-second server phrase-end wait, the nominal silence-to-transcription delay is now approximately **2.9 seconds**, rather than 1.5 seconds. This favors allowing thinking pauses over fastest response time. It does not claim to fix microphone cutouts or false transcriptions.

### Added
- `platforms.ride.extra.min_phrase_s` (`RIDE_MIN_PHRASE_S`, 0–10 s, default **0 = off**): with the Whistle engine, a phrase whose whole clip is shorter than this is dropped before transcription (`dropped` / `too_short_audio` in the turn log). Meant for suppressing phantom short transcripts; it also drops genuine short commands. Off by default in the public tree; unproven as a fix until ridden.

### Scope
- The public wake-word default remains **Hey Hermes**. An install may select **Hey Lana** with the existing `wake_word` setting; the personal selection is configuration, not a change to the public wake phrase.
- No new high/low-pass filter is included, and the VAD hangover change itself adds no clip-duration rejection (see `min_phrase_s`, off by default). The separately identified Whistle resumed-speech end-timer issue is not fixed by this setting change.
