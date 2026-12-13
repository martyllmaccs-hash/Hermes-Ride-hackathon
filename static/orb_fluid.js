// The fluid orb (12 Dec 2026): a viscous drop pulled into a tail by braking and accelerating, inside a membrane ring
// that is pressed onto the body at the bow and tears at hard G, shedding particles from the torn ends. Pure: no DOM, no
// timers, no animation frames. orb.js calls step() on its 16 ms grid (DeviceMotion events and mic frames) and draws
// the result on two canvases only when step() says so. Design: orchestration/orb-fluid-20261212/design.md, sections 1
// and 3; tests/orb_fluid_test.js pins it.
//
// Lengths are in R (the orb box radius); the body at rest is RB = 0.70 R. The frame is the screen's (y down).
//   lon     g, + accelerating (orb_motion.js's baseline-removed, 0.15 s low-passed lon)
//   q, v    the signed stretch in g (+ = tail down the screen: accelerating; braking puts the tail UP) and its rate.
//           q'' = w^2 (a - q) - 2 damp w q' (1.7 Hz, damping 0.5): steady state q = a, so the tail is linear in g;
//           stepped by the exact closed form for a constant a over dt (stable and the same at 4 ms or 50 ms)
//   a       the drive: clamp(lon, -1, 1) * smoothstep(|lon|; 0.02, 0.06): sensor noise and baseline residue draw nothing
//   sharp   0..1, the needle tip forming (slow, 0.22 s) and blunting (quick, 0.08 s)
//   tear    -1..1, the membrane torn on the wake side (the sign); the rider's ruling (12 Dec 2026, "break at .4g"): it
//           never tears below 0.4 g, below that the membrane is only pressed onto the body at the bow
//   mx      the lean shift, 0.30 R * tanh(lean / 25 deg): the only displacement (no vertical shift from anything)
//   P       48 particles {x, y, vx, vy, age, life}, spawned only while torn
// step() -> bits: 1 redraw (something visible changed: the membrane at least), 2 the shift changed (one --mx write),
//                 4 the body's shape changed (the body canvas too). 0: nothing to do (cruise, rest: no paint at all).
'use strict';
const RIDE_ORB_RB = 0.70;                           // body radius at rest, in R (today's glass shell)
const RIDE_ORB_FLUID_DEFAULTS = {
  hz: 1.7, damp: 0.5, lp_s: 0.2, dead_lo: 0.03, dead_hi: 0.07, tip_k: 2.4, shrink: 0.10, form_g: 0.13,
  sharp_up_s: 0.22, sharp_dn_s: 0.08,
  // the rider's ruling, 12 Dec 2026: "Id say break at .4g". The membrane does not tear below 0.4 g; the tear target is
  // sign(q) * smoothstep(|q|; tear_lo_g, tear_hi_g) (design.md had 0.06 / 0.35)
  tear_lo_g: 0.40, tear_hi_g: 0.55,
  tear_s: 0.12, heal_s: 0.6, tear_max: 1.45,       // tear_max: the gap half-angle at a full tear, rad (83 deg)
  spawn_g: 0.06,                                    // particles need |a| above this as well as a tear
  lean_max: 0.30, lean_deg: 25, np: 48, emit0: 6, emit1: 24, eps: 0.003, rm_eps: 0.003, rm0: 0.92,
  rand: Math.random,
};

function RideOrbFluid(opts) {
  const o = Object.assign({}, RIDE_ORB_FLUID_DEFAULTS, opts || {});
  const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
  const sst = x => { x = clamp(x, 0, 1); return x * x * (3 - 2 * x); };
  const ease = (x, t, dt, tau) => x + (t - x) * (1 - Math.exp(-dt / tau));
  const RB = RIDE_ORB_RB, w = 2 * Math.PI * o.hz, wd = w * Math.sqrt(1 - o.damp * o.damp), P = [];
  for (let i = 0; i < o.np; i++) P.push({x: 0, y: 0, vx: 0, vy: 0, age: 0, life: 0});
  let s, next = 0;
  function reset() {
    s = {lp: 0, q: 0, v: 0, a: 0, sharp: 0, tear: 0, mx: 0, emit: 0, live: 0, rm: o.rm0};
    for (const p of P) p.life = 0;
  }
  reset();
  function spawn(T, md) {        // from one of the two torn ends, tangential velocity toward the wake; a full pool skips
    let p = null;
    for (let i = 0; i < o.np; i++) { next = (next + 1) % o.np; if (!(P[next].life > 0)) { p = P[next]; break; } }
    if (!p) return;
    const r = o.rand, side = r() < 0.5 ? -1 : 1, ph = Math.PI - T * o.tear_max * (0.9 + 0.25 * r()), v = 0.25 + 0.35 * r();
    p.x = side * s.rm * Math.sin(ph); p.y = -md * s.rm * Math.cos(ph);
    p.vx = side * v * Math.cos(ph); p.vy = md * v * Math.sin(ph); p.age = 0; p.life = 0.8 + 0.7 * r();
  }
  // dt s, lon g (+ accelerating), lean deg (+ right), rm the ring radius in R (undefined: unchanged) -> bits (above)
  function step(dt, lon, lean, rm) {
    dt = Number.isFinite(dt) ? clamp(dt, 0, 0.05) : 0;
    lon = Number.isFinite(lon) ? lon : 0; lean = Number.isFinite(lean) ? lean : 0;
    // review, 12 Dec: road and engine vibration at cruise (1 m/s2 rms, random) redrew the drop ~33 times a second through
    // the 0.15 s lon low-pass alone; this 0.2 s input low-pass and the 0.03-0.07 g fade bring it to ~1/s (0.5 m/s2: 0;
    // 2 m/s2: ~23/s; probe orchestration/orb-fluid-20261212/cruise2.js). Cost: a 0.5 g brake (through the real lon
    // path) reaches 90 % in ~0.7 s instead of ~0.2 s, and the overshoot is mostly gone (the build-up reads as flow).
    if (o.lp_s > 0) { s.lp = ease(s.lp, lon, dt, o.lp_s); lon = s.lp; }
    const a = clamp(lon, -1, 1) * sst((Math.abs(lon) - o.dead_lo) / (o.dead_hi - o.dead_lo));
    let moving = false, body = false, bits = 0;
    if (Number.isFinite(rm) && rm > 0 && Math.abs(rm - s.rm) > o.rm_eps) { s.rm = rm; moving = true; }
    s.a = a;
    // exact step of q'' = w^2 (a - q) - 2 damp w q' for a constant a over dt
    const y = s.q - a, v0 = s.v, E = Math.exp(-o.damp * w * dt), c = Math.cos(wd * dt), sn = Math.sin(wd * dt), k = o.damp * w / wd;
    s.q = a + E * (y * (c + k * sn) + v0 / wd * sn);
    s.v = E * (v0 * (c - k * sn) - y * w * w / wd * sn);
    if (Math.abs(a - s.q) > o.eps || Math.abs(s.v) > o.eps * w) body = true; else { s.q = a; s.v = 0; }
    const g = Math.min(1.2, Math.abs(s.q)), dir = s.q < 0 ? -1 : 1;
    const shT = sst((g - 0.05) / 0.2), teT = dir * sst((g - o.tear_lo_g) / (o.tear_hi_g - o.tear_lo_g));
    s.sharp = ease(s.sharp, shT, dt, shT > s.sharp ? o.sharp_up_s : o.sharp_dn_s);
    const fast = teT * s.tear < 0 || Math.abs(teT) > Math.abs(s.tear);
    s.tear = ease(s.tear, teT, dt, fast ? o.tear_s : o.heal_s);
    if (Math.abs(shT - s.sharp) < o.eps) s.sharp = shT; else body = true;
    if (Math.abs(teT - s.tear) < o.eps) s.tear = teT; else moving = true;
    const mx = o.lean_max * Math.tanh(lean / o.lean_deg);
    if (Math.abs(mx - s.mx) > 0.002) { s.mx = mx; bits |= 2; }
    const T = Math.abs(s.tear), md = s.tear < 0 ? -1 : 1;
    if (T > 0.05 && Math.abs(a) > o.spawn_g && dt > 0) {
      s.emit += (o.emit0 + o.emit1 * Math.abs(a)) * T * dt;
      while (s.emit >= 1) { s.emit -= 1; spawn(T, md); }
    } else s.emit = 0;
    let live = 0; const drag = Math.exp(-1.6 * dt);
    for (const p of P) {
      if (!(p.life > 0)) continue;
      p.age += dt; if (p.age >= p.life) { p.life = 0; moving = true; continue; }
      p.vx = (p.vx - 2.5 * p.x * dt) * drag; p.vy = (p.vy + 3.4 * a * dt) * drag;     // ay = 3.4 a R/s2: up when braking
      p.x += p.vx * dt; p.y += p.vy * dt; live++;
    }
    s.live = live;
    if (body) bits |= 4;
    if (body || moving || live > 0) bits |= 1;
    return bits;
  }
  function geom() {
    const g = Math.min(1.2, Math.abs(s.q)), dir = s.q < 0 ? -1 : 1, e = 1 - Math.exp(-g / o.form_g);
    const rb = RB * (1 - o.shrink * Math.min(1, g)), u = clamp((s.a - s.q) / 0.4, -1, 1), f = 1 - 0.1 * Math.abs(u);
    const fn = u * dir > 0 ? f : 1, fp = u * dir > 0 ? 1 : f;       // flatten the bow / the tail side of the bulb
    return {g, dir, e, rb, fn, fp, th0: (90 - 64 * e) * Math.PI / 180, d: RB * (1 + o.tip_k * g) - rb * (1 - fp), sharp: s.sharp};
  }
  // closed outline, 80 points [x0,y0,...] in R, screen frame (y down): left flank to the tip, right flank, bulb via the bow
  function outline(G, out) {
    out = out || [];
    out.length = 0;
    const {rb, th0, d, fn, fp, dir, sharp} = G, ct = Math.cos(th0), st = Math.sin(th0);
    const px = -rb * ct, py = rb * st * fp, span = Math.max(0, d - py);
    const c1 = Math.min(0.42 * span, 0.9 * -px / Math.max(st, 0.01)), c2 = 0.5 * span;
    const x1 = px + st * c1, y1 = py + ct * fp * c1, x2 = px * 0.6 * (1 - sharp), y2 = d - sharp * c2;
    for (let i = 0; i <= 20; i++) {
      const t = i / 20, m = 1 - t, b0 = m * m * m, b1 = 3 * m * m * t, b2 = 3 * m * t * t, b3 = t * t * t;
      out.push(b0 * px + b1 * x1 + b2 * x2, dir * (b0 * py + b1 * y1 + b2 * y2 + b3 * d));
    }
    for (let i = 19; i >= 0; i--) out.push(-out[2 * i], out[2 * i + 1]);
    for (let i = 1; i < 40; i++) {
      const an = th0 - (i / 40) * (Math.PI + 2 * th0), sa = Math.sin(an);
      out.push(rb * Math.cos(an), dir * rb * sa * (sa < 0 ? fn : fp));
    }
    return out;
  }
  return {step, geom, outline, reset, cfg: o, particles: () => P, state: () => s};
}
if (typeof module === 'object' && module.exports) module.exports = {RideOrbFluid, RIDE_ORB_RB, RIDE_ORB_FLUID_DEFAULTS};
