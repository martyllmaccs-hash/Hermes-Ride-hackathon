# Changelog

## 0.5.0 (2026-12-13)

A minor-version step, not a patch: the orb is redrawn.

### The fluid orb
- The orb is now a drop with a membrane and particles, drawn by the page from the real sensor path: lean and
  longitudinal G move the drop, and positive and negative acceleration show on it. The pure module is
  `static/orb_fluid.js` (`tests/orb_fluid_test.js`); `orb_motion.js` keeps only lean, longitudinal G and the mount angle.
- Cruise vibration no longer redraws it: a 0.2 s input low-pass and a 0.03-0.07 g fade (a 1 m/s2 rms random shake
  went from 35.9 to 0.75 drop redraws a second; cost: a 0.5 g brake builds up in about 0.7 s, not 0.2 s). The membrane
  ring follows a smoothed level and redraws only on a 2 px move (at most 15 redraws a second, was 50).
- The setup screen's Tap button and the mic-revive Tap are drawn once by the running orb's renderer at rest, so setup
  matches the live orb. Repainted on visibilitychange and pageshow; no timer, no animation frame.
- Each minute's summary row in the ride log now carries `orb_draws` and `orb_ring`, so the cruise cost is measured on
  the ride. The old plain orb design is retired from the docs; the README and manual describe the fluid orb.

### Menu glide
- The reset and MUTE panel glides up when it opens and down when it closes (transform and opacity).

## 0.4.3 (2026-12-06)

- A reply to the rider's own turn that starts while the page's gate is asleep now opens the gate into speaking, so the
  end of her reply leaves the usual conversation window. Before, when the window timer had cut him mid-sentence and the
  server kept and answered his words (`sleep_kept`), the reply played into a sleeping gate and the orb went to sleep the
  moment she stopped, so the next message needed the wake word again. Notices (no `thinking` frame), MUTE and the hard
  stop never open it; no wake frame is sent. The page decides once per reply (an UNMUTE or a failed probe mid-reply
  opens nothing), reports the open as `gate speaking, why reply`, starts no live-voice session for it and sends no VAD
  edge for a run that began in sleep. The server treats the buffer it streams as no first phrase after a wake (trimmed,
  never transcribed or kept without speech), so her own echo during the reply and the quiet window never becomes a
  turn. A clarify or approval line spoken inside the rider's turn opens it too, so his answer is heard. Tests:
  `tests/page_reply_sleep_test.js`, `tests/test_reply_in_sleep.py`.

## 0.4.2 (2026-12-01)

### Interrupting her by voice stops her at once (Hermes engine)
On the `hermes` speech engine a barge-in was judged only on the finished clip, so she talked over the rider's whole
phrase and then went quiet with no cue. Now the page counts the rider's voiced time while her reply plays, frame by
frame (`gate.js`: the same strict or relaxed voiced runs as the window timer, dips up to 300 ms allowed). At about
`hermes_barge_s` (1 s) of real voice it sends `{t:'barge'}`, she stops at once and the phone plays the done cue: the
rider's 'your turn, talk now' signal. What he said while she talked is only the interrupt: it is dropped
(`dropped: barge_only`) and he says it again after the cue (the rider's choice). When the cue ends the page closes
that VAD run, so the repeat starts fresh. A cough, a bump or a gust never adds up to a barge: the VAD edge span
(stretched by the 2 s hangover) is no longer used, and the old finished-clip rule that judged by it is gone. No
barge-in while a clarify question waits for its answer. New frames: page `{t:'barge'}`, server stop `"cue":"done"`,
hello `vad.barge_ms`. The native iOS app (RideKit) needs the same gate change before it barges this way.

### The mic comes back after an app switch
Ride logs showed the pattern: after switching apps, iOS can leave the page's AudioContext reporting `running` while
it renders nothing. A context that came back `suspended` or `interrupted` recovered every time (25 of 25); one that
said `running` failed 12 of 15 returns and 14 of 14 taps, each ending in a kill and a fresh start. The page never
replaced a `running` context, so every retry and every tap fed a fresh mic into a dead one.
- A restart that gets no frame on a `running` context now replaces that context too.
- A tap while the mic is dead builds and resumes a fresh AudioContext inside the gesture (iOS starts a context only
  from a tap) and the recapture adopts it, with no wait on the old one. One tap brings the mic back; no reload, no
  second permission prompt. Losing the mic while switched away is unchanged.
- One tap, one context: a tap on the overlay is a pointerdown and a click (a double tap two pointerdowns); while a tap
  revive is in flight a second gesture only unlocks audio, and a leftover tap context is closed when the mic is back
  (a read-only review reproduced an orphan context that later tore down a healthy mic).
- A tap during an automatic restart is not lost: the restart adopts the tap's context instead of a suspended one, and
  a tap after a failed tap attempt (the overlay back up) gets its own fresh context and revive.
- Only a `running` context that gave no frame is replaced: a muted track with frames flowing (a call, Siri) keeps it.
- A replaced context also stops the live-voice PCM schedule, which ran on the old context's clock.

### 60 Hz
- **Motion log at 60 Hz, every native event**: the page records each DeviceMotion event as one sample at its own
  time (`hz: 60` in the chunk, still `<ride>.hz30.jsonl`). At the phone's own rate a 1/60 s slot grid merged
  jittered events and lost about a third of them, so there are no slots any more. About 4.4 MB per riding hour; a
  telemetry batch carries 6 chunks (was 12). The server stores 30 Hz chunks (older pages) and 60 Hz ones, each with
  its rate; before this it dropped any chunk that was not 30 Hz. Each sample carries the event's own time when it agrees with
  the wall clock within 500 ms (WebKit's event clock stops while the phone sleeps), two in one ms 1 ms apart, and a chunk also closes at 3000 samples, under the server's limit. The analysis uses the
  measured rate of a raw run (the phone sets it: Low Power can give ~30 Hz), not the nominal 60.
- **Braking analysis counts time, not samples**: its 'one sample' is 1/30 s at any rate (the 3-sample median, the
  5-sample mean, a single-sample drop or rise, 'within two samples'), so a 60 Hz ride gets the same verdicts as the
  same riding at 30 Hz (tested on every fixture) and compares with the rider's 30 Hz rides. 30 Hz runs take exactly
  the old code path.
- **Orb at up to 60 fps** (was a 50 ms grid, about 16 fps in practice since it only ticked on 20 ms mic frames):
  it now writes on every mic frame and motion event, about 50 a second awake. Asleep it still does no work at all.

## 0.4.1 (2026-12-01)

### Public Hermes surfaces only (catalog rule 9)
`hermes plugins validate` on 0.4.0 flagged two private core imports, both added in 0.4.0. Both are gone. The rule
is the same for jobs the agent makes and for resets from a current page; the differences are listed below.
- **Session titles without `hermes_time`**: the page sends the phone's UTC offset (`tzo`, minutes east) in its hello,
  and the new session's `Ride-YYYY-MM-DD-HHMM` title uses it: the rider's own local time, no setting. A client that
  sends none (the native iOS app until its hello carries `tzo`, or a page cached from before the update) gets the
  server's clock, UTC in most containers, where 0.4.0 used Hermes's configured timezone. The phone's last valid
  offset is kept until it sends another.
- **Cron filter without `cron.jobs`**: Ride learns which jobs are meant for it when the agent creates, updates or
  removes them with its cron tool (public `post_tool_call` hook: the call's action, job id and `deliver`), and keeps
  the ids in `plugin-data/hermes-ride/cron_ride_jobs.json`. Same rule as 0.4.0: `deliver` names `ride`, or `origin`
  from a Ride session. **Cost:** jobs created before 0.4.1, or with the `hermes cron` CLI, are not known and stay
  silent in the helmet (the other platforms still get them) until the agent sets their `deliver` to include `ride`
  or creates them again from a Ride session. Silent is the safe direction for a helmet.
  The other direction: a known Ride job repointed with the CLI or a UI (not through the agent) is not seen and keeps
  speaking until the agent updates or removes it; 0.4.0 re-read the job at each delivery.
- The list is written under a file lock through a unique temporary file, and an unreadable list is never
  overwritten; a cron call that changes nothing writes nothing.
- Docs: the README's hooks note now says that `post_tool_call` reads the cron tool's job id and target.

## 0.4.0 (2026-12-01)

### Voice at speed and the helmet (after the 0.3.0 rides)
- **Adaptive mic gate** `vad_floor_db` (3 to 20 dB, off by default): the loud threshold follows the noise floor (a low
  percentile of the last 3 s) plus this margin, never below `mic_base_db` and never above the speed ceiling, instead
  of rising with speed. Each 1 Hz ride-log record carries the second's mic levels (`mic`: p20/p50/p90, threshold,
  floor), so a setting can be judged from the ride afterwards.
- **Gate timeline** (`gate_log` in `turns.jsonl`): every gate change and VAD edge with its time, the state names and
  the last mic level, no words. A sleep with the VAD still on is a cut mid sentence.
- **Speech under a strict VAD bar keeps the window open** (R9): a run over a relaxed bar (8 dB under the VAD bar) with a
  strict burst of 80 ms or more and a second burst or 800 ms of body counts as talking for the conversation window,
  so the window no longer closes mid sentence when the VAD is tuned strict. Bounded: 20 s from the last utterance
  start or cue end, 90 s from the wake or reply end. Taps, tap tails and flat noise do not hold it.
- **Follow-up window 15 s** (was 10): `window_s` default, counted from the end of the reply and its end tone.
- **Hermes engine dictation cap** `hermes_phrase_cap_s` (default 60, 10 to 300): the 28 s cut was the Whistle helper's
  limit and no longer applies to `stt_engine: hermes`.
- **Speech under the VAD bar is no longer thrown away** (`sleep_keep_s`, default 2.5 s, `stt_engine: hermes`): when
  the window closes on its timer right after a wake word, the buffered audio goes to speech-to-text instead of being
  dropped as `stale_gate` (logged `sleep_kept`). MUTE and Stop never send it. The follow-up window after a reply is
  not covered yet.
- **The window starts after the cue**: time while Ride's own wake or done cue plays no longer counts against
  `window_s`; a cue held past 6 s (`hold_max_ms`) stops pausing the clock.
- **Clip levels**: every phrase logs `db_p50`, `db_p90` and `peak_db` (dB of its 20 ms frames), so a VAD step can be
  chosen from the rider's own voice. The optional local `KEEP_AUDIO` capture now covers the Hermes engine, capped by
  `keep_audio_mb` (200 MB).
- **Cron deliveries stay out of the helmet**: a scheduled job fanned out to every platform (`deliver: all`) is not
  spoken, and neither is its audio attachment; the other platforms still get it. A job aimed at Ride, or set up from
  a Ride turn (`deliver: origin`), is spoken as before.
- **Session titles**: after a phone reset the new session is titled `Ride-YYYY-MM-DD-HHMM` (local time) through an
  ordinary `/title`, in the background; a title already taken gets `-2`.
- **Docs**: the live-voice section now says that the live provider's model also writes the requests your agent
  receives as your turns (disclosure added by the catalog maintainer when listing 0.3.0).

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
