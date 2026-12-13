// WP5 (D1, P5): the orb, phase 1. The real index.html scripts in node (tests/page_rig.js) with counted timers and
// animation frames. Checks: the orb's DOM/classes for every display state, sleep is static (no timer, no animation
// frame, no style write, no canvas draw, no animated CSS), the level ring follows the gate's frame level at most 60 Hz
// (1 Dec; was 20) in listening only, the thinking sequence (swell, then a breath retriggered by each doo-doo tick),
// orb_design fallback, the layout rule (min(75vw, 75vh), centred) at 320 to 430 px and landscape, show_word as a debug
// option, the Media Session title, and nothing of the old #bg colour page left. Battery numbers (timers, frames, style
// writes and canvas draws per second per state) are measured here and printed as `battery`. Prints {checks, failures, battery}.
// 12 Dec 2026, the fluid orb (build-brief + design.md section 6): the body is a viscous drop drawn on a canvas (#orbb)
// and the level ring is a membrane drawn on a canvas (#orbl), both from orb_fluid.js, painted only when the drop moves.
// Checks that pinned the old look were rewritten to that decision (each says so): the CSS ring scale (now the ring
// radius 0.82-1.0 R in orb.debug().rm), the 7 custom properties of the squash/shift/shear frame (now --mx and --ma
// only), the counter-rotating glass (--mr, dropped: ruling 1), d-plain (retired: ruling 5), the CSS colours of core,
// ring and glass (now the JS palette table RIDE_ORB_PALETTES), and "50 ring writes for 50 frames of one level" (the
// ring now redraws only when it moves more than 0.5 px).
'use strict';
const fs = require('fs'), path = require('path');
const {loadPage, tick, checker} = require('./page_rig.js');
const T = checker(), {eq} = T;
const ROOT = path.join(__dirname, '..');
const html = fs.readFileSync(path.join(ROOT, 'static', 'index.html'), 'utf8');
const css = html.match(/<style>([\s\S]*?)<\/style>/)[1];
const orbJs = fs.readFileSync(path.join(ROOT, 'static', 'orb.js'), 'utf8');

function rig(over) {
  const counts = {timeout: 0, interval: 0, raf: 0};
  const gps = {cb: null};                              // P4: the page's GPS callback (speed for the orb's lean)
  const perf = {t: 1000, now() { return this.t; }};   // the page's clock for orb level timestamps (performance.now)
  const P = loadPage(Object.assign({
    performance: perf,
    devicePixelRatio: 3,
    setTimeout: (f, ms, ...a) => { counts.timeout++; return setTimeout(f, ms, ...a); },
    setInterval: (f, ms, ...a) => { counts.interval++; return setInterval(f, ms, ...a); },
    requestAnimationFrame: f => { counts.raf++; return setTimeout(() => f(Date.now()), 16); },
    navigator: {userAgent: 'node-page-test', geolocation: {watchPosition(cb) { gps.cb = cb; }}, mediaSession: {metadata: null, setActionHandler() {}},
                mediaDevices: {getUserMedia: async () => { const t = {label: 'fake mic', readyState: 'live', enabled: true, addEventListener() {}, stop() {}};
                                                           return {getAudioTracks: () => [t], getTracks: () => [t]}; }}},
    MediaMetadata: class { constructor(m) { Object.assign(this, m); } },
    RIDE_SETUP_WAIT: {hello: 300},
  }, over || {}));
  if (P.els.orb) P.els.orb.clientWidth = 292.5;         // a 390 pt phone: the orb box is min(75vw, 75vh) = 292.5 px
  P.counts = counts; P.perf = perf; P.gps = gps;
  P.frames = (db, n) => { for (let i = 0; i < n; i++) { perf.t += 20; P.feed(db, 1); } };   // frames at the real 20 ms cadence
  P.snap = () => Object.assign({}, counts);
  P.orb = () => P.els.orb.className;
  P.has = c => P.els.orb.classList.contains(c);
  P.rm = () => P.run('orb.debug().rm');                 // the membrane ring radius in R (was the CSS ring scale)
  P.draws = () => P.run('orb.stats().draws');
  P.ops = () => ['orbb', 'orbl'].reduce((n, id) => n + (P.els[id] && P.els[id].ctx2d ? P.els[id].ctx2d.ops : 0), 0);   // canvas fills/strokes/clears
  P.disp = () => P.run('C.display()');
  return P;
}
// Fix F: a 16-bit PCM WAV like the server's hermes-engine segments: 1 s of a sine at -6 dBFS peak, then 1 s of silence
function wav(rate, ch) {
  rate = rate || 16000; ch = ch || 1;
  const n = rate * 2, b = new ArrayBuffer(44 + n * 2 * ch), v = new DataView(b);
  const str = (o, x) => { for (let i = 0; i < x.length; i++) v.setUint8(o + i, x.charCodeAt(i)); };
  str(0, 'RIFF'); v.setUint32(4, 36 + n * 2 * ch, true); str(8, 'WAVE'); str(12, 'fmt '); v.setUint32(16, 16, true);
  v.setUint16(20, 1, true); v.setUint16(22, ch, true); v.setUint32(24, rate, true); v.setUint32(28, rate * 2 * ch, true);
  v.setUint16(32, 2 * ch, true); v.setUint16(34, 16, true); str(36, 'data'); v.setUint32(40, n * 2 * ch, true);
  for (let i = 0; i < n; i++) for (let c = 0; c < ch; c++)
    v.setInt16(44 + (i * ch + c) * 2, i < rate ? Math.round(16384 * Math.sin(2 * Math.PI * 220 * i / rate)) : 0, true);
  return new Uint8Array(b);
}
const wavFrame = (turn, seq) => { const w = wav(), b = new ArrayBuffer(7 + w.length), v = new DataView(b);
  v.setUint8(0, 2); v.setUint32(1, turn); v.setUint16(5, seq); new Uint8Array(b, 7).set(w); return b; };
async function start(P, cfg) {
  await P.els.b1.onclick();
  const page = P.pages()[0];
  page.readyState = 1; page.onopen();
  P.msg(page, {t: 'hello', epoch: 'o1', cfg: Object.assign({stt_route: 'phone', play_buffer_ms: 0, wake: {engine: 'transcript'}}, cfg || {})});
  await tick(40);
  return page;
}
const awake = (P, page) => {                       // transcript probe -> token -> Scribe ready -> wake: listening
  P.feed(-20, 16);
  P.msg(page, {t: 'token', epoch: 'o1', kind: 'realtime_scribe', token: 'sutkn_x', url: 'wss://scribe.test/rt', params: {}});
  const scribe = P.sockets[P.sockets.length - 1];
  scribe.onmessage({data: JSON.stringify({message_type: 'session_started'})});
  scribe.onmessage({data: JSON.stringify({message_type: 'committed_transcript', text: 'Hey Hermes, how far to Bright?'})});
  P.audio.fire('playing'); P.audio.fire('ended');   // Fix A: the wake cue holds the mic until it ends, plus a 300 ms tail
  P.feed(-70, 15);
  return scribe;
};
const bin = (turn, seq) => { const b = new ArrayBuffer(10), v = new DataView(b); v.setUint8(0, 1); v.setUint32(1, turn); v.setUint16(5, seq); return b; };

// the CSS rules, flattened: [{sel, body}] (keyframes bodies skipped)
function rules(text) {
  const out = [];
  const flat = text.replace(/\/\*[\s\S]*?\*\//g, '').replace(/@keyframes[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}/g, '');
  for (const m of flat.matchAll(/([^{}]+)\{([^{}]*)\}/g)) out.push({sel: m[1].trim(), body: m[2]});
  return out;
}
const R = rules(css);
const decl = (sel, prop) => { const r = R.find(x => x.sel.split(',').map(s => s.trim()).includes(sel)); const m = r && r.body.match(new RegExp('(?:^|;)\\s*' + prop + ':([^;]+)')); return m ? m[1].trim() : null; };
const one = (sel, prop) => { const r = R.find(x => x.sel === sel); const m = r && r.body.match(new RegExp('(?:^|;)\\s*' + prop + ':([^;]+)')); return m ? m[1].trim() : null; };   // the rule with exactly this selector
(async () => {
  // ---- markup and CSS
  eq('orb element (fluid orb): the motion wrapper around halo, the membrane canvas and the breathing core (body canvas + flow)',
     /<div id="orb"[^>]*>\s*<div id="orbm">\s*<div class="halo"><\/div>\s*<canvas id="orbl" class="lvl"><\/canvas>\s*<div id="orbc" class="core"><canvas id="orbb"><\/canvas><div class="flow"><\/div><\/div>\s*<\/div>\s*<\/div>/.test(html), true);
  eq('fluid orb: orb_motion.js, orb_fluid.js, orb.js loaded in that order before the page script',
     /<script src="orb_motion.js"><\/script>\s*<script src="orb_fluid.js"><\/script>\s*<script src="orb.js"><\/script>/.test(html), true);
  {   // css: #orbm turns by the mount angle and slides by the lean only (ruling 7); smoothed by a transition
    const tr = decl('#orbm', 'transform') || '';
    eq('fluid orb css: #orbm transform = the mount angle, then the lean shift (rewritten: no --my, --sx, --sy, --mk any more)',
       tr, 'rotate(calc(var(--ma,0)*1deg)) translateX(calc(var(--mx,0)*1%))');
    eq('P4 css: a CSS transition smooths the shift writes', decl('#orbm', 'transition'), 'transform 100ms linear');
    eq('fluid orb: the counter-rotating glass is gone (ruling 1: --mr dropped, highlights fixed to the screen)',
       [/--mr\b/.test(css + orbJs), /class="gyro"|\.gyro\b/.test(html)], [false, false]);
    eq('P4 css: the halo and flow are invisible unless a state shows them (sleep: black)', one('.orb .halo,.orb .flow', 'opacity'), '0');
    eq('P4 css: no rule shows or animates anything in sleep', R.filter(r => /\.s-sleep\b/.test(r.sel)).length, 0);
    eq('fluid orb: d-plain retired (ruling 5): no CSS for it, one design in the table',
       [/d-plain/.test(css + orbJs), Object.keys(require(path.join(ROOT, 'static', 'orb.js')).RIDE_ORB_DESIGNS)], [false, ['simple']]);
    eq('P4 css: reduced motion switches the transforms off', /@media \(prefers-reduced-motion:reduce\)\{#orbm,[^}]*\{transform:none\}\}/.test(css), true);
    eq('P4 css: nothing but transform and opacity is animated or transitioned', [
      (css.match(/@keyframes[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}/g) || []).filter(k => /orb-/.test(k)).every(k => [...k.matchAll(/\{([^{}]*)\}/g)].every(m => m[1].split(';').filter(Boolean).every(d => /^\s*(opacity|transform):/.test(d)))),
      R.filter(r => /orb|\.core|\.lvl|\.halo|\.flow|canvas/.test(r.sel) && !/sorb|resetbar/.test(r.sel)).map(r => (r.body.match(/(?:^|;)\s*transition:([^;]+)/) || [])[1]).filter(Boolean)
        .every(t => t.split(',').every(x => /^\s*(opacity|transform)\s/.test(x)))], [true, true]);
    eq('fluid orb css: both canvases are 110 % x 290 % of the orb box, centred on it (the 1 g tail fits: 2.38 R of 2.9)',
       ['position', 'left', 'top', 'width', 'height'].map(p => decl('.orb canvas', p)), ['absolute', '-5%', '-95%', '110%', '290%']);
    eq('fluid orb css: the flow shrinks to stay inside the 1 g bulb (0.63 R): inset 21 % = 0.58 R', one('.orb .flow', 'inset'), '21%');
    const KEYFRAMES = ['@keyframes orb-alive{0%,100%{transform:scale(.9)}50%{transform:scale(.96)}}',
      '@keyframes orb-swell{0%{opacity:.2;transform:scale(.7)}55%{opacity:1;transform:scale(1)}100%{opacity:.55;transform:scale(.86)}}',
      '@keyframes orb-breath{0%,100%{opacity:.55;transform:scale(.86)}50%{opacity:.35;transform:scale(.8)}}',
      '@keyframes orb-beat-a{0%{opacity:.4;transform:scale(.8)}20%{opacity:.85;transform:scale(.92)}100%{opacity:.4;transform:scale(.8)}}',
      '@keyframes orb-beat-b{0%{opacity:.4;transform:scale(.8)}20%{opacity:.85;transform:scale(.92)}100%{opacity:.4;transform:scale(.8)}}',
      '@keyframes orb-env{0%,100%{transform:scale(.84)}13%{transform:scale(.92)}27%{transform:scale(.87)}41%{transform:scale(.97)}58%{transform:scale(.89)}72%{transform:scale(.95)}86%{transform:scale(.86)}}',
      '@keyframes orb-pulse{0%,100%{opacity:1}50%{opacity:.25}}', '@keyframes orb-halo{0%,100%{opacity:.55}50%{opacity:1}}',
      '@keyframes orb-flow{0%{transform:rotate(0deg)}100%{transform:rotate(360deg)}}'];
    eq('fluid orb css: the breathing, swell, beat, envelope, pulse, halo and flow keyframes are unchanged', KEYFRAMES.filter(k => !css.includes(k)), []);
    eq('fluid orb css: no on-screen text in the orb (no ::before/::after content on the orb but the flow cloud)',
       R.filter(r => /orb|\.core|\.lvl/.test(r.sel) && /content:/.test(r.body) && !/\.flow::before/.test(r.sel)).length, 0);
  }
  eq('old #bg colour page gone', [/id="bg"/.test(html), /#bg\b/.test(css)], [false, false]);
  eq('orb.js loaded before the page script', /<script src="orb.js"><\/script>/.test(html), true);
  eq('layout: diameter min(75vw,75vh)', [decl('#orb', 'width'), decl('#orb', 'height')], ['min(75vw,75vh)', 'min(75vw,75vh)']);
  eq('layout: centred', [decl('#orb', 'position'), decl('#orb', 'left'), decl('#orb', 'top'), decl('#orb', 'transform')],
     ['fixed', '50%', '50%', 'translate(-50%,-50%)']);
  eq('layout: the orb never takes taps (WP4 double tap reaches the page)', decl('#orb', 'pointer-events'), 'none');
  {   // the rule at phone sizes, portrait and landscape: d = min(.75w, .75h), centred, inside the screen, <= 3/4 width
    const sizes = [[320, 568], [360, 740], [375, 667], [390, 844], [414, 896], [430, 932], [568, 320], [844, 390], [932, 430]];
    const bad = sizes.filter(([w, h]) => {
      const d = Math.min(0.75 * w, 0.75 * h), left = w / 2 - d / 2, top = h / 2 - d / 2;
      return !(d <= 0.75 * w + 1e-9 && d <= h && left >= 0 && top >= 0 && Math.abs(left * 2 + d - w) < 1e-9 && Math.abs(top * 2 + d - h) < 1e-9);
    });
    eq('layout: 320-430 px portrait and landscape fit, centred, <= 3/4 width', bad, []);
    eq('layout: 390x844 portrait = 292.5 px, landscape 844x390 = 292.5 px', [Math.min(0.75 * 390, 0.75 * 844), Math.min(0.75 * 844, 0.75 * 390)], [292.5, 292.5]);
  }
  {   // sleep is static by construction: every animation in the stylesheet belongs to a non-sleep state class
    const animated = R.filter(r => /(^|;)\s*animation(-name)?:\s*(?!none)/.test(r.body));
    // the setup orb (.sorb, inside #setup, removed by tap 2) pulses while it waits for a tap; it never runs while riding
    const ok = animated.filter(r => r.sel.split(',').every(s => /\.s-(listening|thinking|speaking|offline|reconnecting|connecting)\b|^\s*\.sorb\b/.test(s)));
    eq('css: every animation is scoped to an animated state or the setup orb (none for sleep or muted)', animated.length > 0 && ok.length === animated.length, true);
    eq('css: no sleep or muted rule animates', R.filter(r => /\.s-(sleep|muted)\b/.test(r.sel) && /animation:\s*(?!none)/.test(r.body)).length, 0);
    eq('css: an infinite animation for listening, thinking, speaking and the amber states',
       ['listening', 'thinking', 'speaking', 'offline', 'reconnecting', 'connecting'].map(s => animated.some(r => r.sel.includes('.s-' + s) && /infinite/.test(r.body))),
       [true, true, true, true, true, true]);
    eq('css: thinking swells about 1 s first, then breathes', /orb-swell\s+1s[^,;]*,\s*orb-breath[^;]*\s1s\s+infinite/.test(decl('.d-simple.s-thinking .core', 'animation') || ''), true);
    eq('css: the tone retriggers the breath (two identical keyframes)', [/@keyframes orb-beat-a\{/.test(css), /@keyframes orb-beat-b\{/.test(css),
       /orb-beat-a/.test(decl('.d-simple.s-thinking.beat-a .core', 'animation') || ''), /orb-beat-b/.test(decl('.d-simple.s-thinking.beat-b .core', 'animation') || '')],
       [true, true, true, true]);
    const {RIDE_ORB_PALETTES: PAL} = require(path.join(ROOT, 'static', 'orb.js'));
    eq('fluid orb (rewritten: the core colours moved from CSS to the JS palette): thinking peaks at white', /^#fff(fff)?$/i.test((PAL.thinking || {}).hot || ''), true);
    {   // hackathon: speaking = the listening look with the cyan turned to pink at the same HSL lightness (hue 186 -> 325)
      const CYAN = /#e8fdff|#a8f7ff|#7ff0ff|rgba\((127,240,255|168,247,255|232,253,255|120,255,230|47,124,140),/i;
      const PINK = /#ffe8f7|#ffa8e2|#ff80d4|rgba\((255,128,212|255,168,226|255,232,247|255,120,199|140,47,101),/i;
      const layers = ['.halo', '.flow::before'];
      const rulesFor = sel => R.filter(r => r.sel.split(',').map(s => s.trim()).includes(sel));
      eq('css: speaking has a pink rule for each CSS layer left (halo, cloud; core, ring and glass are canvas now)',
         layers.map(l => rulesFor('.d-simple.s-speaking ' + l).some(r => PINK.test(r.body))), [true, true]);
      eq('css: no rule that names speaking carries a cyan colour', R.filter(r => /s-speaking/.test(r.sel) && CYAN.test(r.body)).map(r => r.sel), []);
      eq('fluid orb palette: speaking is today\'s pink (#ffe8f7 hot, #ffa8e2 mid and ring, #ff80d4, 140,47,101 deep), listening today\'s cyan',
         [PAL.speaking && [PAL.speaking.hot, PAL.speaking.mid, PAL.speaking.c, PAL.speaking.d, PAL.speaking.ring],
          PAL.listening && [PAL.listening.hot, PAL.listening.mid, PAL.listening.c, PAL.listening.d, PAL.listening.ring]],
         [['#ffe8f7', '#ffa8e2', '255,128,212', '140,47,101', '255,168,226'], ['#e8fdff', '#a8f7ff', '127,240,255', '47,124,140', '168,247,255']]);
      eq('fluid orb palette: thinking white to #e8f2ff to #7fa8ff (today\'s thinking core), amber #4a2e00 / #241600 with dim glass, muted ring #555',
         [PAL.thinking && [PAL.thinking.mid, PAL.thinking.c], PAL.amber && [PAL.amber.hot, PAL.amber.mid, PAL.amber.glass < 0.3], PAL.muted && PAL.muted.ring],
         [['#e8f2ff', '127,168,255'], ['#4a2e00', '#241600', true], '85,85,85']);
      eq('fluid orb palette: no pink in listening or thinking, no cyan in speaking', [CYAN.test(JSON.stringify(PAL.speaking).replace(/"/g, ',')), PINK.test(JSON.stringify([PAL.listening, PAL.thinking]).replace(/"/g, ','))], [false, false]);
    }
    eq('css: muted shows the membrane canvas (its static grey ring); no core rule', [decl('.d-simple.s-muted .lvl', 'opacity'), R.some(r => /\.s-muted\b[^,]*\.core/.test(r.sel))], ['1', false]);
    eq('fluid orb css: the membrane shows in listening, thinking and speaking (ruling 3), not in the amber states',
       [decl('.d-simple.s-listening .lvl', 'opacity'), decl('.d-simple.s-thinking .lvl', 'opacity'), decl('.d-simple.s-speaking .lvl', 'opacity'), R.some(r => /s-(offline|reconnecting|connecting)[^,]*\.lvl/.test(r.sel))],
       ['1', '1', '1', false]);
  }
  {   // Fix F: rideWavEnvelope = dBFS per 50 ms from the WAV bytes the page already holds
    const {rideWavEnvelope} = require(path.join(ROOT, 'static', 'orb.js'));
    const e = rideWavEnvelope(wav());
    eq('F envelope: 2 s -> 40 values of 50 ms', e && e.length, 40);
    eq('F envelope: the sine at about -9 dBFS RMS, then silence', e && [Math.round(e[5]), e[30] < -100], [-9, true]);
    const st = rideWavEnvelope(wav(24000, 2));
    eq('F stereo 24 kHz too', st && [st.length, Math.round(st[0])], [40, -9]);
    const off = new Uint8Array(7 + wav().length); off.set(wav(), 7);
    eq('F a view into a larger buffer (the frame header before it)', (rideWavEnvelope(off.subarray(7)) || []).length, 40);
    const mp3 = new Uint8Array([0x49, 0x44, 0x33, 4, 0, 0, 0, 0, 0, 0]);
    const f32 = wav(); new DataView(f32.buffer).setUint16(20, 3, true);
    eq('F not a 16-bit PCM WAV: null', [rideWavEnvelope(mp3), rideWavEnvelope(f32), rideWavEnvelope(new Uint8Array(0)), rideWavEnvelope(null)], [null, null, null, null]);
  }
  {   // module: design table, fallback, state mapping in one place
    const P = rig();
    eq('orb_design fallback (plain retired: every name is simple)', [P.run("rideOrbDesign({})"), P.run("rideOrbDesign({orb_design: 'simple'})"), P.run("rideOrbDesign({orb_design: 'Plasma'})"),
       P.run("rideOrbDesign({orb_design: ' SIMPLE '})"), P.run("rideOrbDesign(null)"), P.run("rideOrbDesign({orb_design: 'plain'})")], ['simple', 'simple', 'simple', 'simple', 'simple', 'simple']);
    eq('every display() state has an orb mapping', P.run("['offline','reconnecting','connecting','speaking','thinking','muted','sleep','listening'].every(s => !!RIDE_ORB_STATES[s])"), true);
    eq('the input level shows in listening, the reply level in speaking (Fix F)', P.run("Object.keys(RIDE_ORB_STATES).filter(s => RIDE_ORB_STATES[s].level)"), ['listening', 'speaking']);
    eq('fluid orb: the membrane and particles in listening, thinking, speaking (ruling 3)', P.run("Object.keys(RIDE_ORB_STATES).filter(s => RIDE_ORB_STATES[s].mem)").sort(), ['listening', 'speaking', 'thinking']);
    eq('fluid orb: the ring radius from the frame level: -60 dB and below 0.82 R, -20 dB and above 1.0 R (ruling 2), junk 0.82',
       P.run('[rideOrbRing(-80), rideOrbRing(-60), rideOrbRing(-40), rideOrbRing(-20), rideOrbRing(0), rideOrbRing(NaN)]').map(x => +x.toFixed(3)), [0.82, 0.82, 0.91, 1, 1, 0.82]);
  }
  // ---- states on the real page
  const P = rig();
  eq('before setup: the markup orb is static sleep (nothing animates behind the setup panel)', P.orb(), 'orb d-simple s-sleep');
  const page = await start(P);
  eq('after setup, connected: sleep', [P.disp(), P.orb()], ['sleep', 'orb d-simple s-sleep']);
  eq('show_word off by default: no word', P.els.w.textContent, '');
  eq('Media Session title mirrors the state', P.ctx.navigator.mediaSession.metadata && P.ctx.navigator.mediaSession.metadata.title, 'Hermes-Ride · sleep');
  {   // sleep: no timers, no animation frames, no orb style writes or draws while frames (quiet and loud taps) arrive
    const before = P.snap(), d0 = P.draws(), o0 = P.ops();
    P.feed(-70, 250);                               // 5 s of quiet
    P.feed(-20, 8); P.feed(-70, 20);                // a short loud burst (a tap): stays asleep
    await tick(30);
    const after = P.snap();
    eq('sleep: no timer, interval or animation frame started', [after.timeout - before.timeout, after.interval - before.interval, after.raf - before.raf], [0, 0, 0]);
    eq('sleep: the ring is not touched, no canvas draw', [P.run('orb.stats().levelWrites'), P.draws() - d0, P.ops() - o0], [0, 0, 0]);
    eq('sleep: still the static class', P.orb(), 'orb d-simple s-sleep');
  }
  const d0 = P.draws();
  const scribe = awake(P, page);
  eq('listening: blue alive orb', [P.disp(), P.orb()], ['listening', 'orb d-simple s-listening']);
  {
    eq('wake: the drop is painted (body and membrane canvases drawn)', [P.draws() > d0, P.els.orbb.ctx2d.ops > 0, P.els.orbl.ctx2d.ops > 0], [true, true, true]);
    eq('canvas backing store: the orb box (292.5 px) x 2.2 by 5.8 R at min(dpr, 2) = 2 (dpr 3 here)', [P.els.orbb.width, P.els.orbb.height, P.els.orbl.width, P.els.orbl.height], [644, 1697, 644, 1697]);
    const fx = ['orbb', 'orbl'].map(id => P.els[id].ctx2d.calls);
    eq('no on-screen text: never fillText or strokeText on either canvas', fx.map(c => (c.fillText || 0) + (c.strokeText || 0)), [0, 0]);
    const cl = P.els.orbb.ctx2d.clears.slice(-1)[0] || [0, 0, 9999, 9999];
    eq('clearing: only the last drawn box, not the whole 644 x 1697 canvas (round body at rest)', [cl[2] < 644 * 0.95 || cl[3] < 1697 * 0.6, cl[3] < 1697 * 0.6], [true, true]);
  }
  {   // level: from the gate's frame level, 60 Hz at most (1 Dec: every 20 ms mic frame, 50 a second)
    const w0 = P.run('orb.stats().levelWrites');
    // review, 12 Dec: the level is smoothed (60 ms up, 250 ms down) and the ring redraws only on a 2 px move, so mic
    // noise no longer repaints the membrane every frame (it was a canvas repaint at up to 50 a second)
    P.frames(-20, 15);
    eq('listening: loud frames grow the ring (radius about 1.0 R at -20 dB within 0.3 s; the attack is 60 ms)', [P.run('orb.stats().levelWrites') - w0 >= 1, P.rm() >= 0.98], [true, true]);
    const loud = P.rm();
    P.frames(-70, 75);
    const quiet = P.rm();
    eq('listening: louder = bigger ring; quiet = 0.82 R within 2 px after 1.5 s (ruling 2: the ring stays outside the 0.70 R body)', [loud > quiet, Math.abs(quiet - 0.82) < 0.015], [true, true]);
    const b0 = P.run('orb.stats().bodyDraws');
    P.frames(-30, 25);                                                                   // the ring grows to a new level
    const n0 = P.run('orb.stats().levelWrites');
    P.frames(-30, 50);                                                                   // then 1 s of that steady level
    eq('listening: a steady level settles and then never redraws the ring', P.run('orb.stats().levelWrites') - n0, 0);
    const n1 = P.run('orb.stats().levelWrites');
    for (let i = 0; i < 50; i++) P.frames(i % 2 ? -30 : -40, 1);                        // 1 s of a level flickering 10 dB
    const flick = P.run('orb.stats().levelWrites') - n1;
    eq(`listening: a level flickering 10 dB every 20 ms -> at most 15 ring redraws a second (was 50; got ${flick})`, flick <= 15, true);
    eq('listening: the level alone never repaints the body canvas', P.run('orb.stats().bodyDraws') - b0, 0);
    const n2 = P.run('orb.stats().levelWrites'), t1 = P.perf.t;
    P.run(`for (let i = 0; i < 500; i++) orb.level(i % 2 ? -30 : -40, ${t1} + 1 + i * 2)`);            // 1 s of 500 Hz calls
    eq('listening: even 500 calls/s -> at most 60 updates', P.run('orb.stats().levelWrites') - n2 <= 63, true);
    P.perf.t = t1 + 1000;
    eq('listening: the level reads the gate (no second analysis)', /gate\.level\(\)/.test(html) && !/rideFrameDb\(/.test(html.match(/<script>([\s\S]*?)<\/script>/)[1]), true);
  }
  // thinking: swell first, then each doo-doo tick retriggers the breath (beat-a / beat-b alternate)
  {
    const dr = P.draws();
    P.msg(page, {t: 'state', s: 'thinking', turn: 1, epoch: 'o1'});
    eq('thinking: swell class', [P.disp(), P.orb()], ['thinking', 'orb d-simple s-thinking']);
    eq('state change: exactly one repaint (the thinking palette)', P.draws() - dr, 1);
  }
  {
    // the real path: client_state's toneTick calls io.tone -> the page's tone hook -> orb.tone()
    const toneHook = P.run("typeof onTone === 'function'");
    eq('the page routes io.tone through onTone (orb + sound)', toneHook, true);
    const dr = P.draws();
    P.run('onTone(0.5)');
    eq('first doo-doo: breath retriggered (beat-a)', P.orb(), 'orb d-simple s-thinking beat-a');
    P.run('onTone(0.5)');
    eq('next doo-doo: beat-b (animation restarts in step with the tone)', P.orb(), 'orb d-simple s-thinking beat-b');
    P.run('onTone(0.5)');
    eq('and again: beat-a', P.orb(), 'orb d-simple s-thinking beat-a');
    eq('beats are CSS only: no canvas draw', P.draws() - dr, 0);
  }
  {   // the cadence comes from client_state's tone timers: first after tone_first_s, so the swell runs alone first
    const Q = rig();
    const qp = await start(Q, {tone_first_s: 1.2});
    awake(Q, qp);
    Q.run('var _tt = []; var _t0 = onTone; onTone = g => { _tt.push(Date.now()); _t0(g); };');
    Q.msg(qp, {t: 'state', s: 'thinking', turn: 1, epoch: 'o1'});
    for (let i = 0; i < 5; i++) { Q.audio.fire('playing'); Q.audio.fire('ended'); }   // the thinking cue ends
    eq('thinking (tone not yet): swell only', Q.orb(), 'orb d-simple s-thinking');
    await tick(1300);
    eq('after tone_first_s the doo-doo retriggers the breath', [Q.run('_tt.length'), Q.orb()], [1, 'orb d-simple s-thinking beat-a']);
  }
  P.msg(page, {t: 'state', s: 'ready', turn: 1, epoch: 'o1'});
  page.onmessage({data: bin(1, 0)});
  eq('speaking: the pink drop with the synthetic envelope, beat classes gone', [P.disp(), P.orb()], ['speaking', 'orb d-simple s-speaking']);
  {
    const w = P.run('orb.stats().levelWrites');
    P.feed(-20, 30);
    eq('speaking an MP3 segment: no level writes (the CSS pulse stays; no curve for MP3)', P.run('orb.stats().levelWrites') - w, 0);
    eq('speaking: no createMediaElementSource anywhere', /createMediaElementSource/.test(html + orbJs), false);
  }
  {   // Fix F: speaking a WAV segment: the ring follows her voice (the envelope at audio.currentTime), at most 60/s
    const Q = rig();
    const qp = await start(Q);
    awake(Q, qp);
    Q.msg(qp, {t: 'state', s: 'ready', turn: 7, epoch: 'o1'});
    qp.onmessage({data: wavFrame(7, 0)});
    Q.audio.fire('playing'); Q.audio.fire('ended');              // the done cue first, then the segment plays
    eq('F WAV segment playing: speaking, its envelope known', [Q.disp(), Q.run('C.nowPlaying() && C.nowPlaying().kind'),
       Q.run('C.nowPlaying() && C.nowPlaying().env.length')], ['speaking', 'seg', 40]);
    const w0 = Q.run('orb.stats().levelWrites');
    Q.audio.currentTime = 0.5; Q.frames(-70, 15);               // the mic is quiet, the voice is loud
    const loud = Q.rm();
    Q.audio.currentTime = 1.5; Q.frames(-20, 75);               // the mic is loud, the voice pauses
    const quiet = Q.rm();
    eq('F loud part -> ring near 1.0 R, quiet part -> 0.82 R within 2 px (her voice, not the mic; smoothed since 12 Dec)', [loud >= 0.97, Math.abs(quiet - 0.82) < 0.015], [true, true]);
    const w1 = Q.run('orb.stats().levelWrites');
    for (let i = 0; i < 100; i++) { Q.audio.currentTime = (i % 20) * 0.05; Q.frames(-70, 1); }   // 2 s of mic frames over the changing curve
    const per_s = (Q.run('orb.stats().levelWrites') - w1) / 2;
    eq('F level writes while speaking: at most 60/s', [w1 - w0 > 0, per_s > 0 && per_s <= 63], [true, true]);
    eq('F the ring is visible while speaking, in pink (palette ring 255,168,226)', [decl('.d-simple.s-speaking .lvl', 'opacity'),
       Q.els.orbl.ctx2d.painted.some(p => /255,168,226/.test(p.style))], ['1', true]);
    eq('F the core keeps orb-env', /orb-env/.test(decl('.d-simple.s-speaking .core', 'animation') || ''), true);
  }
  for (let i = 0; i < 6; i++) { P.audio.fire('playing'); P.audio.fire('ended'); }
  P.msg(page, {t: 'end', turn: 1, segs: 1, epoch: 'o1'});
  for (let i = 0; i < 6; i++) { P.audio.fire('playing'); P.audio.fire('ended'); }
  P.msg(page, {t: 'state', s: 'listening', epoch: 'o1'});
  eq('after the reply: listening (window)', P.orb(), 'orb d-simple s-listening');
  {
    const dr = P.draws();
    P.run('setMuted(true)');
    eq('muted (round 3): the static grey ring state', [P.disp(), P.orb(), P.run('orb.animations()')], ['muted', 'orb d-simple s-muted', 0]);
    const last = P.els.orbl.ctx2d.painted.slice(-1)[0] || {};
    eq('muted: one paint, the thin grey ring (#555) on the membrane canvas', [P.draws() - dr, last.op, /85,85,85/.test(last.style)], [1, 'stroke', true]);
  }
  {
    const before = P.snap(), w = P.run('orb.stats().levelWrites'), m = P.run('orb.stats().motionWrites'), dr = P.draws(), o0 = P.ops();
    P.frames(-20, 50);
    P.run('orb.motion(' + (P.perf.t + 500) + ')');
    await tick(30);
    const after = P.snap();
    eq('muted: static (no timers, animation frames, level writes, motion writes or canvas draws while voices are loud)', [after.timeout - before.timeout, after.interval - before.interval, after.raf - before.raf,
       P.run('orb.stats().levelWrites') - w, P.run('orb.stats().motionWrites') - m, P.draws() - dr, P.ops() - o0], [0, 0, 0, 0, 0, 0, 0]);
  }
  {
    const dr = P.draws(), o0 = P.ops();
    P.run('setMuted(false)');
    eq('unmuted: sleep, nothing drawn (the canvases fade out with the CSS opacity)', [P.orb(), P.draws() - dr, P.ops() - o0], ['orb d-simple s-sleep', 0, 0]);
  }
  {
    const b0 = P.run('orb.stats().bodyDraws'), m0 = P.run('orb.stats().memDraws');
    page.onclose({code: 1006});
    eq('link lost: amber pulse (reconnecting)', [P.disp(), P.orb()], ['reconnecting', 'orb d-simple s-reconnecting']);
    eq('amber: the body is painted, the membrane is not (ruling 3)', [P.run('orb.stats().bodyDraws') - b0, P.run('orb.stats().memDraws') - m0], [1, 0]);
  }
  eq('Media Session title follows', P.ctx.navigator.mediaSession.metadata.title, 'Hermes-Ride · reconnecting');
  void scribe;
  {   // connecting (awake, recognition not up yet) is amber too
    const Q = rig();
    const qp = await start(Q);
    Q.feed(-20, 16);
    Q.run('gate.wake()');
    eq('connecting: amber pulse', [Q.disp(), Q.orb()], ['connecting', 'orb d-simple s-connecting']);
    void qp;
  }
  {   // orb_design from hello: unknown names fall back; show_word as a debug option
    const Q = rig();
    await start(Q, {orb_design: 'plasma', word: true});
    eq('orb_design plasma (unknown): simple design', Q.orb(), 'orb d-simple s-sleep');
    const F = rig();
    await start(F, {orb_design: 'Plain'});
    eq('orb_design plain (retired, ruling 5; rewritten from "the flat orb"): the fluid orb, no d-plain class', F.orb(), 'orb d-simple s-sleep');
    eq('show_word on: the state word is shown', Q.els.w.textContent, 'sleep');
  }
  // ---- P4 + fluid orb: DeviceMotion events (60 Hz) -> orb_motion.js (lean, lon) -> orb_fluid.js -> canvases and --mx
  {
    const G = 9.81, c30 = Math.cos(Math.PI / 6), s30 = Math.sin(Math.PI / 6);
    // the phone on its mount, tilted back 30 deg, iOS signs: up = (0, cos, sin), forward = (0, sin, -cos) in the phone frame
    const ev = (lon, o) => { o = o || {}; const k = o.load || 1, f = [0, c30 * k + s30 * lon, s30 * k - c30 * lon];
      return {acceleration: {x: 0, y: -G * s30 * lon, z: G * c30 * lon}, accelerationIncludingGravity: {x: -G * f[0], y: -G * f[1], z: -G * f[2]},
              rotationRate: {beta: 0, gamma: (o.roll || 0) * s30 - (o.yaw || 0) * c30, alpha: -(o.roll || 0) * c30 - (o.yaw || 0) * s30}}; };
    const mot = (Q, secs, lon, o) => { for (let i = 0; i < secs * 60; i++) { Q.perf.t += 1000 / 60; Q.ctx.__ev = ev(lon, o); Q.run('onMotion(__ev)'); } };
    const mw = Q => Q.els.orbm.propWrites;
    const Q = rig();
    const qp = await start(Q);
    eq('P4 the page has the motion module at gain 1 and gives it to the orb', [Q.run("typeof orbMotion.feed"), Q.run('orbMotion.gain()'), Q.run('orb.stats().motionWrites')], ['function', 1, 0]);
    {   // asleep: the module listens (it is warm at the wake), the orb is not touched
      const before = Q.snap(), qd = Q.draws(), qo = Q.ops();
      mot(Q, 3, 0); mot(Q, 2, -0.5);
      const after = Q.snap();
      eq('asleep: braking writes nothing on #orbm, draws nothing, starts no timer or animation frame',
         [mw(Q), Q.run('orb.stats().motionWrites'), Q.draws() - qd, Q.ops() - qo, after.timeout - before.timeout, after.interval - before.interval, after.raf - before.raf], [0, 0, 0, 0, 0, 0, 0]);
      eq('P4 sleep: the module still saw the samples', Q.run('orbMotion.state().n') >= 300, true);
      mot(Q, 3, 0);
    }
    awake(Q, qp);
    eq('P4 listening', Q.disp(), 'listening');
    {
      // the 2 s 0.5 g brake fed while asleep moved the 30 s baseline: lon reads about +0.03 g after it, inside the drop's
      // 0.02 to 0.06 g fade: a faint bulge forms and settles (ruling 6: a feature, no extra suppression), then nothing
      const dA = Q.draws();
      mot(Q, 1.5, 0);
      const dB = Q.draws();
      mot(Q, 2, 0);
      eq('awake after a brake while asleep: the residue settles, then no draw for 2 s', [dB - dA <= 90, Q.draws() - dB], [true, 0]);
      const d1 = Q.draws(), b1 = Q.run('orb.stats().bodyDraws');
      mot(Q, 1, -0.5);
      const draws = Q.draws() - d1;
      eq('awake while braking 1 s at 60 Hz events: draws > 3 and at most 60 (63 with the edges)', [draws > 3, draws <= 63, Q.run('orb.stats().bodyDraws') - b1 > 3], [true, true, true]);
      eq('braking (ruling 8): the tail points UP the screen, the bright centre stays at the orb centre', [Q.run('orb.debug().q') < -0.3, Q.run('orb.debug().tipY') < -1.0], [true, true]);
      eq('the orb\'s own transform and the canvases\' styles are never written (CSS owns them)', [Q.els.orbm.style.transform, Q.els.orb.style.transform, Q.els.orbb.style.transform, Q.els.orbl.style.transform], [undefined, undefined, undefined, undefined]);
      mot(Q, 1.5, -0.7);
      eq('a 0.7 g brake (0.5 g reads about 0.45 on the lon path, barely past the 0.4 g ruling): the membrane torn on the wake side (up: tear < 0) and particles shed', [Q.run('orb.debug().tear') < -0.3, Q.run('orb.debug().live') > 0], [true, true]);
      // mic frames and motion events together share one 16 ms grid: at most 60 ticks a second in total (1 Dec)
      const t0 = Q.run('orb.stats().ticks'), l0 = Q.run('orb.stats().levelWrites'), dd = Q.draws();
      for (let i = 0; i < 150; i++) {                       // 3 s: accelerate, brake, accelerate; 50 Hz mic frames, 60 Hz motion
        Q.perf.t += 20; Q.feed(-25 - (i % 7), 1);
        Q.ctx.__ev = ev(i < 50 ? 0.25 : i < 100 ? -0.3 : 0.25); Q.run('onMotion(__ev)');
        if (i % 5 === 0) Q.run('onMotion(__ev)');
      }
      const ticks = Q.run('orb.stats().ticks') - t0;
      eq('level + motion together: at most 60 ticks and 60 draws per second, both drawn',
         [ticks <= 3 * 63, Q.draws() - dd <= 3 * 63, Q.run('orb.stats().levelWrites') - l0 >= 1, Q.draws() - dd > 60], [true, true, true, true]);   // the smoothed ring moves rarely on a 7 dB ripple (12 Dec)
    }
    {   // a right turn: roll in 30 deg/s for 1 s, then hold with the turn's yaw rate and load; GPS speed 20 m/s
      mot(Q, 4, 0);
      const gps = Q.gps;
      eq('P4 the page watches GPS', typeof gps.cb, 'function');
      const fixAt = () => gps.cb({timestamp: Date.now(), coords: {latitude: -36.7, longitude: 146.9, accuracy: 5, speed: 20, heading: 90}});
      const yaw = Math.tan(Math.PI / 6) * G / 20 * 180 / Math.PI;                  // world yaw rate, deg/s
      const w0 = mw(Q);
      fixAt(); mot(Q, 1, 0, {roll: 30});
      for (let i = 0; i < 3; i++) { fixAt(); mot(Q, 1, 0, {yaw: yaw * c30, load: 1 / c30}); }
      const dHold = Q.draws();
      for (let i = 0; i < 3; i++) { fixAt(); mot(Q, 1, 0, {yaw: yaw * c30, load: 1 / c30}); }
      const p = Q.els.orbm.props, lean = Q.run('orbMotion.state().lean');
      eq('right turn at 30 deg: lean from the gyro and the GPS speed; the orb slides right 0.25 R (--mx 12.5 % of the diameter)',
         [Math.abs(lean - 30) < 7, Math.abs(parseFloat(p['--mx']) - 12.5) < 2, mw(Q) > w0], [true, true, true]);
      eq('lean only (the turn\'s load is not a brake): --mx writes and 0 canvas draws', Q.draws() - dHold, 0);
      eq('no vertical displacement and no other property from a lean (ruling 7)', Object.keys(Q.els.orbm.props).filter(k => k !== '--mx' && k !== '--ma'), []);
      for (let i = 0; i < 3; i++) { fixAt(); mot(Q, 1, 0, i ? {} : {roll: -30}); }
      eq('P4 upright again after the corner', Math.abs(parseFloat(Q.els.orbm.props['--mx'])) < 2.5, true);
      {   // a shift left from before a sleep does not stay on screen after the wake (the drop resets to round, centred)
        const S = rig(); const sp = await start(S); awake(S, sp);
        S.gps.cb({timestamp: Date.now(), coords: {latitude: -36.7, longitude: 146.9, accuracy: 5, speed: 20, heading: 90}});
        mot(S, 1, 0, {roll: 30});
        const leaned = parseFloat(S.els.orbm.props['--mx']);
        S.run('orb.show(\'sleep\')'); S.run('orb.show(\'listening\')');
        eq('wake after a lean: --mx back to 0 at the wake (it was ' + leaned + ')', [leaned > 5, S.els.orbm.props['--mx']], [true, '0.00']);
      }
    }
    {   // thinking, and speaking an MP3 segment (no level writes there): the drop still moves, 60 draws a second at most
      Q.msg(qp, {t: 'state', s: 'thinking', turn: 3, epoch: 'o1'});
      let n = Q.draws(); mot(Q, 1, -0.5);
      const th = Q.draws() - n;
      Q.msg(qp, {t: 'state', s: 'ready', turn: 3, epoch: 'o1'});
      qp.onmessage({data: bin(3, 0)});
      n = Q.draws(); mot(Q, 1, 0.4);
      const sp = Q.draws() - n;
      eq('thinking and speaking: the drop moves, at most 60 draws a second', [Q.disp(), th > 3 && th <= 63, sp > 3 && sp <= 63], ['speaking', true, true]);
      eq('accelerating (ruling 8): the tail points DOWN the screen', Q.run('orb.debug().tipY') > 0.9, true);
    }
    {   // the setting: orb_motion 0 = off; any other value = on, no scaling (ruling 4); reduced motion = off
      const Z = rig();
      const zp = await start(Z, {orb_motion: 0});
      awake(Z, zp); mot(Z, 3, 0);
      const zd = Z.draws();
      mot(Z, 1, -0.5);
      eq('orb_motion 0: gain 0, no sample taken, no write, never a draw beyond the state paint', [Z.run('orbMotion.gain()'), Z.run('orbMotion.state().n'), mw(Z), Z.run('orb.stats().motionWrites'), Z.draws() - zd], [0, 0, 0, 0, 0]);
      const size = async (cfg, over) => { const A = rig(over); const ap = await start(A, cfg); awake(A, ap); mot(A, 3, 0); const a0 = A.draws(); mot(A, 1, -0.3);
        return [A.run('orbMotion.gain()'), +A.run('orb.debug().q').toFixed(6), A.draws() - a0]; };
      const one = await size({}), two = await size({orb_motion: 2}), junk = await size({orb_motion: 'x'});
      eq('orb_motion: default 1, 2 and junk are just "on": the same drop (rewritten: 2 no longer squashes more)', [one[0], two[0], junk[0], two[1] === one[1], junk[1] === one[1], one[1] < -0.1], [1, 1, 1, true, true, true]);
      const RM = rig({matchMedia: q => ({matches: /prefers-reduced-motion/.test(q)})});
      const rp = await start(RM, {orb_motion: 2});
      awake(RM, rp); mot(RM, 3, 0);
      const rd = RM.draws();
      for (let i = 0; i < 60; i++) { RM.frames(i % 2 ? -20 : -45, 1); RM.ctx.__ev = ev(-0.5); RM.run('onMotion(__ev)'); }
      RM.msg(rp, {t: 'state', s: 'thinking', turn: 1, epoch: 'o1'});
      const rd2 = RM.draws();
      mot(RM, 1, -0.5);
      eq('prefers-reduced-motion: off whatever the setting; loud voice + braking draw nothing; a state change paints once',
         [RM.run('orbMotion.gain()'), rd2 - rd, RM.draws() - rd2, mw(RM)], [0, 1, 0, 0]);
    }
    {   // design 6: true rest on a fresh page draws nothing; a 0.3 g brake bends the drop but does not tear (ruling 4)
      const RR = rig();
      const rp = await start(RR);
      mot(RR, 3, 0); awake(RR, rp);
      const n0 = RR.draws();
      mot(RR, 3, 0);
      eq('awake at rest for 3 s: 0 draws, 0 property writes', [RR.draws() - n0, mw(RR)], [0, 0]);
      mot(RR, 1.5, -0.3);
      eq('a 0.3 g brake on the page: the tail up (about 0.45 R), the membrane pressed but not torn, no particle (ruling 4)',
         [RR.run('orb.debug().q') < -0.2, RR.run('orb.debug().tipY') < -1.0, RR.run('orb.debug().tear'), RR.run('orb.debug().live')], [true, true, 0, 0]);
    }
    {   // app switches: one repaint when the page comes back (canvas backing stores may have been dropped)
      eq('the page repaints the orb on visibilitychange and pageshow (no timer)', [/document\.addEventListener\('visibilitychange', \(\) => \{[^}]*orb\.repaint\(\)/.test(html),
         /addEventListener\('pageshow', \(\) => orb\.repaint\(\)\)/.test(html), /addEventListener\('resize', \(\) => orb\.resize\(\)\)/.test(html)], [true, true, true]);
      const dr = Q.draws();
      Q.run('orb.repaint()');
      eq('repaint awake: exactly one draw', Q.draws() - dr, 1);
      const S = rig(); await start(S);
      const sd = S.draws(), so = S.ops();
      S.run('orb.repaint(); orb.resize()');
      eq('repaint or resize asleep: nothing', [S.draws() - sd, S.ops() - so], [0, 0]);
    }
    {   // the motion data still reaches the ride log exactly as before
      eq('P4 telemetry still gets every sample (the ride log is unchanged)', /tel\.onMotion\(m\);/.test(html) || /tel\.onMotion\(\{g, la/.test(html), true);
    }
  }
  // ---- battery: per state, what runs per second (rig-measured over 2 s of 50 Hz frames)
  const battery = {};
  {
    const B = rig();
    const bp = await start(B);
    const bev = lon => ({acceleration: {x: 0, y: 0, z: 9.81 * lon}, accelerationIncludingGravity: {x: 0, y: -9.81, z: 9.81 * lon}, rotationRate: {alpha: 0, beta: 0, gamma: 0}});
    const measure = async (name, frameDb) => {
      const s0 = B.snap(), w0 = B.run('orb.stats().levelWrites'), m0 = B.run('orb.stats().motionWrites'), k0 = B.run('orb.stats().ticks'), d0 = B.draws();
      for (let i = 0; i < 100; i++) {                // 2 s of frames at the page's 20 ms cadence (simulated clock)
        B.frames(frameDb - (frameDb > -60 ? i % 7 : 0), 1);   // a talking level (it moves) or quiet
        B.ctx.__ev = bev(0.4 * Math.sin(i / 8)); B.run('onMotion(__ev)');   // P4: with the bike moving under it (a 1 Hz surge, 0.4 g)
      }
      await tick(10);
      const s1 = B.snap();
      battery[name] = {js_timers_per_s: (s1.timeout - s0.timeout + s1.interval - s0.interval) / 2, animation_frames_per_s: (s1.raf - s0.raf) / 2,
                       level_writes_per_s: (B.run('orb.stats().levelWrites') - w0) / 2, css_animations: B.run('orb.animations()'),
                       motion_frames_per_s: (B.run('orb.stats().motionWrites') - m0) / 2, style_ticks_per_s: (B.run('orb.stats().ticks') - k0) / 2,
                       canvas_draws_per_s: (B.draws() - d0) / 2};
    };
    await measure('sleep', -70);
    awake(B, bp);
    await measure('listening', -25);
    B.msg(bp, {t: 'state', s: 'thinking', turn: 1, epoch: 'o1'});
    await measure('thinking', -70);
    B.msg(bp, {t: 'state', s: 'ready', turn: 1, epoch: 'o1'});
    bp.onmessage({data: bin(1, 0)});
    await measure('speaking', -70);
    eq('battery: no JS timers or animation frames from the orb in any state',
       Object.values(battery).every(b => b.js_timers_per_s === 0 && b.animation_frames_per_s === 0), true);
    eq('battery: level writes only in listening, <= 60/s', [battery.sleep.level_writes_per_s, battery.listening.level_writes_per_s <= 63 && battery.listening.level_writes_per_s > 0,
       battery.thinking.level_writes_per_s, battery.speaking.level_writes_per_s], [0, true, 0, 0]);
    eq('battery: canvas draws: none asleep, at most 60/s awake while the bike surges; ticks at most 60/s in every state',
       [battery.sleep.canvas_draws_per_s, battery.sleep.style_ticks_per_s, ['listening', 'thinking', 'speaking'].every(s => battery[s].canvas_draws_per_s > 3 && battery[s].canvas_draws_per_s <= 63),
        Object.values(battery).every(b => b.style_ticks_per_s <= 63)], [0, 0, true, true]);
    eq('battery: no lean, no shift writes (the surge is not a lean)', Object.values(battery).map(b => b.motion_frames_per_s), [0, 0, 0, 0]);
    eq('battery: CSS animations running: sleep 0, listening 1, thinking 1, speaking 1',
       [battery.sleep.css_animations, battery.listening.css_animations, battery.thinking.css_animations, battery.speaking.css_animations], [0, 1, 1, 1]);
  }
  console.log(JSON.stringify({checks: T.checks, failures: T.failures, battery}));
  process.exit(0);
})().catch(T.crash);
