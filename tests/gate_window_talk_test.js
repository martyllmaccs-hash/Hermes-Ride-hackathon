// R9: speech under a strict VAD bar keeps the conversation window open. Prints {checks, failures}.
// Measured basis (ride 1 Dec 2026, 06:53 to 07:43, local): with the VAD bar tuned to -18 dB the rider's syllables rose over
// it in bursts of 80 to 280 ms (voiced_ms is 300), so no run counted as voiced and the window timer ran out mid sentence
// (13 sleeps with the VAD on). Fix, for the window timer only: a run over the RELAXED bar (threshold - voiced_relax_db, 8 dB)
// that holds a strict burst of 80 ms or more and either a second burst or 800 ms of body counts as talking; dips up to
// 300 ms are tolerated; it lasts at most relax_max_ms (20 s) from the last utterance start or cue end and relax_hard_ms
// (90 s) from the wake or the end of the reply. Taps, tap tails, flat noise and wind under the bar are guarded below.
'use strict';
const path = require('path');
const {RideGate} = require(path.join(__dirname, '..', 'static', 'gate.js'));

let checks = 0;
const failures = [];
function eq(name, got, want) { checks++; if (JSON.stringify(got) !== JSON.stringify(want)) failures.push({name, got, want}); }
function ok(name, cond, got) { checks++; if (!cond) failures.push({name, got}); }

function noise(db, seed) {
  let s = seed || 1; const f = new Int16Array(320), a = Math.sqrt(3) * 32768 * Math.pow(10, db / 20);
  for (let i = 0; i < 320; i++) { s = (s * 1103515245 + 12345) & 0x7fffffff; f[i] = Math.round(a * (2 * s / 0x7fffffff - 1)); }
  return f;
}
// the measured rider under a -18 dB bar: 200 ms peaks over the bar (-12 dB), 300 ms of word body under it (-24 dB, inside
// the relaxed bar of 8 dB), 200 ms dips between words (-40 dB)
const burstSpeech = i => { const m = (i * 20) % 700; return m < 200 ? noise(-12, i + 1) : m < 500 ? noise(-24, i + 1) : noise(-40, i + 1); };
// a key click or thunk: 60 ms over the bar once a second, quiet between
const taps = i => ((i * 20) % 1000) < 60 ? noise(-12, i + 1) : noise(-60, i + 1);
const flat = i => noise(-12, 7);

function rig(opts) {
  const ev = [];
  const g = RideGate(Object.assign({base_db: -18, hangover_ms: 2000, engine: 'hermes', window_s: 10, cap_db: -5}, opts || {}), e => ev.push(e));
  const run = (n, make) => { for (let i = 0; i < n; i++) g.feed(make(i)); };
  return {g, ev, run};
}

{   // after a wake: 16 s of burst speech with the bar at -18 dB. Old code: asleep after about 10 s while he spoke.
  const r = rig(); r.g.wake();
  r.run(800, burstSpeech);
  eq('R9 burst speech under a strict bar keeps the gate awake for 16 s', r.g.state(), 'awake');
}
{   // the same speech in a reply window (speaking -> window, then he talks for 16 s)
  const r = rig(); r.g.wake(); r.g.setSpeaking(true); r.g.setSpeaking(false);
  eq('R9 window is open after the reply', r.g.state(), 'window');
  r.run(800, burstSpeech);
  eq('R9 burst speech keeps the reply window open for 16 s', r.g.state(), 'awake');
}
{   // after the speech ends the gate still goes to sleep: window_s of quiet after the 2 s hangover has run
  const r = rig(); r.g.wake();
  r.run(300, burstSpeech);
  r.run(700, () => noise(-70, 3));    // 14 s of quiet
  eq('R9 quiet after speech still closes the window', r.g.state(), 'sleep');
}
{   // guards: taps and flat noise must not hold the window open
  const r = rig(); r.g.wake();
  r.run(800, taps);                   // 16 s of one 60 ms tap a second
  eq('R9 taps (60 ms a second) do not hold the window', r.g.state(), 'sleep');
  const r2 = rig(); r2.g.wake();
  r2.run(1100, flat);                 // 22 s of steady level
  eq('R9 flat noise does not hold the window past vad_alone_ms + window_s', r2.g.state(), 'sleep');
}
{   // a single tap per window does not accumulate across a long quiet: the old behaviour for transients is kept
  const r = rig(); r.g.wake();
  r.run(5, () => noise(-12, 1));      // 100 ms click
  r.run(600, () => noise(-70, 3));    // 12 s quiet
  eq('R9 one click then quiet: asleep', r.g.state(), 'sleep');
}

{   // floor mode (floor_db 6): wind 4 dB over its own floor must not be read as relaxed speech (relaxed bar >= floor + 3)
  const r = rig({floor_db: 6, hangover_ms: 2000}); r.g.wake();
  r.run(1100, i => noise(-30 + 4 * Math.sin(i / 7), i + 1));        // 22 s of gusty wind, +-4 dB
  eq('R9 floor mode: gusty wind does not hold the window', r.g.state(), 'sleep');
}
{   // review: a tap with a decay tail every 2.5 s (one strict burst per run) must not hold the window
  const r = rig(); r.g.wake();
  r.run(1500, i => { const m = (i * 20) % 2500; return m < 40 ? noise(-10, i + 1) : m < 440 ? noise(-22, i + 1) : noise(-70, i + 1); });
  eq('R9 taps with a decay tail do not hold the window', r.g.state(), 'sleep');
}
{   // review: relaxed-only extension is bounded: gusty wind just under the bar closes within relax_max_ms + window_s + slack
  const r = rig({window_s: 10}); r.g.wake();
  let s = 7; const gust = () => { s = (s * 1103515245 + 12345) & 0x7fffffff; return s / 0x7fffffff; };
  let slept = null;
  for (let i = 0; i < 4000 && slept === null; i++) { r.g.feed(noise(-24 + 6 * (gust() - 0.5) * 2 + (i % 14 < 5 ? 8 : 0), i + 1)); if (r.g.state() === 'sleep') slept = i * 0.02; }
  ok('R9 wind under the bar cannot hold the window for ever (<= 45 s)', slept !== null && slept <= 45, slept);
}
{   // 2nd audit: a long dictation (45 s of speech-like bursts under the bar) is not cut when the 20 s budget is spent:
    // every new utterance start re-arms it
  const r = rig({window_s: 15}); r.g.wake();
  for (let u = 0; u < 3; u++) {
    r.run(750, burstSpeech);                  // 15 s of speech
    r.run(110, () => noise(-70, 3));          // 2.2 s pause: the VAD hangover ends, a new start follows
  }
  eq('R9 45 s of speech in three utterances is not cut', r.g.state(), 'awake');
}
{   // 2nd audit: words with ONE strong peak and a long relaxed body (the burst-twice rule alone rejected them); pauses of
    // 740 ms between words reset the run, so each run holds a single burst
  const r = rig(); r.g.wake();
  r.run(800, i => { const m = (i * 20) % 1600; return m < 160 ? noise(-12, i + 1) : m < 860 ? noise((i % 20) < 10 ? -21 : -25, i + 1) : noise(-70, i + 1); });
  eq('R9 one peak plus a relaxed body per word holds the window for 16 s', r.g.state(), 'awake');
}
// ---- R9: the follow-up window is 15 s, counted from the end of the reply AND of the end tone (the cello cue)
const quiet = () => noise(-70, 3);
{
  const r = RideGate({}, () => {});                 // the shipped defaults
  eq('R9 default window is 15 s', r.opts().window_s, 15);
}
for (const order of ['cue starts first', 'window opens first']) {
  const g = RideGate({base_db: -18, hangover_ms: 2000, engine: 'hermes'}, () => {});
  g.wake(); g.setSpeaking(true);
  for (let i = 0; i < 1500; i++) g.feed(quiet());   // a 30 s reply
  const cello = 120;                                // an end tone of 2.4 s, held
  if (order === 'cue starts first') { g.hold(true); g.setSpeaking(false); }
  else { g.setSpeaking(false); for (let i = 0; i < 15; i++) g.feed(quiet()); g.hold(true); }   // 0.3 s gap before the cue
  for (let i = 0; i < cello; i++) g.feed(quiet());
  g.hold(false);
  for (let i = 0; i < 15; i++) g.feed(quiet());     // the cue tail
  for (let i = 0; i < 725; i++) g.feed(quiet());    // 14.5 s of quiet after the cello
  eq('R9 (' + order + ') 14.5 s after the cello: still open', g.state(), 'window');
  for (let i = 0; i < 40; i++) g.feed(quiet());     // 15.3 s
  eq('R9 (' + order + ') 15.3 s after the cello: asleep', g.state(), 'sleep');
}

console.log(JSON.stringify({checks, failures}));
