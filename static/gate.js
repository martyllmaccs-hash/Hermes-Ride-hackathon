// Mic gate (W3): energy VAD on 20 ms frames + the gate states that decide what leaves the phone. Pure: the page
// feeds frames and acts on the events; tests/gate_test.js drives it with synthetic PCM. Time = frames * 20 ms.
//
//   sleep     nothing leaves the phone (telemetry aside). The ring keeps the last preroll_ms of audio.
//   probe     transcript wake engine only: VAD speech in sleep opens STT so the phone can look for the wake word
//             in the committed text; probeResult(false) sends it back to sleep.
//   awake     opened by the wake word: STT open, every frame streams (Scribe needs the silence to commit)
//   window    after the reply's done cue: stays open window_s (15 s) with no speech, so follow-ups need no wake word.
//             R7-B: time while one of our own cues is held (the wake cue, the done cue) does not count: the window_s of
//             quiet starts when the hold and its tail end.
//             Speech in progress keeps it open: VAD speech, or a Scribe partial (heard()) in the last 1.5 s (R3-5).
//             A VAD run whose level stays flat (steady noise) stops counting after vad_alone_ms (R3-9); a run whose
//             level varies like speech always counts, partials or not (AUD-R3-03)
//             WP3: speech means a run of voiced_ms (300 ms) of consecutive loud frames, not just 2 (40 ms): keyboard taps
//             are runs of at most ~240 ms, so they open no probe and do not hold a window open. 0 = the old behaviour.
//   speaking  the reply is playing: STT stays open for barge-in candidates. Iteration 1 (1 Dec): the gate counts the rider's
//             VOICED time here (frames that refresh lastVoiced: a strict voiced_ms run, or R9's relaxed run with
//             bursts), dips up to barge_gap_ms tolerated; at barge_ms of it, about 1 s of voice with the voiced_ms that
//             qualifies it, it emits {e:'barge'} once. Edge spans are not used: the VAD's 2 s hangover makes a 40 ms
//             cough look like 2 s of speech. After a barge, the end of the next hold (the done cue) closes the VAD run
//             (vad 0), so the rider's repeat after the cue starts a fresh run.
//
// Fix A (item 7): hold(on) while one of our own cues or clips plays (the page's io.cue). While held and for cue_tail_ms
// after: a frame that would stream goes as zeros of the same length (Scribe keeps its timing and hears silence), VAD
// ignores it (no edge, no loud run, no activity: the window timer does not count the hold as talking), the pre-roll
// ring does not keep it, and the page does not feed it to the wake spotter (held()). Replies are not held (barge-in).
//
// Events (emit(ev)): {e:'open'} {e:'audio', pcm:Int16Array} {e:'close'} {e:'vad', s:1|0, at:ms} {e:'state', s} {e:'barge', at:ms}
'use strict';
// preroll_ms: before a VAD start (transcript probe). wake_preroll_ms: before a sherpa hit, which fires ~0.1 s after
// the phrase ends, so the whole "Hey Lana" reaches STT and can be stripped (live run 1: 800 ms gave "Anna, ...").
const RIDE_GATE_DEFAULTS = {base_db: -38, k: 0.15, cap_db: -25, hangover_ms: 2000, preroll_ms: 800, wake_preroll_ms: 1500,
                            window_s: 15,
                            start_frames: 2, probe_tail_ms: 1500, engine: 'sherpa',
                            vad_alone_ms: 8000, heard_ms: 1500, vary_ms: 1000, vary_db: 3,
                            barge_ms: 700, barge_gap_ms: 300,
                            voiced_ms: 300, voiced_relax_db: 8, relax_max_ms: 20000, relax_hard_ms: 90000, relax_body_ms: 800, relax_gap_ms: 300, voiced_hold_ms: 1500, cue_tail_ms: 300, hold_max_ms: 6000,
                            floor_db: 0, floor_ms: 3000, floor_pct: 20, floor_min_frames: 25, floor_rise_dbs: 1.5};
// R8 (A1): floor_db > 0 replaces the speed formula with max(base_db, noise floor + floor_db). The noise floor is the
// floor_pct percentile of the last floor_ms of live frames (speech has gaps between syllables, so a low percentile is
// the wind). Exact digital zeros (iOS processing while a reply plays) and held cue frames are not evidence and never
// enter it; it is tracked in every state, sleep too, so it is warm at a wake. Until floor_min_frames are seen the speed
// formula applies. Measured basis (ride 30 Nov): the phone pins the rider's voice near -8 dB at every speed while the
// wind lifts the floor, so the speed formula's threshold met the voice at 40-70 km/h (0.4 voiced runs per 10 s; floor +
// 6 dB: 6.4, offline replay of 46 clips). 0 = the speed formula (the default).
// Review fixes: the threshold keeps cap_db as its ceiling (a wind floor near the voice must not lift the bar over it);
// the floor may rise at most floor_rise_dbs dB per second (it falls at once), so a long gapless sentence does not
// become 'wind' within 3 s; before the floor is known, floor mode is strict (cap_db) so a page start in wind opens no
// probe. Known open risk (measured in review, not fixed): gusty wind whose frames jitter over floor + margin keeps the
// VAD's speech flag on, as the speed formula does; the A0 levels (alt, run) are there to measure it on the road.
const RIDE_FLOOR_ALT_DB = 6;             // A0: levels().alt replays the floor rule at this margin while it is off

function rideFrameDb(pcm) {
  let s = 0;
  for (let i = 0; i < pcm.length; i++) { const v = pcm[i] / 32768; s += v * v; }
  return 10 * Math.log10(s / Math.max(1, pcm.length) + 1e-12);
}

function RideGate(opts, emit) {
  const o = Object.assign({}, RIDE_GATE_DEFAULTS, opts || {});
  const FRAME = 20, ring = [];
  let ringMax = Math.max(1, Math.round(Math.max(o.preroll_ms, o.wake_preroll_ms) / FRAME));
  let state = 'sleep', t = 0, speed = 0, speech = false, loud = 0, quietMs = 0;
  let lastActivity = 0, busy = false, probeTailLeft = 0, sentMs = 0, open = false;
  let held = false, tailLeft = 0, heldSince = 0;   // Fix A: hold() and the cue_tail_ms after it; R7-B: hold start
  let lastDb = -Infinity;                      // WP5: the level of the last frame, read by the orb (no second analysis)
  let relaxRun = 0, relaxBursts = 0, relaxFrom = 0, relaxTurn = 0, relaxGap = 0;                            // R9: consecutive frames over the relaxed bar (threshold - voiced_relax_db)
  let bargeMs = 0, bargeGap = 0, bargeSent = false, bargeEnd = false;   // iteration 1: voiced time while she speaks
  let runStart = 0, lastHeard = -Infinity, lastVoiced = -Infinity;   // WP3: lastVoiced = last frame of a run >= voiced_ms    // R3-9: start of the current VAD run; last Scribe partial (heard())
  const lv = []; let lvSum = 0, lvSq = 0;      // AUD-R3-03: frame levels of the last vary_ms (clamped), running sums
  function level(db) {                         // -> the spread (standard deviation, dB) of the last vary_ms of levels
    const x = Math.max(db, threshold() - 20);  // a pause between words counts as a dip, not as -120 dB
    lv.push(x); lvSum += x; lvSq += x * x;
    while (lv.length > Math.max(2, Math.round(o.vary_ms / FRAME))) { const y = lv.shift(); lvSum -= y; lvSq -= y * y; }
    const m = lvSum / lv.length;
    return Math.sqrt(Math.max(0, lvSq / lv.length - m * m));
  }

  const floorBuf = []; let floorDb = null, floorTick = 0;
  function speedThreshold() { return Math.min(o.base_db + o.k * Math.max(0, speed), o.cap_db); }
  function floorThreshold(margin) {
    return floorDb === null ? o.cap_db : Math.min(Math.max(o.base_db, floorDb + margin), o.cap_db);
  }
  function floorOn() { return o.floor_db >= 3; }        // under 3 dB is off everywhere (adapter, core, tool)
  function threshold() { return floorOn() ? floorThreshold(o.floor_db) : speedThreshold(); }
  function altThreshold() { return floorOn() ? speedThreshold() : floorThreshold(RIDE_FLOOR_ALT_DB); }
  function noteFloor(db) {
    if (!(db > -100)) return;              // a digital zero is not wind
    floorBuf.push(db);
    while (floorBuf.length > Math.max(1, Math.round(o.floor_ms / FRAME))) floorBuf.shift();
    if (++floorTick % 5 && floorDb !== null) return;   // recomputed every 100 ms
    if (floorBuf.length < o.floor_min_frames) { floorDb = null; return; }
    const s = floorBuf.slice().sort((a, b) => a - b);
    const p = s[Math.min(s.length - 1, Math.floor(s.length * o.floor_pct / 100))];
    floorDb = floorDb === null || p <= floorDb ? p : Math.min(p, floorDb + o.floor_rise_dbs * 5 * FRAME / 1000);
  }
  // R8 (A0): per-second mic summary for the 1 Hz ride log: dB percentiles of live frames, mean threshold in use, floor,
  // longest loud run (ms) under the rule in use and under the other one, ms of zero or held audio. Levels only, no audio.
  // run/alt are the longest run that touched this second, counted from where it began (runs carry across seconds,
  // so a long wind run shows its full length); dbs is capped, so a stalled telemetry timer cannot grow it
  let st = null, cr = 0, ca = 0;
  function stNew() { return {dbs: [], thr: 0, zero: 0, run: 0, alt: 0}; }
  function stFrame(db) {
    if (!st) st = stNew();
    if (!(db > -100)) { st.zero += FRAME; cr = ca = 0; return; }
    const th = threshold();
    if (st.dbs.length < 250) { st.dbs.push(db); st.thr += th; }
    cr = db > th ? cr + 1 : 0; ca = db > altThreshold() ? ca + 1 : 0;
    st.run = Math.max(st.run, cr); st.alt = Math.max(st.alt, ca);
  }
  function levels() {
    const s = st; st = null;
    if (!s || (!s.dbs.length && !s.zero)) return null;
    const r1 = v => v === null ? null : Math.round(v * 10) / 10;
    const d = s.dbs.slice().sort((a, b) => a - b), n = d.length;
    const p = q => n ? r1(d[Math.min(n - 1, Math.floor(n * q / 100))]) : null;
    return {p20: p(20), p50: p(50), p90: p(90), thr: n ? r1(s.thr / n) : null, floor: r1(floorDb),
            run: s.run * FRAME, alt: s.alt * FRAME, zero: s.zero};
  }
  function setState(s, why) {
    if (s === state) return;
    state = s; emit(why ? {e: 'state', s, why} : {e: 'state', s});
  }
  function openStt(prerollMs) {
    if (!open) { open = true; emit({e: 'open'}); }
    if (prerollMs) { for (const f of ring.slice(-Math.max(1, Math.round(prerollMs / FRAME)))) send(f); }
    ring.length = 0;
  }
  function closeStt() {
    if (open) { open = false; emit({e: 'close'}); }
  }
  function send(pcm) { sentMs += FRAME; emit({e: 'audio', pcm}); }

  function feedHeld(pcm) {                   // Fix A: our own cue is playing: silence out, VAD untouched
    if (!held) tailLeft -= FRAME;
    lastDb = -120;
    stFrame(-120);                          // R8: held audio counts as zero in levels(), and never feeds the floor
    if (state === 'sleep') return;
    const zero = new Int16Array(pcm.length);
    if (state === 'probe') { if (speech || probeTailLeft > 0) send(zero); return; }
    send(zero);
    // R7-B: the cue's own time does not count against the window: window_s of quiet starts when the hold ends. A hold
    // that runs past hold_max_ms (a stalled cue: the media watchdog can take up to a minute) stops pausing the clock.
    if ((state === 'awake' || state === 'window') && (!held || t - heldSince < o.hold_max_ms)) lastActivity = t;
    if (state !== 'speaking' && !busy && t - lastActivity >= o.window_s * 1000) sleep('window');
  }
  function feed(pcm, db) {
    t += FRAME;
    if (held || tailLeft > 0) { feedHeld(pcm); return; }
    if (db === undefined || db === null) db = rideFrameDb(pcm);
    lastDb = db;
    noteFloor(db); stFrame(db);
    // ---- VAD with a start run and a hangover
    const isLoud = db > threshold();
    let edge = 0;
    if (isLoud) { loud++; quietMs = 0; if (!speech && loud >= o.start_frames) { speech = true; edge = 1; runStart = t; } }
    else { loud = 0; if (speech) { quietMs += FRAME; if (quietMs >= o.hangover_ms) { speech = false; edge = -1; } } }
    // R3-9 / AUD-R3-03: VAD is energy only, so speech and noise are told apart by how the level moves. Speech has
    // syllables and short dips: over the last vary_ms its frame level spreads by vary_db (3 dB) or more, and such a
    // run always counts as speech, with or without partials (a late or failing Scribe never cuts the rider). A flat
    // run (fan, engine at a constant speed: well under 1 dB) counts only for its first vad_alone_ms or while Scribe
    // partials keep coming (heard() in the last heard_ms); after that it no longer holds the window open (indoors
    // that read "stuck listening").
    // WP3: a short transient (a key click, a thunk) is loud but never voiced: `voicedRun` is the number of consecutive loud
    // frames that make a run of voiced_ms. Only voiced audio opens a probe in sleep or counts as talking in a window.
    const voicedRun = Math.max(2, Math.round(o.voiced_ms / FRAME));
    const voiced = speech && loud >= voicedRun;
    // R9: under a strict bar (rider tuned to -18 dB) syllables clear it in bursts of 80 to 280 ms, so no run was voiced_ms
    // long and `talking` stayed false while he spoke: the window timer ran out mid sentence (13 sleeps, ride of 1 Dec).
    // For the window timer only, a run over the RELAXED bar (threshold - voiced_relax_db) also counts as voiced: speech
    // holds the relaxed bar through a whole word, while a tap or thunk does not stay over it for voiced_ms. The probe
    // from sleep still needs the strict run.
    // in floor mode the relaxed bar stays at least 3 dB over the noise floor (floor_db - 3 below the strict bar at most)
    const relax = floorOn() ? Math.max(0, Math.min(o.voiced_relax_db, o.floor_db - 3)) : o.voiced_relax_db;
    if (speech && db > threshold() - relax) { relaxRun++; relaxGap = 0; if (loud === 4) relaxBursts++; }
    else { relaxGap += FRAME; if (relaxGap > o.relax_gap_ms || !speech) { relaxRun = 0; relaxBursts = 0; } }   // dips between words are tolerated
    // Review (wind, tap tails, engine ripple, 2nd audit): a relaxed run counts as speech when it holds a strict burst of
    // 80 ms or more (a tap is shorter) and either a second burst (syllables) or 600 ms of body. Relaxed-only refreshes last at
    // most relax_max_ms from the last utterance start / cue end (relaxFrom) and relax_hard_ms from the wake, the end of the
    // reply or the end of thinking (relaxTurn), so wind that clears the relaxed bar cannot hold the window open for ever,
    // while a long dictation (each new VAD start re-arms relaxFrom) is not cut at 20 s.
    if (edge === 1) relaxFrom = t;
    if (voiced) lastVoiced = t;
    else if (relaxRun >= voicedRun && (relaxBursts >= 2 || (relaxBursts >= 1 && relaxRun * FRAME >= o.relax_body_ms))
             && t - relaxFrom < o.relax_max_ms && t - relaxTurn < o.relax_hard_ms) lastVoiced = t;
    const varying = level(db) >= o.vary_db && lv.length * FRAME >= o.vary_ms / 2;
    const talking = speech && t - lastVoiced < o.voiced_hold_ms && (varying || t - runStart < o.vad_alone_ms || t - lastHeard < o.heard_ms);
    if (talking) lastActivity = t;

    if (state === 'sleep') {
      ring.push(pcm); if (ring.length > ringMax) ring.shift();
      if (o.engine === 'transcript' && voiced && loud === voicedRun) {   // voiced speech in sleep: let STT hear it (pre-roll first)
        setState('probe'); openStt(o.preroll_ms); emit({e: 'vad', s: 1, at: t}); probeTailLeft = 0;
      }
      return;
    }
    if (state === 'probe') {
      if (edge === -1) { emit({e: 'vad', s: 0, at: t}); probeTailLeft = o.probe_tail_ms; }
      if (edge === 1) { emit({e: 'vad', s: 1, at: t}); probeTailLeft = 0; }
      if (speech || probeTailLeft > 0) { send(pcm); if (!speech) probeTailLeft -= FRAME; }
      else if (t - lastActivity > o.probe_tail_ms + 4000) probeResult(false);   // no answer from STT: give up
      return;
    }
    // awake / window / speaking: everything streams
    if (state === 'speaking' && !bargeSent && o.barge_ms > 0) {
      // review 4: only a frame that is itself over the relaxed bar counts (the gaps between bumps never add up), and
      // the relaxed run counts without the window timer's relax_max/relax_hard caps (they keep wind from holding a
      // window open; here a long reply must stay interruptible). Known limit (energy only): a rhythmic run of knocks
      // with over barge_ms of loud frames looks like syllables and still barges.
      const overRelax = db > threshold() - relax;
      const voiceRun = voiced || (relaxRun >= voicedRun && (relaxBursts >= 2 || (relaxBursts >= 1 && relaxRun * FRAME >= o.relax_body_ms)));
      if (overRelax && voiceRun) { bargeMs += FRAME; bargeGap = 0; }
      else { bargeGap += FRAME; if (bargeGap > o.barge_gap_ms) bargeMs = 0; }
      if (bargeMs >= o.barge_ms) { bargeSent = true; emit({e: 'barge', at: t}); }
    }
    send(pcm);
    if (edge) emit({e: 'vad', s: edge > 0 ? 1 : 0, at: t});
    if (edge === 1 && state === 'window') setState('awake');
    if (state !== 'speaking' && !busy && !talking && t - lastActivity >= o.window_s * 1000) sleep('window');
  }
  function wake() {
    relaxFrom = relaxTurn = t;            // the wake word fired (sherpa) or matched (transcript probe)
    lastActivity = t;
    if (state === 'probe') { setState('awake'); return; }
    if (state !== 'sleep') { setState('awake'); return; }
    setState('awake'); openStt(o.wake_preroll_ms);
  }
  function probeResult(hit) {
    if (state !== 'probe') return;
    if (hit) wake(); else { closeStt(); ring.length = 0; setState('sleep'); }
  }
  // R7-A: only the window timer passes why 'window' (the server may then transcribe the buffer); a sleep() called from
  // outside (MUTE, Stop) has no why, and its audio is always dropped
  function sleep(why) { relaxRun = relaxBursts = 0; bargeEnd = false; closeStt(); setState('sleep', why === 'window' ? 'window' : undefined); }
  function hold(on) {
    if (on) { if (!held) heldSince = t; held = true; tailLeft = 0; relaxRun = relaxBursts = 0; }
    else if (held) {
      held = false; tailLeft = o.cue_tail_ms; relaxFrom = t;
      if (bargeEnd) {                      // the cue after a barge ended: close the interrupting run (vad 0)
        bargeEnd = false;
        if (speech) { speech = false; loud = 0; quietMs = 0; if (state !== 'sleep') emit({e: 'vad', s: 0, at: t}); }
      }
    }
  }
  function dropPreroll() { ring.length = 0; }   // AUD-R3-02: Stop leaves no retained audio a late wake could forward
  // the server accepted the barge (its stop with the done cue arrived): the end of that cue closes the run. A barge
  // the server refused (a clarify answer, the reply already over, another engine) closes nothing (review 4)
  function bargeAck() { if (bargeSent) bargeEnd = true; }
  function setSpeaking(on) {
    if (on && state !== 'speaking') { bargeMs = bargeGap = 0; bargeSent = false; }
    if (on) { if (state === 'awake' || state === 'window') setState('speaking'); }   // D1: a probe stays a probe (wake word first)
    else if (state === 'speaking') { lastActivity = t; relaxFrom = relaxTurn = t; setState('window'); }
  }
  // Reply in sleep (ride of 5 Dec): at speed the window timer cut the rider mid-sentence, the server kept his words and
  // answered, and her reply played into a sleeping gate, so no window followed it. The page calls this when a reply
  // to his own turn starts while asleep (never for a notice, never muted or stopped): straight to speaking, with no
  // pre-roll (the sleep ring is not his words) and no wake frame, so her end gives the usual window.
  function replyOpen() {
    if (state !== 'sleep') return false;
    ring.length = 0; relaxRun = relaxBursts = 0; bargeMs = bargeGap = 0; bargeSent = false; bargeEnd = false;
    speech = false; loud = 0; quietMs = 0;   // review: a run begun in sleep sent no start edge, so it must send no end
    lastActivity = t; relaxFrom = relaxTurn = t;
    setState('speaking', 'reply');          // first: the page's 'open' handler sees speaking (no live session for it)
    openStt(0);
    return true;
  }
  function heard() { lastActivity = lastHeard = t; }   // R3-5: Scribe recognised speech now (it may be under the VAD threshold)
  function setBusy(on) { busy = !!on; if (!busy) { lastActivity = t; relaxFrom = relaxTurn = t; } }
  function setSpeed(kmh) { speed = Number.isFinite(kmh) ? kmh : 0; }
  function configure(opts2) {            // hello.cfg from the server (undefined values keep the defaults)
    for (const [k, v] of Object.entries(opts2 || {})) if (v !== undefined && v !== null) o[k] = v;
    ringMax = Math.max(1, Math.round(Math.max(o.preroll_ms, o.wake_preroll_ms) / FRAME));
  }
  function setEngine(name) { o.engine = name === 'transcript' ? 'transcript' : 'sherpa'; }
  function takeSentMs() { const s = sentMs; sentMs = 0; return s; }
  return {feed, hold, bargeAck, replyOpen, held: () => held || tailLeft > 0, wake, probeResult, sleep, dropPreroll, setSpeaking, setBusy, heard, setSpeed, threshold, takeSentMs, configure, setEngine, levels,
          opts: () => Object.assign({}, o),
          state: () => state, speech: () => speech, isOpen: () => open, now: () => t, prerollFrames: () => ring.length,
          level: () => lastDb};
}
if (typeof module === 'object' && module.exports) module.exports = {RideGate, rideFrameDb, RIDE_GATE_DEFAULTS};
