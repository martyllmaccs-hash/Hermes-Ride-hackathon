// R6c: the page puts the mic level on every gate change it reports, so the server's gate_log can say how loud the
// rider was when the gate went to sleep (a sleep in the middle of a sentence). Prints {checks, failures}.
'use strict';
const {loadPage, tick, checker} = require('./page_rig.js');
const T = checker(), {eq} = T;

async function main() {
  const P = loadPage({});
  await P.els.b1.onclick();
  await tick(20);
  const page = P.pages()[0];
  page.readyState = 1; page.onopen();
  P.msg(page, {t: 'hello', v: 2, epoch: 'g1', cfg: {stt_route: 'server', window_s: 1, wake: {engine: 'sherpa', load_timeout_ms: 300}}});
  await tick(400);                       // no Worker: the transcript engine, so the gate goes sleep -> probe -> ...

  P.feed(-20, 16);                       // loud voiced speech in sleep opens a probe
  P.msg(page, {t: 'wake_hit', epoch: 'g1'});
  const gates = () => page.sent.filter(m => m.t === 'gate');
  eq('awake reported', gates().map(m => m.s).slice(-1), ['awake']);
  const awake = gates().pop();
  eq('every gate message carries a number for the mic level', typeof awake.db, 'number');

  P.feed(-70, 400);                      // quiet for longer than the window (R7-B: the wake cue, which never ends in
                                         // this rig, pauses the window clock for hold_max_ms 6 s first): the gate sleeps
  const last = gates().pop();
  eq('the sleep is reported with its level', [last.s, typeof last.db], ['sleep', 'number']);
  eq('the level is the real last frame, not a made-up value', last.db <= -60, true);

  const gate = P.run('gate.level()');
  eq('gate.level() is still the orb read-out', typeof gate, 'number');
  T.done();
}
main().catch(T.crash);
