// R4-2b: the whole ride sampled continuously at 30 Hz (static/telemetry.js RideHz30; no trigger, no pre-roll) and its
// page wiring (static/index.html: devicemotion -> RideHz30 -> RideOutbox -> the telemetry batch; hello caps.motion_ms).
// Chunks of up to 30 s, {kind:'hz30', ride, t0, t, hz:30, motion_ms, uncal, s}. Phone axis-aligned with the bike for
// clarity: x forward, y left, z up; gravity points -z. Prints {checks, failures}.
'use strict';
const path = require('path');
const {RideHz30, RIDE_HZ30_DEFAULTS, rideHz30Sample, RideOutbox} = require(path.join(__dirname, '..', 'static', 'telemetry.js'));
const {loadPage, tick} = require('./page_rig.js');

let checks = 0;
const failures = [];
function eq(name, got, want) { checks++; if (JSON.stringify(got) !== JSON.stringify(want)) failures.push({name, got, want}); }
function ok(name, cond, info) { checks++; if (!cond) failures.push({name, got: info}); }

const G = 9.81, CAL = {down: [0, 0, -1], forward: [1, 0, 0], sign: 1};
const UNCAL = {down: [0, 0, -1], forward: null, sign: 0};
const T0 = 1794000000000;
function sample(lon, lean, yaw, pitch) {
  const L = (lean || 0) * Math.PI / 180;
  return {g: [0, -G * Math.sin(L), -G * Math.cos(L)], la: [lon * G, 0, 0], rot: [0, -(pitch || 0), -(yaw || 0)]};
}
function drive(b, secs, f, opts) {
  const o = Object.assign({hz: 60, cal: CAL, t0: T0}, opts);
  const n = Math.round(secs * o.hz);
  for (let i = 0; i < n; i++) {
    const ts = i / o.hz, v = f(ts);
    b.onMotion(sample(v[0], v[1], v[2], v[3]), o.t0 + Math.round(ts * 1000), typeof o.cal === 'function' ? o.cal(ts) : o.cal);
  }
  return o.t0 + Math.round(secs * 1000);
}
const span = x => x.s[x.s.length - 1][0];

// 1. defaults: one object, no trigger thresholds
eq('1 defaults (1 Dec: 60 Hz, every native event)', RIDE_HZ30_DEFAULTS, {hz: 60, raw: true, chunk_s: 30, idle_ms: 1000, max_samples: 3000});

// 2. the sample: [dt ms, lon G, lat G, lean deg, pitch deg/s, yaw deg/s], rounded (G 0.001, degrees 0.1)
{
  eq('2 sample values', rideHz30Sample(sample(-0.31234, 20.04, 7.26, -1.23), CAL), [-0.312, 0, 20, -1.2, 7.3]);
  eq('2 uncalibrated: lon, lat, lean, pitch unknown; yaw from down only', rideHz30Sample(sample(-0.3, 20, 7.26, 0), UNCAL),
     [null, null, null, null, 7.3]);
}

// 3. continuous: quiet upright cruising is sampled too (no trigger), from the first motion sample on
{
  const b = RideHz30();
  const end = drive(b, 9, () => [0, 0, 0]);
  b.tick(end + 2000);
  const out = b.take();
  eq('3 one chunk for 9 s of quiet riding', out.length, 1);
  const x = out[0];
  eq('3 kind and rate', [x.kind, x.hz], ['hz30', 60]);
  ok('3 starts at the first motion sample', Math.abs(x.t0 - T0) <= 34, x.t0 - T0);
  ok('3 every native event (60 a second) for the whole span', Math.abs(x.s.length - 9 * 60) <= 2, x.s.length);
  ok('3 offsets rise, first is 0', x.s[0][0] === 0 && x.s.every((s, i) => i === 0 || s[0] > x.s[i - 1][0]), x.s.slice(0, 3));
  eq('3 t is the chunk end', x.t, x.t0 + span(x));
  eq('3 no uncalibrated samples', x.uncal, 0);
  ok('3 measured native interval ~16.7 ms', Math.abs(x.motion_ms - 16.7) < 0.6, x.motion_ms);
  eq('3 take empties', b.take().length, 0);
}

// 4. slotted (raw off, 30 Hz): each sample is the mean of the native samples in its 1/30 s slot
{
  const b = RideHz30({hz: 30, raw: false});
  const end = drive(b, 4, t => [-(Math.round(t * 60) % 2 ? 0.4 : 0.2), 0, 0], {t0: T0 + 8});
  b.tick(end + 5000);
  const mid = b.take()[0].s.slice(5, -5);
  ok('4 slot means are -0.3', mid.every(s => Math.abs(s[1] + 0.3) < 0.002), mid.slice(0, 4).map(s => s[1]));
}
// 4b. raw (the default): each native event is kept as it came, at its own time, jitter and all
{
  const b = RideHz30();
  let t = T0;
  for (let i = 0; i < 240; i++) { t += 15 + (i % 3); b.onMotion(sample(i % 2 ? -0.4 : -0.2, 0, 0, 0), t, CAL); }
  b.tick(t + 5000);
  const x = b.take()[0];
  eq('4b raw: every event kept', x.s.length, 240);
  ok('4b raw: the values as they came', x.s.slice(0, 4).every((s, i) => Math.abs(s[1] - (i % 2 ? -0.4 : -0.2)) < 0.002), x.s.slice(0, 4).map(s => s[1]));
  ok('4b raw: the offsets are the event times', x.s[1][0] - x.s[0][0] === 16 && x.s[2][0] - x.s[1][0] === 17, x.s.slice(0, 3).map(s => s[0]));
}
// 4c. raw: two events in the same ms are both kept (1 ms apart); a clock that steps back drops until it catches up;
// a chunk closes at max_samples so a fast phone never overflows the server's limit
{
  const b = RideHz30({max_samples: 50});
  b.onMotion(sample(0, 0, 0, 0), T0, CAL); b.onMotion(sample(0, 0, 0, 0), T0, CAL); b.onMotion(sample(0, 0, 0, 0), T0 + 1, CAL);
  b.onMotion(sample(0, 0, 0, 0), T0 - 100, CAL);
  let t = T0 + 20;
  for (let i = 0; i < 120; i++) { b.onMotion(sample(0, 0, 0, 0), t, CAL); t += 10; }
  b.tick(t + 5000);
  const out = b.take();
  eq('4c same-ms events kept 1 ms apart, the stepped-back one dropped', out[0].s.slice(0, 3).map(s => s[0]), [0, 1, 2]);
  ok('4c chunks close at max_samples', out.length === 3 && out.every(x => x.s.length <= 50), out.map(x => x.s.length));
}

// 5. chunks of at most 30 s, back to back with no sample lost between them
{
  const b = RideHz30();
  const end = drive(b, 75, t => [0, 20 * Math.sin(t), 8]);
  eq('5 two full chunks while still riding', b.take().length, 2);
  const c = RideHz30();
  drive(c, 75, t => [0, 20 * Math.sin(t), 8]);
  c.tick(end + 3000);
  const out = c.take();
  eq('5 three chunks after the motion stops', out.length, 3);
  ok('5 each spans under 30 s', out.every(x => span(x) < 30000), out.map(span));
  ok('5 back to back: the next starts one slot after the last', out[1].t0 - out[0].t <= 34 && out[2].t0 - out[1].t <= 34,
     [out[1].t0 - out[0].t, out[2].t0 - out[1].t]);
  ok('5 every event kept', Math.abs(out.reduce((n, x) => n + x.s.length, 0) - 75 * 60) <= 2, out.map(x => x.s.length));
}

// 6. before calibration settles: samples are marked (nulls) and counted
{
  const b = RideHz30();
  drive(b, 6, () => [-0.3, 0, 0], {cal: t => (t < 3 ? UNCAL : CAL)});
  b.tick(T0 + 9000);
  const x = b.take()[0];
  ok('6 uncalibrated samples counted', x.uncal > 80 && x.uncal < x.s.length, [x.uncal, x.s.length]);
  ok('6 marked with nulls', x.s.filter(s => s[1] === null).length === x.uncal, x.s.slice(0, 2));
}

// 7. motion that stops (page in the background): the open chunk is closed after idle_ms, the next motion starts a new one
{
  const b = RideHz30();
  drive(b, 2, () => [-0.1, 0, 0]);
  b.tick(T0 + 2500);
  eq('7 still open within idle_ms', b.take().length, 0);
  b.tick(T0 + 3200);
  eq('7 closed by the clock', b.take().length, 1);
  drive(b, 2, () => [0, 0, 0], {t0: T0 + 60000});
  b.tick(T0 + 63500);
  const y = b.take();
  ok('7 a new chunk after the gap (the time offset shows it)', y.length === 1 && Math.abs(y[0].t0 - (T0 + 60000)) <= 34,
     y.map(x => x.t0 - T0));
}

// 8. the outbox: a batch carries at most maxChunks hz30 chunks and stays a prefix
{
  const ob = RideOutbox();
  ob.add({t: 1}); ob.add({kind: 'hz30', t: 1.5}); ob.add({t: 2}); ob.add({kind: 'hz30', t: 2.5}); ob.add({t: 3});
  eq('8 cut before the second chunk', ob.batch(600, 1).map(r => r.t), [1, 1.5, 2]);
  ob.ack(2);
  eq('8 the unsent chunk survives the ack', ob.batch(600, 1).map(r => r.t), [2.5, 3]);
}

// 9. the page: devicemotion feeds RideHz30, chunks go through the outbox into the telemetry batch (12 at most), the
// hello reports caps.motion_ms once measured, and an ack that leaves a backlog sends the next batch at once
async function page() {
  let now = T0;
  class FakeDate extends Date { constructor(...a) { super(...(a.length ? a : [now])); } static now() { return now; } }
  const P = loadPage({Date: FakeDate});
  await P.els.b1.onclick();
  await tick(20);
  const ws = P.pages()[0];
  ws.readyState = 1; ws.onopen();
  P.msg(ws, {t: 'hello', v: 2, epoch: 'e1', cfg: {stt_route: 'phone', telemetry_batch_s: 30, wake: {engine: 'transcript'}}});
  P.run('tel.calibration = () => ({down: [0, 0, -1], forward: [1, 0, 0], sign: 1})');
  const ev = lon => ({acceleration: {x: lon * G, y: 0, z: 0}, accelerationIncludingGravity: {x: lon * G, y: 0, z: -G},
                      rotationRate: {alpha: 0, beta: 0, gamma: 0}, interval: 16.7});
  for (let i = 0; i < 6 * 60; i++) {          // 6 s of quiet riding: sampled although nothing happens
    now = T0 + Math.round(i * 1000 / 60);
    P.run('onMotion')(ev(0));
  }
  now = T0 + 8000;
  P.run('telemetryTick()');
  P.run('flushTelemetry(true)');
  const batch = ws.sent.filter(m => m.t === 'telemetry').pop().batch;
  const chunks = batch.filter(r => r.kind === 'hz30');
  eq('9 one chunk in the batch', chunks.length, 1);
  ok('9 with the ride id, 60 Hz and ~6 s of samples', chunks[0] && chunks[0].ride && chunks[0].ride.startsWith('ride-') &&
     chunks[0].hz === 60 && Math.abs(chunks[0].s.length - 360) <= 2, chunks[0] && [Object.keys(chunks[0]), chunks[0].s.length]);
  ok('9 the chunk sorts after the records before it (t = when it was added + 0.5 ms)', chunks[0] && chunks[0].t === T0 + 8000.5,
     chunks[0] && chunks[0].t);
  eq('9 no burst kind left', batch.filter(r => r.kind === 'burst').length, 0);
  // a backlog of 20 chunks (a long signal gap): 6 per batch (1 Dec: 60 Hz chunks are twice the size), and the ack of
  // a full batch sends the rest at once: 21 chunks (this one was not acked yet) go 6, 6, 6, 3
  for (let k = 0; k < 20; k++) P.run('outbox').add({kind: 'hz30', ride: 'r', t0: T0, t: T0 + 9000 + k, hz: 60, s: []});
  P.run('flushTelemetry(true)');
  const tels = () => ws.sent.filter(m => m.t === 'telemetry');
  const counts = [tels().slice(-1)[0].batch.filter(r => r.kind === 'hz30').length];
  for (let k = 0; k < 6; k++) {
    const n0 = tels().length, last = tels().slice(-1)[0].batch;
    P.msg(ws, {t: 'telemetry_ack', ride: P.run('RIDE'), upto: last[last.length - 1].t});
    if (tels().length === n0) break;
    counts.push(tels().slice(-1)[0].batch.filter(r => r.kind === 'hz30').length);
  }
  eq('9 at most 6 chunks per batch; each ack of a full batch sends the next at once; an empty outbox sends nothing', counts, [6, 6, 6, 3]);
  ws.onclose({code: 1006});
  await tick(1100);
  const ws2 = P.pages()[1];
  ws2.readyState = 1; ws2.onopen();
  const h = ws2.sent.filter(m => m.t === 'hello')[0];
  ok('9 the hello after motion started carries motion_ms', h && Math.abs(h.caps.motion_ms - 16.7) < 0.6, h && h.caps);
  // 10. review 2: the sample time is the event's own stamp when it agrees with the wall clock (within 500 ms), and the
  // handler's time when it does not (WebKit's event clock stops while the phone sleeps: a 5 s lag after a lock)
  P.run('hz30.take()');
  const TO = T0 - 100000;
  P.run(`performance = {timeOrigin: ${TO}, now() { return Date.now() - ${TO}; }}`);
  const at = [];
  for (let i = 0; i < 4; i++) {
    now = T0 + 20000 + i * 17;
    P.run('onMotion')(Object.assign(ev(0), {timeStamp: now - TO - 3}));          // 3 ms early: trusted
  }
  for (let i = 0; i < 4; i++) {
    now = T0 + 20100 + i * 17;
    P.run('onMotion')(Object.assign(ev(0), {timeStamp: now - TO - 5000}));       // 5 s behind: not trusted
  }
  now = T0 + 23000; P.run('hz30.tick(Date.now())');
  const c10 = P.run('hz30.take()')[0];
  const ts = c10 ? c10.s.map(s => c10.t0 + s[0]) : [];
  eq('10 trusted stamps are used, a lagging clock falls back to the wall clock',
     ts, [0, 1, 2, 3].map(i => T0 + 20000 + i * 17 - 3).concat([0, 1, 2, 3].map(i => T0 + 20100 + i * 17)));
}

page().then(() => { console.log(JSON.stringify({checks, failures})); process.exit(0); },
            e => { failures.push({name: 'crash', got: String(e.stack || e)}); console.log(JSON.stringify({checks, failures})); process.exit(0); });
