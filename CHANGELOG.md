# Changelog

## Unreleased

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
