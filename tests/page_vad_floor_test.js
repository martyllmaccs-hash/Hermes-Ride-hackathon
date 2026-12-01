// R8: the adaptive VAD on the page. hello cfg.vad.floor_db configures the gate; a live {t:'tune', vad:{floor_db}}
// switches it mid-ride (alone, without a base_db) and is acknowledged; junk is ignored. A0: each 1 Hz telemetry record
// carries the gate's per-second mic summary (levels()). Prints {checks, failures}.
'use strict';
const {loadPage, tick, checker} = require('./page_rig.js');
const T = checker(), {eq} = T;

class FakeWorker {
  constructor() {}
  postMessage(m) { if (m.t === 'init') setTimeout(() => this.onmessage({data: {t: 'ready'}}), 5); }
  terminate() {}
}

async function main() {
  const P = loadPage({Worker: FakeWorker});
  await P.els.b1.onclick();
  await tick(20);
  const page = P.pages()[0];
  page.readyState = 1; page.onopen();
  P.msg(page, {t: 'hello', v: 2, epoch: 't1', cfg: {stt_route: 'server', vad: {base_db: -18, k: 0.15, cap_db: -5, floor_db: 6},
                                                     wake: {engine: 'sherpa', threshold: 0.25}}});
  await tick(50);
  eq('hello: floor_db reaches the gate', P.run('gate.opts().floor_db'), 6);

  P.msg(page, {t: 'tune', vad: {floor_db: 0}});
  await tick(20);
  eq('tune floor only: gate switched off, base kept', [P.run('gate.opts().floor_db'), P.run('gate.opts().base_db')], [0, -18]);
  const t1 = page.sent.filter(m => m.t === 'tuned').pop();
  eq('tune floor: acknowledged with the value in use', [t1 && t1.ok, t1 && t1.vad_floor_db], [true, 0]);

  P.msg(page, {t: 'tune', vad: {floor_db: 9}});
  await tick(20);
  P.msg(page, {t: 'tune', vad: {floor_db: 'junk'}});
  await tick(20);
  P.msg(page, {t: 'tune', vad: {floor_db: 99}});
  await tick(20);
  P.msg(page, {t: 'tune', vad: {floor_db: '  '}});
  await tick(20);
  P.msg(page, {t: 'tune', vad: {floor_db: true}});
  await tick(20);
  eq('junk and out-of-range ignored', P.run('gate.opts().floor_db'), 9);
  P.msg(page, {t: 'tune', vad: {floor_db: 2}});
  await tick(20);
  eq('under 3 dB is off', P.run('gate.opts().floor_db'), 0);
  P.msg(page, {t: 'tune', vad: {floor_db: 9}});
  await tick(20);

  // A0: a second of mic frames, then a telemetry tick: the record carries mic
  P.feed(-20, 50);
  P.run("tel.onGps({t: Date.now(), lat: 51.5074, lon: -0.1278, acc: 5, spd: 10, hdg: 90})");
  P.run('telemetryTick()');
  const mic = JSON.parse(P.run('JSON.stringify((lastRec || {}).mic || null)'));
  eq('the 1 Hz record has mic levels', mic && Object.keys(mic).sort(), ['alt', 'floor', 'p20', 'p50', 'p90', 'run', 'thr', 'zero']);
  eq('mic p50 is the fed level', mic && Math.round(mic.p50), -20);
  P.run('telemetryTick()');
  eq('no new frames: no mic on the next record', JSON.parse(P.run('JSON.stringify((lastRec || {}).mic || null)')), null);
  T.done();
}
main();
