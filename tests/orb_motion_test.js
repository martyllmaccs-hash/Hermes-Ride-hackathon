// P4: the orb's motion signals on synthetic rides (static/orb_motion.js). Prints {checks, failures}.
// The "bike" frame is x forward, y left, z up. The phone is mounted with its screen facing the rider, tilted back
// by `tilt` degrees (0 = upright); samples are generated in the bike frame and turned into the phone frame.
// A motorcycle is not a car: in a coordinated turn the accelerometer keeps reading along the BIKE's vertical axis,
// only stronger (g / cos(lean)), so lean cannot come from the accelerometer. It comes from the gyro: the roll rate
// about forward, held by the turn rate (sin(lean) = v * yaw_rate_about_bike_down / g). These tests pin that.
// 12 Dec 2026, the fluid orb (build-brief rulings 1, 4 and 7): the module now gives only lean, lon (baseline removed,
// 0.15 s low-pass) and the mount angle; the fluid drop (orb_fluid.js, tests/orb_fluid_test.js) does the rest. The old
// frame() checks (squash, shift, shear, the counter-rotating light --mr, bump wobble, load, gain 0-2 scaling) were
// rewritten to that decision: bumps, load and sideways kicks must now leave lean and lon alone, and the gain is on/off.
'use strict';
const path = require('path');
const {RideOrbMotion, rideOrbMotionGain} = require(path.join(__dirname, '..', 'static', 'orb_motion.js'));

let checks = 0;
const failures = [];
function eq(name, got, want) { checks++; if (JSON.stringify(got) !== JSON.stringify(want)) failures.push({name, got, want}); }
function ok(name, cond, info) { checks++; if (!cond) failures.push({name, got: info}); }
const G = 9.81, RAD = Math.PI / 180;

function mount(tilt) {                     // bike frame -> phone frame (x screen right, y screen top, z out of the screen)
  const b = tilt * RAD, xp = [0, -1, 0], yp = [Math.sin(b), 0, Math.cos(b)], zp = [-Math.cos(b), 0, Math.sin(b)];
  const dot = (a, v) => a[0] * v[0] + a[1] * v[1] + a[2] * v[2];
  return v => [dot(xp, v), dot(yp, v), dot(zp, v)];
}
// one ride: fn(s) -> {f: specific force in g (bike frame; at rest [0,0,1]), rot: deg/s (bike frame), spd: m/s|null|undefined}
// 60 Hz samples; state() read every 50 ms into `states`. o.spec: the W3C sign (the vector points up at rest).
function ride(m, secs, fn, o) {
  o = Object.assign({tilt: 30, hz: 60, t0: 0, split: false}, o || {});
  const P = mount(o.tilt), states = [], n = Math.round(secs * o.hz);
  let nextRead = o.t0, lastSpd = -Infinity;
  for (let i = 1; i <= n; i++) {
    const s = i / o.hz, t = o.t0 + s * 1000, x = fn(s);
    const f = P(x.f || [0, 0, 1]).map(v => v * G * (o.spec ? 1 : -1));       // iOS: at rest the vector points down
    const sample = o.split ? {g: f.map(v => v * 0.9), la: f.map(v => v * 0.1)} : {g: f, la: [0, 0, 0]};
    sample.rot = x.rot === null ? null : P(x.rot || [0, 0, 0]);
    if (x.spd !== undefined && t - lastSpd >= 1000) { m.setSpeed(x.spd, t); lastSpd = t; }     // GPS: 1 Hz
    m.feed(sample, t);
    if (t >= nextRead) { nextRead += 50; states.push(m.state()); }
  }
  return {states, cur: m.state(), t1: o.t0 + secs * 1000};
}
const rest = () => ({});
// a coordinated turn at `lean` degrees (+ right) and v m/s: roll in over 1 s, hold. What the phone really senses.
function turn(lean, v, o) {
  o = Object.assign({rollS: 1, spd: v}, o || {});
  return s => {
    const th = lean * Math.min(1, s / o.rollS), om = G * Math.tan(th * RAD) / v / RAD;       // world yaw rate, deg/s
    return {f: [0, 0, 1 / Math.cos(th * RAD)],
            rot: [s < o.rollS ? lean / o.rollS : 0, -om * Math.sin(th * RAD), -om * Math.cos(th * RAD)], spd: o.spd};
  };
}
const most = (states, k) => states.reduce((a, s) => Math.abs(s[k]) > Math.abs(a) ? s[k] : a, 0);
const finite = s => ['lean', 'lon', 'ma', 'n'].every(k => Number.isFinite(s[k]));

// ---- 1. the module's surface: lean, lon and the mount angle; nothing else is left to drive the orb
{
  const m = RideOrbMotion();
  eq('fluid orb: state() is lean, lon, ma, n (bump, load, sway gone)', Object.keys(m.state()).sort(), ['lean', 'lon', 'ma', 'n']);
  eq('fluid orb: no frame() (the drop decides what is drawn), no squash/shear/shift keys exported',
     [typeof m.frame, 'RIDE_ORB_MOTION_KEYS' in require(path.join(__dirname, '..', 'static', 'orb_motion.js'))], ['undefined', false]);
  eq('no samples: zero state', m.state(), {lean: 0, lon: 0, ma: 0, n: 0});
  const r = ride(m, 6, rest);
  const s = r.cur;
  ok('rest: lean and lon about 0', Math.abs(s.lean) < 0.5 && Math.abs(s.lon) < 0.01 && s.n === 360, s);
  ok('rest: every reading finite', r.states.every(finite), r.states.find(x => !finite(x)));
}
// ---- 2. a steady coordinated turn: accelerometer along bike-down at g/cos(lean), yaw about down, speed known
for (const [lean, v] of [[30, 20], [-30, 20], [20, 12], [-40, 28]]) {
  const m = RideOrbMotion();
  ride(m, 3, rest, {});
  const r = ride(m, 6, turn(lean, v), {t0: 3000});
  const s = m.state();
  ok(`turn ${lean} deg at ${v} m/s: lean has the right sign and rough size (got ${s.lean.toFixed(1)})`, Math.abs(s.lean - lean) <= 6, s);
  ok(`turn ${lean}: the turn's extra load (g / cos lean) is not braking or accelerating`, Math.abs(most(r.states, 'lon')) < 0.03, most(r.states, 'lon'));
}
{   // the turn holds for a long corner (the turn rate keeps it; a leaky gyro integral alone would fade)
  const m = RideOrbMotion();
  ride(m, 2, rest);
  ride(m, 25, turn(30, 20), {t0: 2000});
  ok('long corner (25 s): lean still about 30', Math.abs(m.state().lean - 30) <= 6, m.state());
  ride(m, 5, s => ({f: [0, 0, 1], rot: [s < 1 ? -30 : 0, 0, 0], spd: 20}), {t0: 27000});
  ok('and upright again after the corner', Math.abs(m.state().lean) < 4, m.state());
}
// ---- 3. a pure accelerometer roll (gravity turns in the screen plane, the gyro says nothing): not a lean
{
  const m = RideOrbMotion();
  ride(m, 3, rest);
  const a = 30 * RAD;
  const r = ride(m, 8, () => ({f: [0, Math.sin(a), Math.cos(a)], rot: [0, 0, 0], spd: 20}), {t0: 3000});
  ok('accel-only roll of 30 deg, no rotation rate: no lean', Math.abs(m.state().lean) < 3 && Math.abs(most(r.states, 'lean')) < 3, m.state());
}
{   // a steady lateral G with no rotation (a car's corner): also not a lean, and not lon
  const m = RideOrbMotion();
  ride(m, 3, rest);
  const r = ride(m, 6, () => ({f: [0, 0.5, 1], rot: [0, 0, 0], spd: 20}), {t0: 3000});
  ok('lateral 0.5 g without rotation: no lean, no lon', Math.abs(m.state().lean) < 3 && Math.abs(most(r.states, 'lon')) < 0.03, m.state());
}
// ---- 4. no speed (GPS off): the roll rate alone, leaking back to upright
{
  const m = RideOrbMotion();
  ride(m, 2, rest);
  ride(m, 1.5, turn(30, 20, {spd: undefined}), {t0: 2000});
  ok('no GPS: the roll-in shows at once (gyro)', m.state().lean > 20, m.state());
  ride(m, 40, s => ({f: [0, 0, 1 / Math.cos(30 * RAD)], rot: [0, 0, 0]}), {t0: 3500});
  ok('no GPS: it leaks back to upright (drift never sticks)', Math.abs(m.state().lean) < 3, m.state());
  const m2 = RideOrbMotion();
  ride(m2, 2, rest);
  ride(m2, 4, turn(30, 20, {spd: null}), {t0: 2000});
  ok('speed null (no fix): same fallback, no crash', Number.isFinite(m2.state().lean) && m2.state().lean > 5, m2.state());
  const m3 = RideOrbMotion();
  ride(m3, 2, rest);
  ride(m3, 3, s => Object.assign(turn(30, 20)(s), {rot: null}), {t0: 2000});
  eq('no gyro at all: upright', m3.state().lean, 0);
}
{   // a stale speed stops holding the lean: after 3 s without a fix the turn rate is not trusted
  const m = RideOrbMotion();
  m.setSpeed(20, 0);
  ride(m, 2, rest);
  ride(m, 30, s => ({f: [0, 0, 1 / Math.cos(30 * RAD)], rot: turn(30, 20)(s).rot}), {t0: 2000});
  ok('stale speed: the lean leaks away', Math.abs(m.state().lean) < 6, m.state());
}
// ---- 5. braking reads negative lon, accelerating positive, in g, the slow baseline removed, low-passed 0.15 s
{
  const m = RideOrbMotion();
  ride(m, 3, rest);
  const r = ride(m, 2, () => ({f: [-0.5, 0, 1]}), {t0: 3000});
  ok(`brake 0.5 g: lon about -0.5 (got ${m.state().lon.toFixed(3)}; after 2 s the 30 s baseline and the slow up axis take about 0.06)`, Math.abs(m.state().lon + 0.5) < 0.08, m.state());
  ok('brake: lon never overshoots (no spring left here: the drop has its own)', most(r.states, 'lon') >= -0.5 - 1e-9, most(r.states, 'lon'));
  const at = k => r.states[k].lon;                 // states every 50 ms: index 3 = about 167 ms in (the 0.15 s low-pass)
  ok(`brake: the 0.15 s low-pass (about 63 % after 150 ms: ${at(3).toFixed(3)} at 167 ms)`, at(3) < -0.29 && at(3) > -0.36, r.states.slice(0, 5).map(x => +x.lon.toFixed(3)));
  ok('brake: no lean from braking', Math.abs(m.state().lean) < 0.5, m.state());
  const back = ride(m, 3, rest, {t0: 5000});
  // the 30 s baseline moved during the 2 s brake: after release lon shows that residue for a while, about +0.03 g,
  // inside the drop's 0.02 to 0.06 g fade (ruling 6: the faint bulge it leaves is a feature, no extra suppression)
  ok(`brake released: lon back near 0, the baseline residue under 0.06 g (got ${back.cur.lon.toFixed(3)})`, back.cur.lon > 0 && back.cur.lon < 0.06, back.cur);
  const m2 = RideOrbMotion();
  ride(m2, 3, rest);
  ride(m2, 2, () => ({f: [0.4, 0, 1]}), {t0: 3000});
  ok(`accelerate 0.4 g: lon about +0.4 (got ${m2.state().lon.toFixed(3)})`, Math.abs(m2.state().lon - 0.4) < 0.07, m2.state());
  // an upright phone (forward is into the screen) and a flat one (forward is the top edge) behave the same way
  for (const tilt of [0, 85]) {
    const q = RideOrbMotion();
    ride(q, 3, rest, {tilt});
    ride(q, 2, () => ({f: [-0.5, 0, 1]}), {tilt, t0: 3000});
    ok(`brake with the phone tilted back ${tilt} deg: lon about -0.5`, Math.abs(q.state().lon + 0.5) < 0.08, q.state());
  }
  const lin = g => { const q = RideOrbMotion(); ride(q, 3, rest); ride(q, 1.5, () => ({f: [g, 0, 1]}), {t0: 3000}); return q.state().lon; };
  const l3 = lin(-0.3), l6 = lin(-0.6), l10 = lin(-1.0);
  ok(`lon is linear in g (the drop's tail is linear in lon): 0.3 / 0.6 / 1.0 g -> ${[l3, l6, l10].map(x => x.toFixed(3))}`,
     Math.abs(l6 / l3 - 2) < 0.02 && Math.abs(l10 / l3 - 10 / 3) < 0.03, [l3, l6, l10]);
}
// ---- 6. bumps, load and sideways kicks no longer move anything (ruling 7: no vertical displacement from bumps or load)
{
  const m = RideOrbMotion();
  ride(m, 3, rest);
  const hit = ride(m, 1.5, s => ({f: [0, 0, s < 0.07 ? 2 : 1]}), {t0: 3000});
  ok('bump (1 g for 70 ms): lon and lean stay about 0', Math.abs(most(hit.states, 'lon')) < 0.02 && Math.abs(most(hit.states, 'lean')) < 0.5, [most(hit.states, 'lon'), most(hit.states, 'lean')]);
  const vib = ride(m, 4, s => ({f: [0, 0, 1 + 0.1 * Math.sin(2 * Math.PI * 25 * s)]}), {t0: 4500, hz: 100});
  ok('engine vibration (0.1 g at 25 Hz, vertical): lon stays about 0', Math.abs(most(vib.states, 'lon')) < 0.02, most(vib.states, 'lon'));
  const dip = ride(m, 2, () => ({f: [0, 0, 1.4]}), {t0: 8500});
  ok('a dip (1.4 g load for 2 s): lon stays about 0', Math.abs(most(dip.states, 'lon')) < 0.03, most(dip.states, 'lon'));
  const kick = ride(m, 1, s => ({f: [0, s < 0.1 ? 0.6 : 0, 1], rot: [0, 0, 0]}), {t0: 10500});
  ok('a sideways kick (0.6 g for 100 ms, no rotation): lon and lean stay about 0', Math.abs(most(kick.states, 'lon')) < 0.03 && Math.abs(most(kick.states, 'lean')) < 0.5, kick.cur);
}
// ---- 7. the gain setting (ruling 4): 0 = off, any other value = on (1); reduced motion = off
{
  eq('gain: default 1, 0 off, every other value 1 (no scaling): 5, -1, junk, null, 1.5, 2, "0"',
     [rideOrbMotionGain({}), rideOrbMotionGain({orb_motion: 0}), rideOrbMotionGain({orb_motion: 5}), rideOrbMotionGain({orb_motion: -1}),
      rideOrbMotionGain({orb_motion: 'x'}), rideOrbMotionGain(null), rideOrbMotionGain({orb_motion: '1.5'}), rideOrbMotionGain({orb_motion: 2}),
      rideOrbMotionGain({orb_motion: '0'})], [1, 0, 1, 1, 1, 1, 1, 1, 0]);
  eq('gain: prefers-reduced-motion means 0', [rideOrbMotionGain({orb_motion: 2}, true), rideOrbMotionGain({}, true)], [0, 0]);
  const off = RideOrbMotion({gain: 0});
  ride(off, 3, turn(30, 20));
  eq('gain 0: no sample taken, nothing moves', off.state(), {lean: 0, lon: 0, ma: 0, n: 0});
  const brake = () => ({f: [-0.3, 0, 1]});
  const lonAt = g => { const m = RideOrbMotion({gain: g}); ride(m, 3, rest); ride(m, 2, brake, {t0: 3000}); return [m.gain(), +m.state().lon.toFixed(6)]; };
  const a = lonAt(1), b = lonAt(2), c = lonAt(0.5);
  eq('gain 2 and 0.5 are just "on": the same lon as 1 (the drop is full at 1 g)', [b, c], [a, a]);
  const m = RideOrbMotion();
  ride(m, 2, rest);
  m.setGain(0);
  const before = m.state().n;
  ride(m, 1, brake, {t0: 2000});
  eq('setGain(0) later: samples ignored', [m.gain(), m.state().n], [0, before]);
  m.setGain(2);
  eq('setGain(2): on (1)', m.gain(), 1);
  const w = RideOrbMotion();
  ride(w, 2, rest);
  const wild = ride(w, 3, s => ({f: [5 * Math.sin(9 * s), 4 * Math.cos(7 * s), 1 + 6 * Math.sin(40 * s)], rot: [900 * Math.sin(3 * s), 500, -700], spd: 60}), {t0: 2000});
  ok('absurd input: every reading finite, lean within 70 deg, lon within 3 g', wild.states.every(s => finite(s) && Math.abs(s.lean) <= 70 && Math.abs(s.lon) <= 3), wild.states.find(s => !finite(s)));
}
// ---- 8. conventions and robustness
{
  const run = o => { const m = RideOrbMotion(o.opts); ride(m, 3, rest, o); ride(m, 2, s => (s < 1 ? {f: [-0.5, 0, 1]} : turn(25, 20)(s - 1)), Object.assign({t0: 3000}, o)); return m.state(); };
  const ios = run({});
  const near = (a, b) => Math.abs(a.lean - b.lean) < 0.5 && Math.abs(a.lon - b.lon) < 0.01 && Math.abs(a.ma - b.ma) < 1;
  ok('the iOS run itself: leaning right after the brake', ios.lean > 15, ios);
  ok('W3C sign convention (vector up at rest, gdown: false): the same readings', near(run({spec: true, opts: {gdown: false}}), ios), ios);
  ok('gravity and linear acceleration split by the OS: the same readings (only their sum is used)', near(run({split: true}), ios), ios);
  // the telemetry calibration's forward axis is used when it agrees with the mount (its sign is not trusted)
  const P = mount(30);
  const withCal = fwd => { const m = RideOrbMotion(); m.setCal({down: P([0, 0, -1]), forward: P(fwd), sign: 1}); ride(m, 3, rest); ride(m, 2, () => ({f: [-0.5, 0, 1]}), {t0: 3000}); return m.state(); };
  const c1 = withCal([1, 0, 0]), c2 = withCal([-1, 0, 0]), c3 = withCal([0, 1, 0]);
  ok('cal.forward (either sign) gives the same brake as the mount guess', c1.lon < -0.42 && JSON.stringify(c1) === JSON.stringify(c2), [c1, c2]);
  ok('a cal.forward far from the mount axis (sideways) is ignored', c3.lon < -0.42, c3);
  const m = RideOrbMotion();
  m.setCal(null); m.setCal({down: [0, 0, 0], forward: null});
  ride(m, 1, rest);
  ok('junk calibration: no crash, finite', finite(m.state()), m.state());
}
{   // landscape (device turned 90 deg counter-clockwise: its +x is up, tilted back 30): fed in the phone frame
  const b = 30 * RAD, up = [Math.cos(b), 0, Math.sin(b)], fwd = [Math.sin(b), 0, -Math.cos(b)];
  const feed = (m, secs, t0, lonG) => { for (let i = 1; i <= secs * 60; i++) m.feed({g: up.map(v => -G * v), la: fwd.map(v => -G * lonG * v), rot: [0, 0, 0]}, t0 + i * 1000 / 60); return m.state(); };
  const m = RideOrbMotion({screenAngle: 90});        // the page rotated with the screen
  feed(m, 3, 0, 0);
  const br = feed(m, 2, 3000, -0.5);
  ok('landscape (screen angle 90): the brake reads as braking, the up axis is the rotated screen\'s', br.lon < -0.42 && Math.abs(br.ma) < 2, br);
  const p = RideOrbMotion();                         // the same pose, but the page did not rotate (orientation lock)
  feed(p, 3, 0, 0);
  const lk = feed(p, 2, 3000, -0.5);
  ok('landscape with a locked page: the orb\'s up axis turns 90 deg (ma; the tail follows it), the brake still reads', Math.abs(Math.abs(lk.ma) - 90) < 3 && lk.lon < -0.42, lk);
}
{   // gaps and junk samples
  const m = RideOrbMotion();
  ride(m, 2, rest);
  m.feed(null, 2100); m.feed({}, 2110); m.feed({g: [NaN, 0, 0], la: [0, 0, 0]}, 2120);
  const r = ride(m, 1, () => ({f: [-0.4, 0, 1]}), {t0: 60000});       // a 58 s gap (the page was in the background)
  ok('junk samples and a long gap: finite, sane', r.states.every(finite) && r.cur.lon < -0.3, r.cur);
  m.reset();
  eq('reset: zero state until samples come', m.state(), {lean: 0, lon: 0, ma: 0, n: 0});
}
console.log(JSON.stringify({checks, failures}));
