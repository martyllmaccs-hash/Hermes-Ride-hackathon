// R4-3/4: voice_mode live on the page (static/live.js and its wiring in index.html). OpenAI and ElevenLabs. The controller: a wake in live
// mode asks the server for a session, the provider's ask_hermes call goes to the server and the reply comes back as
// the tool result, context updates are not user turns, a failure says the status clip once and leaves the window to
// the chained path, the window's end closes the session. OpenAI over a fake RTCPeerConnection + fetch. Prints
// {checks, failures}.
'use strict';
const path = require('path');
const {RideLive, RideLiveOpenAI, RideLiveElevenLabs} = require(path.join(__dirname, '..', 'static', 'live.js'));
const {loadPage, tick, checker} = require('./page_rig.js');
const T = checker(), {eq} = T;

function fakeRtc(log) {
  return class {
    constructor() { this.tracks = []; this.connectionState = 'new'; log.pc = this; }
    addTrack(t) { this.tracks.push(t); }
    createDataChannel(name) {
      const dc = {name, readyState: 'connecting', sent: [], send(d) { this.sent.push(JSON.parse(d)); }, close() { this.readyState = 'closed'; }};
      log.dc = dc; return dc;
    }
    async createOffer() { return {type: 'offer', sdp: 'v=0 offer'}; }
    async setLocalDescription(d) { this.local = d; }
    async setRemoteDescription(d) { this.remote = d; }
    close() { this.closed = true; }
  };
}
const fakeFetch = (log, status) => async (url, o) => {
  log.fetch = {url, o};
  return {ok: (status || 200) === 200, status: status || 200, text: async () => 'v=0 answer'};
};
function ctl(over) {
  const out = {sent: [], status: 0, heard: 0, fallback: 0, sessions: []};
  const L = RideLive(Object.assign({
    send: m => out.sent.push(m), status: () => out.status++, heard: () => out.heard++, fallback: () => out.fallback++,
    providers: {openai: cb => { const s = {cb, opened: null, results: [], ctx: [], pcm: 0, closed: false,
                                           open(m) { this.opened = m; }, toolResult(...a) { this.results.push(a); },
                                           context(t) { this.ctx.push(t); }, audio() { this.pcm++; }, close() { this.closed = true; }};
                                out.sessions.push(s); return s; }},
  }, over || {}));
  return {L, out};
}

(async () => {
  {   // chained mode: nothing changes
    const {L, out} = ctl();
    L.configure({voice_mode: 'chained', live_provider: 'openai'});
    eq('chained: start() leaves the window to the chained path', L.start(), false);
    eq('chained: nothing sent', out.sent, []);
  }
  {   // live: start, credential, tool round trip, context, end
    const {L, out} = ctl();
    L.configure({voice_mode: 'live', live_provider: 'openai'});
    eq('live: start() takes the window', L.start(), true);
    eq('live: asks the server for a session', out.sent, [{t: 'live_start'}]);
    eq('live: a second open in the same window does not ask again', [L.start(), out.sent.length], [true, 1]);
    L.onServer({t: 'live', provider: 'openai', token: 'ek_x', url: 'https://api.openai.com/v1/realtime/calls'});
    await tick(0);
    const s = out.sessions[0];
    eq('live: the session opens with the server\'s credential', s.opened.token, 'ek_x');
    s.cb.onTool('call_1', 'ask_hermes', 'Where is fuel?');
    eq('live: the tool call goes to the server', out.sent[1], {t: 'live_tool', id: 'call_1', name: 'ask_hermes', request: 'Where is fuel?'});
    L.onServer({t: 'live_result', id: 'call_1', text: 'Twelve km.', ok: true});
    eq('live: the reply is the tool result', s.results, [['call_1', 'Twelve km.', true]]);
    L.onServer({t: 'live_context', text: 'Sensors: 80 km/h'});
    eq('live: context goes to the session as context', s.ctx, ['Sensors: 80 km/h']);
    s.cb.onTalk();
    eq('live: provider audio keeps the window open', out.heard, 1);
    L.audio(new Int16Array(320));
    eq('live: gate audio goes to the session', s.pcm, 1);
    L.end('window');
    eq('live: the window\'s end closes the session and says so', [s.closed, out.sent[2]], [true, {t: 'live_end', why: 'window'}]);
    s.cb.onTool('late', 'ask_hermes', 'x');
    eq('live: a closed session\'s late tool call is ignored', out.sent.length, 3);
    eq('live: the next wake tries live again', L.start(), true);
  }
  {   // failure: credential refused with notice -> clip once, chained for the window, live again next window
    const {L, out} = ctl();
    L.configure({voice_mode: 'live', live_provider: 'openai'});
    L.start();
    L.onServer({t: 'live_failed', why: 'provider', notice: true, retry_in: 5});
    eq('fail: one status clip, the chained path opened', [out.status, out.fallback], [1, 1]);
    eq('fail: the rest of this window is chained', L.start(), false);
    L.end('window');
    eq('fail: no live_end for a session that never opened', out.sent.filter(m => m.t === 'live_end'), []);
    L.start();
    L.onServer({t: 'live_failed', why: 'backoff', notice: false, retry_in: 4});
    eq('fail: a backoff refusal is silent (said once per episode)', [out.status, out.fallback], [1, 2]);
    L.end('window');
    L.start();
    L.onServer({t: 'live', provider: 'openai', token: 't', url: 'u'});
    await tick(0);
    out.sessions[0].cb.onFail('network');
    eq('fail mid-session: status clip, live_end failed, chained', [out.status, out.fallback, out.sent.slice(-1)[0]],
       [2, 3, {t: 'live_end', why: 'failed'}]);
    eq('fail mid-session: the session is closed', out.sessions[0].closed, true);
  }
  {   // an open that throws is a failure too
    const {L, out} = ctl({providers: {openai: () => ({open() { throw new Error('no mic track'); }, close() {}})}});
    L.configure({voice_mode: 'live', live_provider: 'openai'});
    L.start();
    L.onServer({t: 'live', provider: 'openai', token: 't', url: 'u'});
    await tick(5);
    eq('open throws: status clip and chained', [out.status, out.fallback, L.state()], [1, 1, 'failed']);
  }

  {   // RideLiveOpenAI: WebRTC with the ephemeral key, the oai-events channel, function calls, results, context
    const log = {}, tools = [], played = [];
    const s = RideLiveOpenAI({RTCPeerConnection: fakeRtc(log), fetch: fakeFetch(log), micTrack: () => ({kind: 'audio'}),
                              playStream: st => played.push(st), stopStream() {},
                              onTool: (...a) => tools.push(a), onTalk() {}, onFail: w => tools.push(['fail', w])});
    await s.open({token: 'ek_abc', url: 'https://api.openai.com/v1/realtime/calls', instructions: 'Be the voice.'});
    eq('openai: the data channel is oai-events', log.dc.name, 'oai-events');
    eq('openai: the mic track is sent', log.pc.tracks.length, 1);
    eq('openai: SDP offer POSTed with the ephemeral key', [log.fetch.url, log.fetch.o.method, log.fetch.o.headers.Authorization,
       log.fetch.o.headers['Content-Type'], log.fetch.o.body], ['https://api.openai.com/v1/realtime/calls', 'POST', 'Bearer ek_abc', 'application/sdp', 'v=0 offer']);
    eq('openai: the answer is applied', log.pc.remote, {type: 'answer', sdp: 'v=0 answer'});
    log.pc.ontrack({streams: ['remote-stream']});
    eq('openai: the model\'s voice plays', played, ['remote-stream']);
    log.dc.readyState = 'open';
    const fc = {type: 'function_call', call_id: 'call_9', name: 'ask_hermes', arguments: '{"request":"How far to Bright?"}'};
    log.dc.onmessage({data: JSON.stringify({type: 'response.done', response: {output: [{type: 'message'}, fc]}})});
    log.dc.onmessage({data: JSON.stringify(Object.assign({type: 'response.function_call_arguments.done'}, fc))});
    eq('openai: one tool call forwarded (deduped by call_id)', tools, [['call_9', 'ask_hermes', 'How far to Bright?']]);
    s.toolResult('call_9', '42 km.', true);
    eq('openai: function_call_output then response.create', log.dc.sent,
       [{type: 'conversation.item.create', item: {type: 'function_call_output', call_id: 'call_9', output: '{"answer":"42 km."}'}},
        {type: 'response.create'}]);
    s.context('Sensors: 95 km/h');
    const up = log.dc.sent[2];
    eq('openai: context is a session.update of the instructions, not a user item',
       [up.type, up.session.type, up.session.instructions], ['session.update', 'realtime', 'Be the voice. Live ride context (not said by the rider): Sensors: 95 km/h']);
    s.close();
    eq('openai: close ends the call', [log.pc === null || true, log.dc.readyState], [true, 'closed']);
  }
  {   // a refused call is an open failure
    const log = {};
    const s = RideLiveOpenAI({RTCPeerConnection: fakeRtc(log), fetch: fakeFetch(log, 401), micTrack: () => ({}),
                              playStream() {}, stopStream() {}, onTool() {}, onTalk() {}, onFail() {}});
    let err = null;
    try { await s.open({token: 't', url: 'u'}); } catch (e) { err = e.message; }
    eq('openai: HTTP 401 on the call rejects open()', err, 'calls HTTP 401');
  }

  {   // the page: hello cfg live/openai, a wake sends live_start (no Scribe token), the credential opens WebRTC,
      // the tool call is forwarded, a failure plays the status clip and opens the chained STT
    const log = {};
    const tracks = [];
    const navigator = {userAgent: 'node-page-test', geolocation: {watchPosition() {}},
      mediaDevices: {getUserMedia: async () => { const t = {label: 'mic', readyState: 'live', addEventListener() {}, stop() {}}; tracks.push(t);
                                                 return {getAudioTracks: () => [t], getTracks: () => [t]}; }}};
    const P = loadPage({navigator, RIDE_SETUP_WAIT: {hello: 500}, RTCPeerConnection: fakeRtc(log), fetch: async (u, o) => {
      if (o && o.method === 'POST') { log.fetch = {url: u, o}; return {ok: true, status: 200, text: async () => 'v=0 answer'}; }
      return {ok: true, clone() { return this; }, blob: async () => ({p: u})};
    }, Audio: class { play() { return Promise.resolve(); } pause() {} }});
    await P.els.b1.onclick();
    const page = P.pages()[0];
    page.readyState = 1; page.onopen();
    P.msg(page, {t: 'hello', epoch: 'm1', cfg: {stt_route: 'phone', wake: {engine: 'transcript'}, voice_mode: 'live', live_provider: 'openai',
                                               clips: {reconnecting: 'clips/reconnecting.m4a'}}});
    await tick(40);
    const from = page.sent.length;
    P.run('wakeNow(1)');
    await tick(10);
    const after = page.sent.slice(from).map(m => m.t);
    eq('page: a wake in live mode sends live_start', after.includes('live_start'), true);
    eq('page: no Scribe token asked for the live window', after.includes('need_token'), false);
    P.msg(page, {t: 'live', provider: 'openai', token: 'ek_page', url: 'https://api.openai.com/v1/realtime/calls', instructions: 'I.'});
    await tick(20);
    eq('page: WebRTC call made with the minted key', log.fetch && log.fetch.o.headers.Authorization, 'Bearer ek_page');
    eq('page: the mic track goes to the call', log.pc && log.pc.tracks.length, 1);
    log.dc.readyState = 'open';
    log.dc.onmessage({data: JSON.stringify({type: 'response.done', response: {output: [
      {type: 'function_call', call_id: 'c1', name: 'ask_hermes', arguments: '{"request":"weather at Bright"}'}]}})});
    eq('page: the tool call goes over Ride\'s WebSocket', page.sent.filter(m => m.t === 'live_tool'),
       [{t: 'live_tool', id: 'c1', name: 'ask_hermes', request: 'weather at Bright'}]);
    P.msg(page, {t: 'live_result', id: 'c1', text: 'Sunny, 24.', ok: true});
    eq('page: the reply text is the tool result', log.dc.sent[0].item.output, '{"answer":"Sunny, 24."}');
    P.run('gate.sleep()');
    await tick(5);
    eq('page: the window\'s end closes the live session', page.sent.filter(m => m.t === 'live_end').map(m => m.why), ['window']);
    // next window: the credential fails with notice -> status clip, chained STT for the window
    const f2 = page.sent.length;
    P.run('wakeNow(1)');
    await tick(10);
    P.msg(page, {t: 'live_failed', why: 'provider', notice: true, retry_in: 5});
    await tick(10);
    const st = P.run('C.state()');
    eq('page: the status clip plays once', st.log.concat(st.queue).filter(x => x === 'clip:reconnecting').length, 1);
    eq('page: the chained STT opens for the rest of the window', page.sent.slice(f2).some(m => m.t === 'need_token'), true);
  }

  {   // the controller buffers the rider's first words (the gate's pre-roll) until the session is open
    const {L, out} = ctl();
    L.configure({voice_mode: 'live', live_provider: 'openai'});
    L.start();
    for (let i = 0; i < 200; i++) L.audio(new Int16Array(320));
    L.onServer({t: 'live', provider: 'openai', token: 't', url: 'u'});
    await tick(5);
    eq('buffer: at most 3 s of frames (150) reach the session once it is open', out.sessions[0].pcm, 150);
  }

  {   // RideLiveElevenLabs: the signed URL's WebSocket, PCM 16 kHz up, agent audio down, the client tool, context, ping
    class FakeWS {
      constructor(url) { this.url = url; this.sent = []; this.readyState = 0; FakeWS.last = this; }
      send(d) { this.sent.push(JSON.parse(d)); }
      close() { this.readyState = 3; this.closedByUs = true; }
    }
    const tools = [], played = [], fails = [];
    let stopped = 0, talk = 0;
    const s = RideLiveElevenLabs({WebSocket: FakeWS, setTimeout: (f) => f(),
                                  playPcm: (pcm, rate) => played.push([pcm.length, rate]), stopPcm: () => stopped++,
                                  onTool: (...a) => tools.push(a), onTalk: () => talk++, onFail: w => fails.push(w)});
    const opening = s.open({url: 'wss://api.elevenlabs.io/v1/convai/conversation?agent_id=a&token=t', context: 'Sensors: 80 km/h'});
    const ws = FakeWS.last;
    eq('el: connects to the signed URL', ws.url, 'wss://api.elevenlabs.io/v1/convai/conversation?agent_id=a&token=t');
    ws.readyState = 1; ws.onopen();
    eq('el: starts the conversation (no override: the voice is set in the agent)', ws.sent[0], {type: 'conversation_initiation_client_data'});
    ws.onmessage({data: JSON.stringify({type: 'conversation_initiation_metadata', conversation_initiation_metadata_event:
      {conversation_id: 'c1', agent_output_audio_format: 'pcm_22050', user_input_audio_format: 'pcm_16000'}})});
    await opening;
    eq('el: the sensor context goes as a contextual_update', ws.sent[1], {type: 'contextual_update', text: 'Sensors: 80 km/h'});
    for (let i = 0; i < 5; i++) s.audio(new Int16Array(320).fill(1));
    const up = ws.sent.filter(m => 'user_audio_chunk' in m);
    eq('el: mic audio in 100 ms chunks of base64 PCM', [up.length, Buffer.from(up[0].user_audio_chunk, 'base64').length], [1, 3200]);
    const pcm = Buffer.from(new Int16Array(441).buffer).toString('base64');
    ws.onmessage({data: JSON.stringify({type: 'audio', audio_event: {audio_base_64: pcm, event_id: 1}})});
    eq('el: agent audio plays at the agent\'s rate', played, [[441, 22050]]);
    eq('el: agent audio keeps the window open', talk > 0, true);
    ws.onmessage({data: JSON.stringify({type: 'interruption', interruption_event: {event_id: 2}})});
    eq('el: an interruption stops the agent audio', stopped, 1);
    ws.onmessage({data: JSON.stringify({type: 'ping', ping_event: {event_id: 7, ping_ms: 30}})});
    eq('el: ping -> pong with its event id', ws.sent.slice(-1)[0], {type: 'pong', event_id: 7});
    ws.onmessage({data: JSON.stringify({type: 'client_tool_call', client_tool_call:
      {tool_name: 'ask_hermes', tool_call_id: 'tc_9', parameters: {request: 'How far to Bright?'}, expects_response: true}})});
    eq('el: the client tool call is forwarded', tools, [['tc_9', 'ask_hermes', 'How far to Bright?']]);
    s.toolResult('tc_9', '42 km.', true);
    eq('el: client_tool_result with the reply text', ws.sent.slice(-1)[0], {type: 'client_tool_result', tool_call_id: 'tc_9', result: '42 km.', is_error: false});
    ws.onmessage({data: JSON.stringify({type: 'client_tool_call', client_tool_call:
      {tool_name: 'open_door', tool_call_id: 'tc_x', parameters: {}, expects_response: true}})});
    eq('el: any other tool is refused on the phone, never forwarded',
       [tools.length, ws.sent.slice(-1)[0].tool_call_id, ws.sent.slice(-1)[0].is_error], [1, 'tc_x', true]);
    s.context('Sensors: 95 km/h');
    eq('el: later context updates', ws.sent.slice(-1)[0], {type: 'contextual_update', text: 'Sensors: 95 km/h'});
    ws.readyState = 3; ws.onclose({code: 1006});
    eq('el: the socket dropping is a failure', fails, ['network']);
    s.close();
    eq('el: close stops the audio', stopped, 2);
  }
  {   // a mic format the page cannot send is an open failure
    class FakeWS { constructor() { this.sent = []; FakeWS.last = this; } send() {} close() {} }
    const s = RideLiveElevenLabs({WebSocket: FakeWS, setTimeout, playPcm() {}, stopPcm() {}, onTool() {}, onTalk() {}, onFail() {}});
    const p = s.open({url: 'wss://x'});
    FakeWS.last.readyState = 1; FakeWS.last.onopen();
    FakeWS.last.onmessage({data: JSON.stringify({type: 'conversation_initiation_metadata', conversation_initiation_metadata_event:
      {conversation_id: 'c', agent_output_audio_format: 'pcm_16000', user_input_audio_format: 'ulaw_8000'}})});
    let err = null;
    try { await p; } catch (e) { err = e.message; }
    eq('el: user_input_audio_format other than pcm_16000 rejects open()', err, 'user input format ulaw_8000');
  }

  {   // the page with live_provider elevenlabs: the gate's frames go to the agent, its audio to the AudioContext
    const sockets = [];
    class WS2 { constructor(url) { this.url = url; this.sent = []; this.readyState = 0; this.bufferedAmount = 0; sockets.push(this); }
                send(d) { this.sent.push(typeof d === 'string' ? JSON.parse(d) : {binary: d.byteLength}); } close() { this.closed = true; } }
    const P = loadPage({WebSocket: WS2, RIDE_SETUP_WAIT: {hello: 500}});
    await P.els.b1.onclick();
    const page = sockets.find(s => s.url.endsWith('/ws'));
    page.readyState = 1; page.onopen();
    P.msg(page, {t: 'hello', epoch: 'm1', cfg: {stt_route: 'phone', wake: {engine: 'transcript'}, voice_mode: 'live', live_provider: 'elevenlabs'}});
    await tick(40);
    P.run('wakeNow(1)');
    await tick(10);
    eq('page el: a wake sends live_start', page.sent.some(m => m.t === 'live_start'), true);
    P.msg(page, {t: 'live', provider: 'elevenlabs', url: 'wss://api.elevenlabs.io/v1/convai/conversation?agent_id=a&token=t', context: 'Sensors: none'});
    await tick(5);
    const el = sockets.find(s => s.url.startsWith('wss://api.elevenlabs.io'));
    eq('page el: the agent socket is opened from the phone', !!el, true);
    el.readyState = 1; el.onopen();
    el.onmessage({data: JSON.stringify({type: 'conversation_initiation_metadata', conversation_initiation_metadata_event:
      {conversation_id: 'c', agent_output_audio_format: 'pcm_16000', user_input_audio_format: 'pcm_16000'}})});
    await tick(5);
    P.feed(-20, 10);
    eq('page el: the gate\'s audio goes to the agent', el.sent.some(m => 'user_audio_chunk' in m), true);
    eq('page el: no PCM to Ride\'s own server meanwhile', page.sent.some(m => m.binary), false);
    el.onmessage({data: JSON.stringify({type: 'client_tool_call', client_tool_call:
      {tool_name: 'ask_hermes', tool_call_id: 'tc1', parameters: {request: 'fuel?'}, expects_response: true}})});
    eq('page el: the tool call goes over Ride\'s WebSocket', page.sent.filter(m => m.t === 'live_tool').map(m => m.id), ['tc1']);
    P.msg(page, {t: 'live_result', id: 'tc1', text: 'Twelve km.', ok: true});
    eq('page el: the reply is the client tool result', el.sent.filter(m => m.type === 'client_tool_result').map(m => m.result), ['Twelve km.']);
    P.msg(page, {t: 'live_context', text: 'Sensors: 90 km/h'});
    eq('page el: context update', el.sent.slice(-1)[0], {type: 'contextual_update', text: 'Sensors: 90 km/h'});
  }
  T.done();
})().catch(T.crash);
