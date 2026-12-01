// R8 (A1): the adaptive VAD threshold. Prints {checks, failures}.
// With floor_db > 0 the loud threshold is max(base_db, noise floor + floor_db) instead of the speed formula
// min(base_db + k*speed, cap_db). The floor is a low percentile (floor_pct) of the last floor_ms of live frames (held
// cue frames and exact digital zeros are not evidence and are left out). floor_db 0 = the speed formula, as before.
// Measured basis (ride 30 Nov): the phone pins the rider's voice near -8 dB at every speed while the wind lifts the
// floor; at 40-70 km/h the speed formula left 0.4 voiced runs per 10 s, the floor rule 6.4 (offline replay, 46 clips).
// Also R8 (A0): levels(), the per-second mic summary the page adds to the 1 Hz ride log.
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
const zeros = () => new Int16Array(320);
// rider at speed: syllables of 400 ms at `voice` dB, 150 ms dips to the wind floor, a 600 ms breath every 3 s
function rider(i, voice, wind) {
  const ms = (i * 20) % 3000;
  if (ms >= 2400) return noise(wind, i + 1);
  return (ms % 550) < 400 ? noise(voice, i + 1) : noise(wind, i + 1);
}
function rig(opts) {
  const ev = [];
  const g = RideGate(Object.assign({base_db: -18, k: 0.15, cap_db: -5}, opts || {}), e => ev.push(e));
  return {g, ev, sleeps: () => ev.filter(e => e.e === 'state' && e.s === 'sleep').length};
}

// 1. floor_db 0 (the default) keeps the speed formula exactly
{
  const r = rig();
  r.g.setSpeed(60);
  eq('1 default: speed formula at 60 km/h', +r.g.threshold().toFixed(2), -9);
  for (let i = 0; i < 200; i++) r.g.feed(noise(-30, i + 1));
  eq('1 default: a learned floor changes nothing', +r.g.threshold().toFixed(2), -9);
  eq('1 default floor_db is 0', r.g.opts().floor_db, 0);
}

// 2. floor mode: the threshold follows the wind, never below base_db
{
  const r = rig({floor_db: 6});
  r.g.setSpeed(60);
  eq('2 no floor yet: strict (cap_db, review fix 11)', +r.g.threshold().toFixed(2), -5);
  for (let i = 0; i < 200; i++) r.g.feed(noise(-20, i + 1));
  const th = r.g.threshold();
  ok('2 wind -20 dB: threshold about -14', th > -15 && th < -13, th);
  for (let i = 0; i < 200; i++) r.g.feed(noise(-45, i + 1));
  eq('2 quiet: never below base_db', +r.g.threshold().toFixed(2), -18);
}

// 3. the 30 Nov failure: rider at -11 dB over -20 dB wind at 60 km/h stays awake under the floor rule and is cut by
//    the speed rule (threshold -9) after window_s
for (const [name, opts, wantSleeps] of [['speed rule', {}, 1], ['floor rule', {floor_db: 6}, 0]]) {
  const r = rig(Object.assign({engine: 'sherpa'}, opts));
  r.g.setSpeed(60);
  for (let i = 0; i < 150; i++) r.g.feed(noise(-20, i + 1));     // 3 s of wind before the wake (the floor warms in sleep)
  r.g.wake();
  for (let i = 0; i < 1000; i++) r.g.feed(rider(i, -11, -20));    // 20 s of talking
  eq(`3 ${name}: sleeps while the rider talks at 60 km/h`, r.sleeps(), wantSleeps);
}

// 4. steady wind alone: the window still closes (the floor learns it), within window_s plus a short catch-up
{
  const r = rig({engine: 'sherpa', floor_db: 6, window_s: 10});
  r.g.setSpeed(80);
  for (let i = 0; i < 150; i++) r.g.feed(noise(-25, i + 1));
  r.g.wake();
  let at = null;
  for (let i = 0; i < 500 && at === null; i++) { r.g.feed(noise(-25, i + 7)); if (r.sleeps()) at = i * 0.02; }
  ok('4 steady wind: window closes within 10.5 s', at !== null && at <= 10.5, at);
  // a jump in wind (-25 -> -14 dB): loud until the floor catches up, then the window closes
  const q = rig({engine: 'sherpa', floor_db: 6, window_s: 10});
  q.g.setSpeed(80);
  for (let i = 0; i < 150; i++) q.g.feed(noise(-25, i + 1));
  q.g.wake();
  let at2 = null;
  for (let i = 0; i < 1500 && at2 === null; i++) { q.g.feed(noise(-14, i + 7)); if (q.sleeps()) at2 = i * 0.02; }
  // the floor may rise only floor_rise_dbs (1.5 dB/s) so a long sentence is not learned as wind; the price is that an
  // 11 dB wind jump holds the window about 7 s longer (16.7 s measured)
  ok('4 wind jump: window still closes within 20 s', at2 !== null && at2 <= 20, at2);
}

// 5. exact digital zeros (iOS processing while a reply plays) and held cue frames do not pull the floor down
{
  const r = rig({floor_db: 6});
  for (let i = 0; i < 200; i++) r.g.feed(noise(-20, i + 1));
  const before = r.g.threshold();
  for (let i = 0; i < 150; i++) r.g.feed(zeros());
  r.g.hold(true);
  for (let i = 0; i < 150; i++) r.g.feed(noise(-60, i + 1));
  r.g.hold(false);
  eq('5 zeros and held frames leave the floor alone', +r.g.threshold().toFixed(1), +before.toFixed(1));
}

// 6. live tuning: configure({floor_db}) switches the rule mid-stream, 0 switches back
{
  const r = rig();
  r.g.setSpeed(60);
  for (let i = 0; i < 200; i++) r.g.feed(noise(-20, i + 1));
  r.g.configure({floor_db: 6});
  const th = r.g.threshold();
  ok('6 switched on mid-ride: floor rule at once', th > -15 && th < -13, th);
  r.g.configure({floor_db: 0});
  eq('6 switched off: speed formula', +r.g.threshold().toFixed(2), -9);
}

// 7. A0: levels() summarises the frames since the last call (dB percentiles, threshold, floor, longest loud run under
//    the rule in use and under the other rule, ms of zero or held audio), then starts again; null with no frames
{
  const r = rig();
  r.g.setSpeed(60);
  eq('7 no frames: null', r.g.levels(), null);
  for (let i = 0; i < 25; i++) r.g.feed(noise(-20, i + 1));
  for (let i = 0; i < 20; i++) r.g.feed(noise(-11, i + 1));     // 400 ms at -11: loud for the floor rule only
  for (let i = 0; i < 5; i++) r.g.feed(zeros());
  const lv = r.g.levels();
  eq('7 keys', Object.keys(lv).sort(), ['alt', 'floor', 'p20', 'p50', 'p90', 'run', 'thr', 'zero']);
  ok('7 p20 is the wind', lv.p20 > -21 && lv.p20 < -19, lv.p20);
  ok('7 p90 is the voice', lv.p90 > -12 && lv.p90 < -10, lv.p90);
  eq('7 zero ms', lv.zero, 100);
  eq('7 thr is the speed rule in use', lv.thr, -9);
  eq('7 run under the speed rule: none', lv.run, 0);
  eq('7 alt: the floor rule would have heard 400 ms', lv.alt, 400);
  eq('7 starts again after a read', r.g.levels(), null);
  for (let i = 0; i < 10; i++) r.g.feed(noise(-20, i + 1));
  eq('7 one decimal', Number.isInteger(r.g.levels().p50 * 10), true);
}

// 8. review fixes. A ceiling: a wind floor near the voice never lifts the bar over cap_db
{
  const r = rig({floor_db: 6});
  for (let i = 0; i < 200; i++) r.g.feed(noise(-9, i + 1));
  eq('8 ceiling: floor -9 + 6 is capped at cap_db', +r.g.threshold().toFixed(2), -5);
}
// 9. 20 s of talking whose pauses never fall to the wind (syllables -8 dB, dips -16 dB, wind -30 dB) is not learned as
//    wind: the floor's rise limit keeps the rider awake. (A sound whose level stays within ~4 dB for 15 s or more
//    cannot be told from wind by any energy VAD; review probe: asleep at 18 s. Real speech dips far deeper: on the
//    30 Nov clips p10 sat 15-25 dB under p90.)
{
  const r = rig({engine: 'sherpa', floor_db: 6});
  r.g.setSpeed(50);
  for (let i = 0; i < 150; i++) r.g.feed(noise(-30, i + 1));
  r.g.wake();
  for (let i = 0; i < 1000; i++) r.g.feed(rider(i, -8, -16));
  eq('9 long sentence, shallow pauses: no sleep, speech still on', [r.sleeps(), r.g.speech()], [0, true]);
}
// 9b. near-flat talking (dips only 4 dB under the syllables): the floor's rise limit keeps him awake longer before the
//     floor catches up (measured: 13.8 s without the limit, 18 s with it)
{
  const r = rig({engine: 'sherpa', floor_db: 6});
  r.g.setSpeed(50);
  for (let i = 0; i < 150; i++) r.g.feed(noise(-30, i + 1));
  r.g.wake();
  let at = null;
  for (let i = 0; i < 1000 && at === null; i++) { r.g.feed(rider(i, -8, -12)); if (r.sleeps()) at = i * 0.02; }
  ok('9b near-flat talking: awake for at least 16 s', at === null || at >= 16, at);
}
// 10. levels(): a loud run that crosses a second boundary is reported at its full length
{
  const r = rig();
  for (let i = 0; i < 30; i++) r.g.feed(noise(-40, i + 1));
  r.g.levels();
  for (let i = 0; i < 40; i++) r.g.feed(noise(-10, i + 1));
  r.g.levels();
  for (let i = 0; i < 35; i++) r.g.feed(noise(-10, i + 1));
  eq('10 run carries across seconds', r.g.levels().run, 1500);
}
// 11. floor mode before the floor is known is strict (cap_db): a page start in wind opens no probe
{
  const r = rig({floor_db: 6, engine: 'transcript'});
  eq('11 warm-up: cap_db', +r.g.threshold().toFixed(2), -5);
  for (let i = 0; i < 25; i++) r.g.feed(noise(-15, i + 1));
  eq('11 warm-up wind opened no probe', r.g.state(), 'sleep');
}
// 12. a margin under 3 dB is off (the speed formula), as in the adapter, the core and the tool
{
  const r = rig({floor_db: 2});
  r.g.setSpeed(60);
  for (let i = 0; i < 200; i++) r.g.feed(noise(-20, i + 1));
  eq('12 floor_db 2 = off', +r.g.threshold().toFixed(2), -9);
}

console.log(JSON.stringify({checks, failures}));
