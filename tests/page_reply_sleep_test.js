// Reply into a sleeping gate (ride of 5 Dec): at speed the VAD bar sat over the rider's voice, so the window timer put
// the gate to sleep while he talked; the server kept his words (sleep_kept) and Hermes answered, but the reply played
// while the page's gate was asleep. setSpeaking(true) only acts from awake/window, so no follow-up window opened and
// the orb showed sleep the moment her reply ended (20 of 66 turns that day). Now a reply to the rider's own turn (one
// the server announced with a 'thinking' frame) opens the gate straight into speaking, so her end gives the usual
// window. A notice (cron, approval line: no thinking frame), MUTE and the hard stop never open it.
// The real index.html scripts in node (tests/page_rig.js). Prints {checks, failures}.
'use strict';
const {loadPage, tick, checker} = require('./page_rig.js');
const T = checker(), {eq} = T;

function rig() {
  const tracks = [];
  const track = () => { const t = {label: 'fake mic', readyState: 'live', enabled: true, muted: false, l: {},
                                   addEventListener(n, f) { (this.l[n] = this.l[n] || []).push(f); },
                                   stop() { this.readyState = 'ended'; }}; tracks.push(t); return t; };
  const navigator = {userAgent: 'node-page-test', geolocation: {watchPosition() {}},
    mediaSession: {metadata: null, setActionHandler() {}},
    mediaDevices: {getUserMedia: async () => { const t = track(); return {getAudioTracks: () => [t], getTracks: () => [t]}; }}};
  class AC {
    constructor() { this.audioWorklet = {addModule: async () => {}}; this.state = 'running'; }
    createMediaStreamSource() { return {connect() {}, disconnect() {}}; }
    close() { this.state = 'closed'; return Promise.resolve(); }
    resume() { return Promise.resolve(); }
  }
  const P = loadPage({navigator, AudioContext: AC, RIDE_SETUP_WAIT: {hello: 500, revive: 30, revive_tap: 30}});
  P.audio.pause = () => {};
  P.disp = () => P.run('C.display()');
  P.gs = () => P.run('gate.state()');
  P.drain = () => { for (let i = 0; i < 6; i++) { P.audio.fire('playing'); P.audio.fire('ended'); } };
  return P;
}
async function start(P) {
  await P.els.b1.onclick();
  const page = P.pages()[0];
  page.readyState = 1; page.onopen();
  P.msg(page, {t: 'hello', epoch: 'r1', cfg: {stt_route: 'server', play_buffer_ms: 0, window_s: 2, wake: {engine: 'transcript'}}});
  await tick(40);
  return page;
}
const bin = (turn, seq) => { const b = new ArrayBuffer(10), v = new DataView(b); v.setUint8(0, 1); v.setUint32(1, turn); v.setUint16(5, seq); return b; };
const gates = (page, from) => page.sent.slice(from || 0).filter(m => m.t === 'gate').map(m => m.s);
// a reply of one segment for `turn`: optional thinking/ready frames, the segment playing, its end
function reply(P, page, turn, rider) {
  if (rider) { P.msg(page, {t: 'state', s: 'thinking', turn, epoch: 'r1'}); P.msg(page, {t: 'state', s: 'ready', turn, epoch: 'r1'}); }
  P.drain();                               // the thinking and done cues first
  page.onmessage({data: bin(turn, 0)});
  P.audio.fire('playing');
}
function finish(P, page, turn) {
  P.audio.fire('ended');
  P.msg(page, {t: 'end', turn, segs: 1, epoch: 'r1'});
  P.drain();
  P.msg(page, {t: 'state', s: 'listening', epoch: 'r1'});
}

(async () => {
  {   // 1. the rider's own turn answered while the gate sleeps: the reply opens the gate, her end leaves a window
    const P = rig();
    const page = await start(P);
    eq('1 guard: the gate starts asleep', [P.gs(), P.disp()], ['sleep', 'sleep']);
    const from = page.sent.length;
    reply(P, page, 5, true);
    eq('1 her reply plays: the gate is speaking (STT open for a barge), shown as speaking',
       [P.gs(), P.run('gate.isOpen()'), P.disp()], ['speaking', true, 'speaking']);
    finish(P, page, 5);
    eq('1 her reply ended: a window, shown as listening, not sleep', [P.gs(), P.disp() === 'sleep'], ['window', false]);
    eq('1 the server hears speaking then window', gates(page, from), ['speaking', 'window']);
    eq('1 no wake frame was invented (turns.jsonl wake counts stay real)', page.sent.slice(from).filter(m => m.t === 'wake').length, 0);
    P.feed(-70, 700);                        // quiet past window_s and the done cue's capped hold
    eq('1 quiet: the window closes as usual (why window)', [P.gs(), page.sent.filter(m => m.t === 'gate').pop().why], ['sleep', 'window']);
  }
  {   // 2. a notice (no thinking frame: a cron line, an approval notice) never opens the mic
    const P = rig();
    const page = await start(P);
    const from = page.sent.length;
    reply(P, page, 9, false);
    eq('2 notice playing: shown as speaking, the gate stays asleep', [P.disp(), P.gs(), P.run('gate.isOpen()')], ['speaking', 'sleep', false]);
    finish(P, page, 9);
    eq('2 notice over: asleep, no gate change sent', [P.gs(), P.disp(), gates(page, from).length], ['sleep', 'sleep', 0]);
  }
  {   // 3. muted: a reply keeps playing but opens nothing (MUTE promises nothing leaves the phone)
    const P = rig();
    const page = await start(P);
    P.els.mute.onclick(); P.drain();
    const from = page.sent.length;
    reply(P, page, 6, true);
    eq('3 muted reply: the gate stays asleep, STT closed', [P.gs(), P.run('gate.isOpen()')], ['sleep', false]);
    finish(P, page, 6);
    eq('3 muted reply over: muted, asleep, no gate change sent', [P.disp(), P.gs(), gates(page, from).length], ['muted', 'sleep', 0]);
  }
  {   // 4. after the hard stop nothing opens
    const P = rig();
    const page = await start(P);
    P.run("stopCapture('test')");
    reply(P, page, 7, true);
    eq('4 stopped: a reply opens nothing', [P.gs(), P.run('gate.isOpen()')], ['sleep', false]);
  }
  {   // 5. an awake turn behaves as before: wake, reply, window
    const P = rig();
    const page = await start(P);
    P.run('wakeNow(1)'); P.drain(); P.feed(-70, 20);
    eq('5 guard: awake', P.gs(), 'awake');
    const from = page.sent.length;
    reply(P, page, 8, true);
    eq('5 awake reply: speaking', P.gs(), 'speaking');
    finish(P, page, 8);
    eq('5 then the window, as before', [P.gs(), gates(page, from)], ['window', ['speaking', 'window']]);
  }
  {   // 6. review: a VAD run begun in sleep (wind over the bar, sherpa engine) sends no orphan vad 0 after the open
    const P = rig();
    const page = await start(P);
    P.run("gate.setEngine('sherpa')");
    P.feed(-10, 30);
    const from = page.sent.length;
    reply(P, page, 5, true);
    P.feed(-70, 150);
    eq('6 no vad edge the server never saw start', page.sent.slice(from).filter(m => m.t === 'vad').length, 0);
    const g6 = page.sent.slice(from).filter(m => m.t === 'gate')[0];
    eq('6 the open is reported with why reply', [g6.s, g6.why], ['speaking', 'reply']);
  }
  {   // 7. review: voice_mode live never starts a paid live session for a reply-opened gate
    const P = rig();
    const page = await start(P);
    P.msg(page, {t: 'hello', epoch: 'r1', cfg: {stt_route: 'server', play_buffer_ms: 0, window_s: 2, voice_mode: 'live', wake: {engine: 'transcript'}}});
    await tick(20);
    const from = page.sent.length;
    reply(P, page, 5, true);
    eq('7 live mode: speaking, no live_start', [P.gs(), page.sent.slice(from).filter(m => m.t === 'live_start').length], ['speaking', 0]);
  }
  {   // 8. review: decided once per turn: UNMUTE while a reply that began muted still plays opens nothing
    const P = rig();
    const page = await start(P);
    P.els.mute.onclick(); P.drain();
    reply(P, page, 6, true);
    const from = page.sent.length;
    P.els.mute.onclick();
    P.feed(-70, 10);
    eq('8 unmute mid-reply: asleep, no gate change, no PCM', [P.gs(), gates(page, from).length, page.sent.slice(from).filter(m => m.binary).length], ['sleep', 0, 0]);
  }
  T.done();
})().catch(T.crash);
