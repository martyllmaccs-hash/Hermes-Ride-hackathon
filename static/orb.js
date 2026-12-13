// WP5 (D1, P5): the orb, phase 1. One element in the middle of the black page shows display() (client_state.js)
// plus the mic level; index.html calls show(display) on every render, level(db, t) on every mic frame and tone() on
// every doo-doo tick. The state classes (s-<state>) drive index.html's CSS (opacity, breathing, swell, beats, halo,
// flow); this file holds the state table, the palette table and the canvas renderer.
//   sleep      pure black, static: no class that animates, no timer, no animation frame, no style write, no draw
//   listening  the cyan drop, a slow "alive" CSS breath, plus the input level as the membrane ring's radius (0.82 to
//              1.0 R) from the frame level the gate already computed (gate.level()); nothing else is analysed
//   thinking   white / blue drop; CSS: swells over about 1 s, then a slow breath; each doo-doo tick (tone()) restarts
//              the breath by flipping beat-a / beat-b (two identical keyframes), so the breath follows the tone
//   speaking   the pink drop with a synthetic CSS envelope (P5: the reply audio is not routed through Web Audio); Fix F:
//              with a WAV reply segment (the hermes TTS engine) the ring follows her voice: rideWavEnvelope() turns the
//              segment's bytes into dBFS per 50 ms once, and the page reads it at audio.currentTime on each mic frame
//              (no new timer, no analyser). MP3 segments (direct engine) have no curve: the CSS pulse only.
//   muted      asleep-dark with a thin grey ring, static (round 3: the MUTE button): painted once, no level, no motion
//   offline, reconnecting, connecting   a dim amber drop, a slow CSS pulse; the body deforms, no membrane
// 12 Dec 2026, the fluid orb (orchestration/orb-fluid-20261212/design.md + the rider's rulings): the body is a viscous
// drop (orb_fluid.js) drawn on a canvas (els.body, #orbb, inside the breathing .core) and the ring is a membrane drawn
// on a canvas behind it (els.level, #orbl), with particles shed where it tears (at 0.4 g and above). setMotion(source)
// hands over orb_motion.js (lean, lon, mount angle); the page calls motion(t) on every DeviceMotion event. On one 16 ms
// grid shared with the mic level the drop is stepped, and only what step() reports is touched: bit 2 one --mx write
// (the lean, compositor-only), bit 4 the body canvas, bit 1 the membrane canvas; --ma (the mount angle) when it turns.
// At cruise and at rest step() returns 0 and nothing is touched. The orb never starts a timer or an animation frame:
// sleep and muted return before any work. Reduced motion: nothing is drawn beyond the one paint per state change.
'use strict';
const RIDE_ORB_DESIGNS = {simple: {cls: 'd-simple'}};   // one fixed design (12 Dec 2026: 'plain' retired)
const RIDE_ORB_STATES = {        // display() -> what the orb does; anim: awake (CSS animations, drop); level: ring follows
  sleep: {anim: 0}, muted: {anim: 0},                    // a level; mem: membrane + particles drawn; pal: palette name
  listening: {anim: 1, level: true, mem: true, pal: 'listening'},
  thinking: {anim: 1, beat: true, mem: true, pal: 'thinking'},
  speaking: {anim: 1, level: true, mem: true, pal: 'speaking'},
  offline: {anim: 1, pal: 'amber'}, reconnecting: {anim: 1, pal: 'amber'}, connecting: {anim: 1, pal: 'amber'},
};
// the colours of today's CSS, per state: hot centre, mid, the body colour c and deep edge d (r,g,b), the rim light, the
// membrane ring; glass scales the highlights (the amber states had the glass at 0.16)
const RIDE_ORB_PALETTES = {
  listening: {hot: '#e8fdff', mid: '#a8f7ff', c: '127,240,255', d: '47,124,140', rim: '232,253,255', ring: '168,247,255', glass: 1},
  speaking: {hot: '#ffe8f7', mid: '#ffa8e2', c: '255,128,212', d: '140,47,101', rim: '255,232,247', ring: '255,168,226', glass: 1},
  thinking: {hot: '#ffffff', mid: '#e8f2ff', c: '127,168,255', d: '50,80,160', rim: '232,242,255', ring: '200,220,255', glass: 1},
  amber: {hot: '#4a2e00', mid: '#241600', c: '36,22,0', d: '36,22,0', rim: '74,46,0', ring: '74,46,0', glass: 0.16},
  muted: {ring: '85,85,85'},     // #555, the thin static ring
};
const RIDE_ORB_LEVEL_MS = 16;    // 1 Dec: 60 fps at most (was 50 ms; mic frames every 20 ms made it ~16 fps)

function rideOrbDesign(cfg) {    // hello.cfg.orb_design -> a known design name, else 'simple' (every name is simple now)
  const n = String((cfg && cfg.orb_design) || '').trim().toLowerCase();
  return Object.prototype.hasOwnProperty.call(RIDE_ORB_DESIGNS, n) ? n : 'simple';
}
function rideOrbRing(db) {       // frame level (dBFS) -> membrane radius in R: -60 dB and below 0.82, -20 dB and above 1.0
  const x = Math.max(0, Math.min(1, ((Number.isFinite(db) ? db : -120) + 60) / 40));
  return 0.82 + 0.18 * x;
}

// Fix F: Uint8Array (a 16-bit PCM RIFF/WAVE file) -> [dBFS of each 50 ms, all channels], else null
const RIDE_ORB_ENV_S = 0.05;
function rideWavEnvelope(bytes) {
  if (!bytes || !(bytes.byteLength >= 12)) return null;
  const v = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const tag = o => String.fromCharCode(v.getUint8(o), v.getUint8(o + 1), v.getUint8(o + 2), v.getUint8(o + 3));
  if (tag(0) !== 'RIFF' || tag(8) !== 'WAVE') return null;
  let fmt = null, off = 12;
  while (off + 8 <= v.byteLength) {
    const id = tag(off), size = v.getUint32(off + 4, true), body = off + 8;
    if (id === 'fmt ' && size >= 16 && body + 16 <= v.byteLength) {
      fmt = {format: v.getUint16(body, true), ch: v.getUint16(body + 2, true), rate: v.getUint32(body + 4, true), bits: v.getUint16(body + 14, true)};
    } else if (id === 'data') {
      if (!fmt || fmt.format !== 1 || fmt.bits !== 16 || !fmt.ch || !fmt.rate) return null;
      const end = Math.min(v.byteLength, body + size), frames = Math.floor((end - body) / (2 * fmt.ch));
      const step = Math.max(1, Math.round(fmt.rate * RIDE_ORB_ENV_S)), out = [];
      for (let f0 = 0; f0 < frames; f0 += step) {
        const f1 = Math.min(frames, f0 + step);
        let sum = 0;
        for (let i = body + f0 * 2 * fmt.ch, e = body + f1 * 2 * fmt.ch; i < e; i += 2) { const x = v.getInt16(i, true) / 32768; sum += x * x; }
        out.push(10 * Math.log10(sum / ((f1 - f0) * fmt.ch) + 1e-12));
      }
      return out;
    }
    off = body + size + (size & 1);
  }
  return null;
}

// ---- the renderer: the drop on one canvas, the membrane and particles on the other (design.md section 2 and 3)
const RIDE_ORB_CANVAS = {w: 2.2, h: 5.8};                // canvas size in R: 110 % x 290 % of the orb box (index.html CSS)
function rideOrbFluidCtor() {    // the page loads orb_fluid.js first; node tests may require orb.js alone
  if (typeof RideOrbFluid === 'function') return RideOrbFluid;
  if (typeof require === 'function') { try { return require('./orb_fluid.js').RideOrbFluid; } catch (e) { return null; } }
  return null;
}
function rideOrbBlob(ctx, x, y, rx, ry, rgb, a) {        // a soft elliptical highlight
  ctx.save(); ctx.translate(x, y); ctx.scale(rx, ry);
  const g = ctx.createRadialGradient(0, 0, 0, 0, 0, 1);
  g.addColorStop(0, 'rgba(' + rgb + ',' + a + ')'); g.addColorStop(1, 'rgba(' + rgb + ',0)');
  ctx.fillStyle = g; ctx.fillRect(-1, -1, 2, 2); ctx.restore();
}
// the body: one filled path (the bulb is the fluid), a glow whose focus stays at the centre while its outer circle
// slides into the tail, glass clipped to the drop, a rim brightening to the tip, a flank streak, two specular dots
function rideOrbDrawBody(ctx, F, pal, pts) {
  const G = F.geom(), p = F.outline(G, pts), rb = G.rb, d = G.d, dir = G.dir, e = G.e, gl = pal.glass;
  ctx.beginPath(); ctx.moveTo(p[0], p[1]);
  for (let i = 2; i < p.length; i += 2) ctx.lineTo(p[i], p[i + 1]);
  ctx.closePath(); ctx.lineJoin = 'round';
  ctx.strokeStyle = 'rgba(' + pal.c + ',.06)'; ctx.lineWidth = 0.56; ctx.stroke();      // aura: two wide soft strokes
  ctx.strokeStyle = 'rgba(' + pal.c + ',.10)'; ctx.lineWidth = 0.28; ctx.stroke();
  const c = 0.375 * (d - rb), gr = ctx.createRadialGradient(0, 0, 0, 0, dir * c, rb + c);  // focus stays at the centre
  gr.addColorStop(0, pal.hot); gr.addColorStop(0.28, pal.mid); gr.addColorStop(0.6, 'rgb(' + pal.c + ')');
  gr.addColorStop(0.97, 'rgba(' + pal.d + ',.62)'); gr.addColorStop(1, 'rgba(' + pal.d + ',.5)');
  ctx.fillStyle = gr; ctx.fill();
  ctx.save(); ctx.clip();
  rideOrbBlob(ctx, 0, -0.64 * rb, 0.5 * rb, 0.26 * rb, '255,255,255', +(0.8 * gl).toFixed(3));   // sky highlight
  rideOrbBlob(ctx, 0, 0.86 * rb, 0.62 * rb, 0.3 * rb, pal.c, +(0.45 * gl).toFixed(3));           // rim light below
  ctx.restore();
  const lg = ctx.createLinearGradient(0, -dir * rb, 0, dir * d);
  lg.addColorStop(0, 'rgba(' + pal.rim + ',' + (0.22 * gl).toFixed(3) + ')'); lg.addColorStop(1, 'rgba(255,255,255,' + ((0.22 + 0.68 * e) * gl).toFixed(3) + ')');
  ctx.strokeStyle = lg; ctx.lineWidth = 0.012; ctx.stroke();
  if (e > 0.05) {                                                                        // glass streak down the left flank
    ctx.beginPath();
    for (let i = 3; i <= 13; i++) { const x = p[2 * i] * 0.74, y = p[2 * i + 1]; if (i === 3) ctx.moveTo(x, y); else ctx.lineTo(x, y); }
    ctx.strokeStyle = 'rgba(255,255,255,' + (0.5 * e * gl).toFixed(3) + ')'; ctx.lineWidth = 0.02; ctx.lineCap = 'round'; ctx.stroke();
  }
  ctx.fillStyle = 'rgba(255,255,255,' + (0.6 * gl).toFixed(3) + ')'; ctx.beginPath();
  ctx.arc(0.3 * rb, 0.22 * rb, 0.022, 0, 6.2832); ctx.moveTo(0.2 * rb, 0.42 * rb); ctx.arc(0.18 * rb, 0.42 * rb, 0.014, 0, 6.2832); ctx.fill();
  let x0 = 0, x1 = 0, y0 = 0, y1 = 0;                    // -> the drawn box in R (the aura reaches 0.28 past the outline)
  for (let i = 0; i < p.length; i += 2) { x0 = Math.min(x0, p[i]); x1 = Math.max(x1, p[i]); y0 = Math.min(y0, p[i + 1]); y1 = Math.max(y1, p[i + 1]); }
  return [x0 - 0.3, y0 - 0.3, x1 + 0.3, y1 + 0.3];
}
// the membrane: a ring pressed onto the body at the bow (thicker there), torn about the wake pole with tapered ends;
// a wide soft glow and the line, then the particles
function rideOrbDrawMem(ctx, F, pal) {
  const G = F.geom(), S = F.state(), T = Math.abs(S.tear), md = S.tear < 0 ? -1 : 1, Rm = S.rm, N = 72;
  const half = Math.PI - T * F.cfg.tear_max + (T < 0.001 ? 0.03 : 0), rin = G.rb * G.fn * 0.95 + 0.035, tp = Math.min(1, 3 * T);
  for (let layer = 0; layer < 2; layer++) {                 // 0: wide soft glow, 1: the membrane line
    ctx.beginPath();
    for (let pass = 0; pass < 2; pass++) for (let i = 0; i <= N; i++) {
      const j = pass ? N - i : i, al = -half + 2 * half * j / N, cb = Math.cos(al) * md * G.dir;   // cb: cos from the body's bow
      const pr = G.e * Math.pow(Math.max(0, cb), 0.7), r = Rm - Math.max(0, Rm - rin) * pr;
      const tf = 1 - tp * (1 - Math.min(1, (half - Math.abs(al)) / 0.5));                        // torn ends taper
      const hw = 0.011 * (layer ? 1 : 5) * (1 + 0.8 * pr) * tf, rr = r + (pass ? -hw : hw);
      const x = rr * Math.sin(al), y = -md * rr * Math.cos(al);
      if (pass === 0 && i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
    }
    ctx.closePath(); ctx.fillStyle = 'rgba(' + pal.ring + ',' + (layer ? 1 : 0.16) + ')'; ctx.fill();
  }
  let ext = Rm + 0.11;
  ctx.fillStyle = 'rgb(' + pal.ring + ')';
  let x0 = -ext, x1 = ext, y0 = -ext, y1 = ext;
  for (const q of F.particles()) {
    if (!(q.life > 0)) continue;
    const k = 1 - q.age / q.life;
    ctx.globalAlpha = k * Math.sqrt(k); ctx.beginPath(); ctx.arc(q.x, q.y, 0.008 + 0.014 * k, 0, 6.2832); ctx.fill();
    x0 = Math.min(x0, q.x - 0.03); x1 = Math.max(x1, q.x + 0.03); y0 = Math.min(y0, q.y - 0.03); y1 = Math.max(y1, q.y + 0.03);
  }
  ctx.globalAlpha = 1;
  return [x0, y0, x1, y1];
}

// 12 Dec 2026 (rider: the setup "Tap" orb did not match the running orb): the setup orbs (#b1, #rvb) are drawn once by
// the same renderer, at rest: the round body with its glass and the membrane ring, listening palette. R is the button's
// half-width (the canvas overhangs it by RIDE_ORB_STILL_PAD each side for the glow). No timer, no animation frame; the
// CSS pulse on .sorb .core scales the canvas. Called at load and when the page comes back (backing stores may be dropped).
const RIDE_ORB_STILL_PAD = 0.12;
function rideOrbStill(canvas, opts) {
  const Ctor = rideOrbFluidCtor(), ctx = canvas && typeof canvas.getContext === 'function' ? canvas.getContext('2d') : null;
  if (!Ctor || !ctx) return false;
  const o = opts || {}, host = canvas.parentElement && canvas.parentElement.parentElement;
  const w = o.size || (host && host.clientWidth) || 240, dpr = Math.min(2, Math.max(1, o.dpr || (typeof window !== 'undefined' && window.devicePixelRatio) || 1));
  const r = w / 2, side = Math.round(2 * r * (1 + RIDE_ORB_STILL_PAD) * dpr), k = r * dpr;
  canvas.width = side; canvas.height = side;
  const F = Ctor({rm0: rideOrbRing(-Infinity), rm_eps: 0}), pal = RIDE_ORB_PALETTES.listening;
  ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, side, side);
  ctx.setTransform(k, 0, 0, k, side / 2, side / 2);
  rideOrbDrawMem(ctx, F, pal);
  rideOrbDrawBody(ctx, F, pal, []);
  return true;
}

function RideOrb(els, opts) {
  const o = Object.assign({now: () => Date.now(), reduced: () => false, dpr: null}, opts || {});
  let design = 'simple', state = 'sleep', beat = '', nextAt = -Infinity, pendingDb = null, msrc = null;
  let ringS = null, ringT = null;   // the smoothed ring radius (review, 12 Dec: raw mic noise repainted the membrane every frame)
  const RING_ATTACK_S = 0.06, RING_RELEASE_S = 0.25, RING_STEP_PX = 2;
  let lastStep = null, lastMa = 0, lastMx = '0.00', Rpx = 0, sc = 1, W = 0, H = 0;
  const stats = {levelWrites: 0, beats: 0, shows: 0, motionWrites: 0, ticks: 0, draws: 0, bodyDraws: 0, memDraws: 0};
  const Ctor = rideOrbFluidCtor();
  const F = Ctor ? Ctor({rm0: rideOrbRing(-Infinity), rm_eps: 0}) : null;   // the ring rests at the quiet radius
  const pts = [], box = {body: null, mem: null};
  const ctxOf = c => (c && typeof c.getContext === 'function' ? c.getContext('2d') : null);
  const cb = ctxOf(els.body), cm = ctxOf(els.level);
  const reduced = () => { try { return !!o.reduced(); } catch (e) { return false; } };
  function paint() {
    els.root.className = ['orb', RIDE_ORB_DESIGNS[design].cls, 's-' + state].concat(beat ? [beat] : []).join(' ');
  }
  function measure() {           // the orb box in CSS px -> the canvas backing stores (setting a size clears them)
    const w = (els.root && els.root.clientWidth) || 300, dpr = o.dpr || (typeof window !== 'undefined' && window.devicePixelRatio) || 1;
    const s = Math.min(2, Math.max(1, dpr)), r = w / 2;
    if (r === Rpx && s === sc && W) return;
    Rpx = r; sc = s; W = Math.round(RIDE_ORB_CANVAS.w * r * s); H = Math.round(RIDE_ORB_CANVAS.h * r * s);
    for (const c of [els.body, els.level]) if (c) { c.width = W; c.height = H; }
    box.body = box.mem = null;
  }
  function begin(ctx, last) {    // clear only the last drawn box, then draw in R units about the canvas centre
    const k = Rpx * sc;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    if (last) {
      const x = Math.max(0, Math.floor(W / 2 + last[0] * k) - 2), y = Math.max(0, Math.floor(H / 2 + last[1] * k) - 2);
      ctx.clearRect(x, y, Math.min(W, Math.ceil(W / 2 + last[2] * k) + 2) - x, Math.min(H, Math.ceil(H / 2 + last[3] * k) + 2) - y);
    }
    ctx.setTransform(k, 0, 0, k, W / 2, H / 2);
  }
  function drawBody() {
    if (!cb || !F) return;
    begin(cb, box.body);
    box.body = rideOrbDrawBody(cb, F, RIDE_ORB_PALETTES[RIDE_ORB_STATES[state].pal], pts);
    stats.bodyDraws++;
  }
  function drawMem() {
    if (!cm || !F) return;
    begin(cm, box.mem);
    box.mem = rideOrbDrawMem(cm, F, RIDE_ORB_PALETTES[RIDE_ORB_STATES[state].pal]);
    stats.memDraws++;
  }
  function drawMuted() {         // the thin static grey ring (0.7 R, 2 px), once
    if (!cm) return;
    measure();
    begin(cm, box.mem);
    cm.beginPath(); cm.arc(0, 0, 0.7, 0, 6.2832);
    cm.strokeStyle = 'rgb(' + RIDE_ORB_PALETTES.muted.ring + ')'; cm.lineWidth = 2 / (Rpx || 150); cm.stroke();
    box.mem = [-0.75, -0.75, 0.75, 0.75];
    stats.memDraws++; stats.draws++;
  }
  function repaint() {           // the whole orb as it is now: one draw (state change, app switch, resize)
    const st = RIDE_ORB_STATES[state];
    if (state === 'muted') { drawMuted(); return; }
    if (!st.anim || !F) return;
    measure();
    drawBody();
    if (st.mem) drawMem();
    stats.draws++;
  }
  function show(display) {
    const s = RIDE_ORB_STATES[display] ? display : 'sleep';
    if (s === state && els.root.className) return;
    const was = RIDE_ORB_STATES[state].anim;
    state = s; beat = ''; nextAt = -Infinity; pendingDb = null; ringS = null; ringT = null; stats.shows++;
    paint();
    if (!RIDE_ORB_STATES[s].anim) { lastStep = null; if (s === 'muted') drawMuted(); return; }   // sleep: nothing drawn
    if (!was && F) {             // waking: the drop forms from round; a shift left from before the sleep goes back to 0
      F.reset(); lastStep = null;
      if (lastMx !== '0.00' && els.motion) { els.motion.style.setProperty('--mx', lastMx = '0.00'); stats.motionWrites++; }
    }
    repaint();
  }
  function flush(now) {          // one 16 ms grid for both inputs: the ring's level and the motion sample
    if (now < nextAt) return;
    const st = RIDE_ORB_STATES[state];
    if (!st.anim || !F) return;
    let rm;
    if (st.level && pendingDb !== null) {        // the smoothed ring moves only when it moves 2 px or more
      pendingDb = null;
      if (ringS !== null && Math.abs(ringS - F.state().rm) * (Rpx || 150) >= RING_STEP_PX) rm = ringS;
    }
    const ms = msrc && msrc.gain() ? msrc.state() : null, on = !!(ms && ms.n);
    const dt = lastStep === null || now - lastStep > 500 ? 0 : (now - lastStep) / 1000;   // a gap: hold
    lastStep = now;
    let bits = F.step(dt, on ? ms.lon : 0, on ? ms.lean : 0, rm);
    if (!st.mem) bits &= ~1;                     // amber: the body only
    const ma = on && Math.abs(ms.ma - lastMa) > 1.5 ? +ms.ma.toFixed(1) : null;
    if (!bits && ma === null) return;            // cruise, rest: nothing touched
    nextAt = nextAt + RIDE_ORB_LEVEL_MS > now ? nextAt + RIDE_ORB_LEVEL_MS : now + RIDE_ORB_LEVEL_MS;
    stats.ticks++;
    if ((bits & 2) || ma !== null) {
      if (bits & 2) els.motion.style.setProperty('--mx', lastMx = (F.state().mx * 50).toFixed(2));   // % of the orb's diameter
      if (ma !== null) { els.motion.style.setProperty('--ma', String(ma)); lastMa = ma; }
      stats.motionWrites++;
    }
    if (rm !== undefined) stats.levelWrites++;
    if (bits & 5) {
      measure();
      if (bits & 4) drawBody();
      if (bits & 1) drawMem();
      stats.draws++;
    }
  }
  function level(db, t) {        // every mic frame; acts only in a level state, at most every RIDE_ORB_LEVEL_MS
    if (!RIDE_ORB_STATES[state].level || !els.level || reduced()) return;
    const now = t === undefined ? o.now() : t, r = rideOrbRing(db);
    if (ringS === null || ringT === null || !(now > ringT) || now - ringT > 500) ringS = ringS === null ? r : ringS;
    else ringS += (r - ringS) * (1 - Math.exp(-(now - ringT) / 1000 / (r > ringS ? RING_ATTACK_S : RING_RELEASE_S)));
    ringT = now;
    pendingDb = db;
    flush(now);
  }
  function motion(t) {           // every DeviceMotion event; asleep and muted nothing is asked and nothing is written
    if (!RIDE_ORB_STATES[state].anim || !msrc || !els.motion || reduced()) return;
    flush(t === undefined ? o.now() : t);
  }
  function tone() {              // a doo-doo tick: restart the thinking breath in step with it
    if (!RIDE_ORB_STATES[state].beat) return;
    beat = beat === 'beat-a' ? 'beat-b' : 'beat-a'; stats.beats++;
    paint();
  }
  function setDesign(name) { design = RIDE_ORB_DESIGNS[name] ? name : 'simple'; paint(); }
  function debug() {             // for tests: the ring radius, the stretch, the tip, the lean shift, the tear, live particles
    if (!F) return {};
    const s = F.state(), G = F.geom(), p = F.outline(G, []);
    return {rm: +s.rm.toFixed(6), q: s.q, tipY: p[41], mx: s.mx, tear: s.tear, live: s.live, R: Rpx, W, H};
  }
  return {show, level, tone, setDesign, motion, repaint, resize() { if (RIDE_ORB_STATES[state].anim || state === 'muted') repaint(); },   // measure() reallocates only on a new size
          setMotion(src) { msrc = src || null; }, state: () => state, design: () => design, debug,
          animations: () => RIDE_ORB_STATES[state].anim, stats: () => Object.assign({}, stats)};
}
if (typeof module === 'object' && module.exports) {
  module.exports = {RideOrb, rideOrbStill, rideOrbDesign, rideOrbRing, rideWavEnvelope, RIDE_ORB_DESIGNS, RIDE_ORB_STATES, RIDE_ORB_PALETTES};
}
