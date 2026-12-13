// P4: what the orb needs from the motorcycle. Pure: the page feeds every DeviceMotion sample (feed), the GPS speed
// (setSpeed) and the telemetry calibration (setCal); orb.js reads state() on its 16 ms grid while the orb is awake and
// hands lean and lon to the fluid drop (orb_fluid.js), which decides whether anything is drawn. No timer, no
// animation frame; tests/orb_motion_test.js runs synthetic rides through it.
//
// 12 Dec 2026, the fluid orb: only two signals move the orb now (the rider's rulings): the lean (the only
// displacement, left/right) and the braking / accelerating (the drop's tail). Bump, load, sway, the lon spring and the
// old squash / shear / shift frame are gone (the drop's own viscous spring is the dynamics), and so is the counter-
// rotating light (--mr): the highlights stay fixed to the screen.
//
// A motorcycle is not a car (10 Nov). In a turn the bike leans, and gravity + centripetal acceleration stay
// along the bike's own vertical axis: a mounted phone's accelerometer keeps reading "down", only stronger
// (|a| = g / cos(lean)). There is almost no lateral G and gravity does not roll in the screen plane, so the
// accelerometer cannot show lean. Here:
//   lean   the gyro. Roll rate about forward, integrated, and held by the turn rate while the GPS speed is fresh (3 s):
//          sin(lean) = v * yaw_rate_about_bike_down / g (telemetry.js's lean_turn idea; asin, not atan, because the
//          gyro axis is the leaned bike's down: it sees yaw * cos(lean)). Complementary filter, 1.2 s. Without a
//          speed the roll rate alone, leaking back to upright in about 8 s (gyro drift never sticks). No gyro: upright.
//   lon    braking / accelerating in g (+ accelerating): the raw accelerometer along forward, a slow (30 s) baseline
//          removed, low-passed 0.15 s
//   ma     the orb's up axis on the screen in degrees (0 on a portrait mount; 90 for a landscape mount on a page that
//          did not rotate); the mount angle, not a tilt: the drop's tail axis follows it (CSS rotation of #orbm)
// Axes (phone frame, x screen right, y screen top, z out of the screen):
//   up       cal.down from telemetry.js when it agrees with our own 30 s mean of the accelerometer, else that mean
//   forward  the mount guess: the screen faces the rider, so forward is the horizontal part of "into the screen" plus
//            "up the screen" (a flat phone: its top edge). cal.forward replaces the axis when it is within 45 deg of
//            the guess; its sign always comes from the guess (the sign of DeviceMotion's `acceleration` differs
//            between iOS and the W3C text, and the calibration's sign needs GPS).
// Only the SUM gravity + linear acceleration is used (the raw accelerometer), never the OS's split. gdown: true is
// iOS Safari's sign (the vector points down at rest, what telemetry.js calls gravity); false is the W3C sign.
// Gain (the rider's ruling, 12 Dec 2026): orb_motion 0 = off, any other value = on (1). No scaling, so the drop's
// "full tail at 1 g" holds.
'use strict';
const RIDE_ORB_MOTION_DEFAULTS = {
  gain: 1, gdown: true, screenAngle: 0,
  up_s: 30, lon_base_s: 30, lon_s: 0.15,
  lean_hold_s: 1.2, lean_leak_s: 8, yaw_s: 0.3, speed_fresh_ms: 3000,
};
function rideOrbMotionOn(v) {    // 0 = off, any other value = 1 (on); unset or junk: on
  const n = v === null || v === undefined || v === '' ? 1 : Number(v);
  return n === 0 ? 0 : 1;
}
function rideOrbMotionGain(cfg, reducedMotion) {     // hello.cfg.orb_motion -> 0 (off) or 1 (on); reduced motion: 0
  if (reducedMotion) return 0;
  return rideOrbMotionOn(cfg && cfg.orb_motion);
}

function RideOrbMotion(opts) {
  const o = Object.assign({}, RIDE_ORB_MOTION_DEFAULTS, opts || {});
  o.gain = rideOrbMotionOn(o.gain);
  const G = 9.81, RAD = Math.PI / 180;
  const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  const unit = a => { const n = Math.hypot(a[0], a[1], a[2]); return n > 1e-9 ? [a[0] / n, a[1] / n, a[2] / n] : null; };
  const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
  const flat = (v, up) => { const k = dot(v, up); return [v[0] - k * up[0], v[1] - k * up[1], v[2] - k * up[2]]; };   // horizontal part
  const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
  const vec = v => Array.isArray(v) && v.length === 3 && v.every(Number.isFinite);
  let s, cal = null, speed = null, speedT = -Infinity;

  function reset() { s = {n: 0, t: null, upL: null, lean: 0, yaw: 0, lonBase: 0, lonLP: 0, ma: 0}; }
  reset();

  function axes() {              // -> {up, fwd, right} in the phone frame, from the slow mean (and the calibration)
    let up = unit(s.upL);
    if (!up) return null;
    if (cal && vec(cal.down)) {
      let c = unit(cal.down);
      if (c) { if (dot(c, up) < 0) c = c.map(v => -v); if (dot(c, up) > 0.9) up = c; }    // within ~25 deg: trust the 60 s one
    }
    let guess = unit(flat([up[0], up[1], -1], up));
    if (!guess || Math.hypot(...flat([up[0], up[1], -1], up)) < 0.05) guess = unit(flat([0, 1, 0], up)) || [0, 1, 0];
    let fwd = guess;
    if (cal && vec(cal.forward)) {
      const c = unit(flat(cal.forward, up)), d = c ? dot(c, guess) : 0;
      if (Math.abs(d) > 0.7) fwd = d < 0 ? c.map(v => -v) : c;
    }
    return {up, fwd, right: cross(fwd, up)};
  }

  function feed(m, t) {          // {g:[3], la:[3] m/s2, rot:[3] deg/s about x, y, z | null}, t ms: every motion sample
    if (!o.gain || !m || !vec(m.g)) return;
    const la = vec(m.la) ? m.la : [0, 0, 0], k = (o.gdown ? -1 : 1) / G;
    const f = [(m.g[0] + la[0]) * k, (m.g[1] + la[1]) * k, (m.g[2] + la[2]) * k];       // specific force in g: up at rest
    const gap = s.t === null ? Infinity : t - s.t;
    const dt = gap > 0 && gap <= 500 ? Math.min(gap, 50) / 1000 : 0;                   // a gap: hold, don't integrate
    s.t = t; s.n++;
    if (!s.upL) s.upL = f.slice();
    // the first second is a plain mean (a quick start), then the slow one
    const ku = Math.max(dt / o.up_s, s.n <= 60 ? 1 / s.n : 0);
    for (let i = 0; i < 3; i++) s.upL[i] += (f[i] - s.upL[i]) * Math.min(1, ku);
    const ax = axes();
    if (!ax || !dt) return;
    const fl = dot(f, ax.fwd);
    // lean: roll rate about forward, held by the turn rate (speed fresh) or leaking to upright
    if (vec(m.rot)) {
      const roll = dot(m.rot, ax.fwd), yaw = -dot(m.rot, ax.up);                       // deg/s; a right turn is + about down
      s.yaw += (yaw - s.yaw) * Math.min(1, dt / o.yaw_s);
      const fresh = speed !== null && t - speedT <= o.speed_fresh_ms;
      const ref = fresh ? Math.asin(clamp(speed * s.yaw * RAD / G, -0.94, 0.94)) / RAD : 0;
      s.lean = clamp(s.lean + roll * dt + (ref - s.lean) * Math.min(1, dt / (fresh ? o.lean_hold_s : o.lean_leak_s)), -70, 70);
    } else { s.lean = 0; s.yaw = 0; }
    // braking / accelerating: the slow baseline removed, then a 0.15 s low-pass (the drop's spring does the rest)
    s.lonBase += (fl - s.lonBase) * dt / o.lon_base_s;
    s.lonLP = clamp(s.lonLP + (fl - s.lonBase - s.lonLP) * Math.min(1, dt / o.lon_s), -3, 3);
    // the orb's up axis on the screen (the mount angle); a flat phone keeps the last one
    const a = o.screenAngle * RAD, sr = ax.up[0] * Math.cos(a) - ax.up[1] * Math.sin(a), su = ax.up[0] * Math.sin(a) + ax.up[1] * Math.cos(a);
    if (Math.hypot(sr, su) > 0.3) s.ma = Math.atan2(sr, su) / RAD;
  }

  return {
    feed, reset,
    setSpeed(mps, t) { speed = Number.isFinite(mps) && mps >= 0 ? mps : null; speedT = t; },   // GPS, about 1 Hz
    setCal(c) { cal = c || null; },                  // telemetry.js calibration(): {down, forward, sign} or null
    setGain(g) { o.gain = rideOrbMotionOn(g); },
    setScreenAngle(deg) { o.screenAngle = Number.isFinite(deg) ? deg : 0; },
    gain: () => o.gain,
    state: () => ({lean: s.lean, lon: s.lonLP, ma: s.ma, n: s.n}),       // deg (+ right), g (+ accelerating), deg, samples
  };
}
if (typeof module === 'object' && module.exports) module.exports = {RideOrbMotion, rideOrbMotionGain, RIDE_ORB_MOTION_DEFAULTS};
