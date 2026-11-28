// R6: live tuning. The server pushes {t:'tune', vad:{base_db}, wake:{threshold}} mid-ride (the rider says "VAD up" /
// "wake up"); the page re-configures the gate at once, reloads the sherpa spotter with the new threshold (the old
// one keeps listening until the new one is ready) and answers {t:'tuned'}. Prints {checks, failures}.
'use strict';
const {loadPage, tick, checker} = require('./page_rig.js');
const T = checker(), {eq} = T;

const workers = [];
class FakeWorker {
  constructor(url) { this.url = url; this.inits = []; this.terminated = false; workers.push(this); }
  postMessage(m) {
    if (m.t === 'init') { this.inits.push(m); setTimeout(() => this.onmessage({data: {t: 'ready'}}), 5); }
  }
  terminate() { this.terminated = true; }
}

async function main() {
  const P = loadPage({Worker: FakeWorker});
  await P.els.b1.onclick();
  await tick(20);
  const page = P.pages()[0];
  page.readyState = 1; page.onopen();
  P.msg(page, {t: 'hello', v: 2, epoch: 't1', cfg: {stt_route: 'server', vad: {base_db: -38, k: 0.15, cap_db: -25},
                                                     wake: {engine: 'sherpa', threshold: 0.25}}});
  await tick(50);
  eq('start: sherpa at 0.25, gate at -38', [P.run('engineName'), workers.length, workers[0].inits[0].threshold,
                                             P.run('gate.opts().base_db')], ['sherpa', 1, 0.25, -38]);

  P.msg(page, {t: 'tune', vad: {base_db: -35}});
  await tick(20);
  eq('vad only: gate re-configured at once, no spotter reload', [P.run('gate.opts().base_db'), P.run('gate.opts().k'),
                                                                 workers.length], [-35, 0.15, 1]);
  const t1 = page.sent.filter(m => m.t === 'tuned').pop();
  eq('vad only: acknowledged', [t1.vad_base_db, t1.wake_threshold, t1.ok], [-35, 0.25, true]);

  P.msg(page, {t: 'tune', wake: {threshold: 0.2}});
  eq('the old spotter keeps listening while the new one loads', [P.run('!!wakeEngine'), workers[0].terminated], [true, false]);
  await tick(50);
  eq('wake: a new spotter at 0.2 replaced the old one', [workers.length, workers[1].inits[0].threshold,
                                                         workers[0].terminated, workers[1].terminated, P.run('engineName')],
     [2, 0.2, true, false, 'sherpa']);
  const t2 = page.sent.filter(m => m.t === 'tuned').pop();
  eq('wake: acknowledged after the reload', [t2.wake_threshold, t2.ok], [0.2, true]);

  P.msg(page, {t: 'tune', wake: {threshold: 0.2}});
  await tick(30);
  eq('same threshold again: no reload', workers.length, 2);
  P.msg(page, {t: 'tune', vad: {base_db: -15, cap_db: -5}});
  await tick(20);
  eq('vad above the old -20 limit, ceiling moved with it', [P.run('gate.opts().base_db'), P.run('gate.opts().cap_db'),
                                                           P.run('gate.threshold()')], [-15, -5, -15]);
  P.msg(page, {t: 'tune', vad: {base_db: -35, cap_db: -22}});
  await tick(20);
  P.msg(page, {t: 'tune', vad: {base_db: 'junk'}, wake: {threshold: 7}});
  await tick(30);
  eq('junk ignored', [P.run('gate.opts().base_db'), workers.length], [-35, 2]);

  // a hit from the new spotter still wakes
  P.run('gate.sleep()');
  workers[1].onmessage({data: {t: 'hit', keyword: 'HEY_LANA', score: 1}});
  await tick(10);
  eq('the new spotter wakes the page', page.sent.filter(m => m.t === 'wake').length >= 1, true);

  // a failed reload keeps the old spotter
  class FailWorker extends FakeWorker {
    postMessage(m) {
      if (m.t === 'init') { this.inits.push(m); const fail = workers.length > 3;
        setTimeout(() => this.onmessage({data: fail ? {t: 'error', error: 'wasm trap'} : {t: 'ready'}}), 5); }
    }
  }
  const Q = loadPage({Worker: FailWorker});
  await Q.els.b1.onclick();
  await tick(20);
  const qp = Q.pages()[0];
  qp.readyState = 1; qp.onopen();
  Q.msg(qp, {t: 'hello', v: 2, epoch: 't2', cfg: {stt_route: 'server', wake: {engine: 'sherpa', threshold: 0.25}}});
  await tick(50);
  const before = workers.length;
  Q.msg(qp, {t: 'tune', wake: {threshold: 0.15}});
  await tick(50);
  const t3 = qp.sent.filter(m => m.t === 'tuned').pop();
  eq('failed reload: old spotter kept, says so', [workers.length - before, workers[before - 1].terminated, Q.run('engineName'),
                                                  t3.ok, t3.wake_threshold], [1, false, 'sherpa', false, 0.25]);
  T.done();
}
main().catch(T.crash);
