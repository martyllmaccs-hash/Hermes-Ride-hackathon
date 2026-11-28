// R4-3/4: voice_mode live on the page. The wake word stays here; after a wake the page asks the server for a live
// session ({t:'live_start'}), the server mints the credential (no API key ever reaches the phone) and the page talks
// to the provider directly. The provider's model talks and has ONE tool, ask_hermes(request): each call goes to the
// server over Ride's WebSocket ({t:'live_tool'}), runs as an ordinary Ride turn, and its reply text comes back
// ({t:'live_result'}) as the tool result. Sensor context arrives as {t:'live_context'} and goes to the provider as a
// context update, never as a user turn. Any failure: one status clip (when the server says notice), chained for the
// rest of the conversation window. The window's end closes the session (minutes are only billed while talking).
// Wire details and their sources: docs/live-providers.md.
'use strict';

// io: send(obj) to Ride's WebSocket; providers {name: env => session}; status() plays the status clip once;
// heard() keeps the conversation window open; fallback() opens the chained path for this window; log(text).
// A session: open(cred) -> Promise, toolResult(id, text, ok), context(text), audio(pcm16k) (optional), close().
// It calls env.onTool(id, name, request), env.onTalk() (rider or model audio), env.onFail(why).
function RideLive(io) {
  let mode = 'chained', provider = 'elevenlabs', state = 'off', failed = false, s = null, gen = 0, opened = false;
  let pending = [];                        // the gate's frames (its pre-roll: the rider's first words) until the session is open
  const PENDING_MAX = 150;                 // 3 s of 20 ms frames, the latest kept
  function configure(cfg) {
    mode = cfg && cfg.voice_mode === 'live' ? 'live' : 'chained';
    provider = cfg && cfg.live_provider === 'openai' ? 'openai' : 'elevenlabs';
  }
  const wants = () => mode === 'live' && !failed;
  function start() {                       // the gate opened after a wake: true = live takes this window
    if (!wants() || state !== 'off') return state === 'starting' || state === 'on';
    state = 'starting';
    io.send({t: 'live_start'});
    return true;
  }
  function fail(why, notice) {
    const was = state;
    if (s) { try { s.close(); } catch (e) {} s = null; }
    gen++; opened = false; pending = [];
    failed = true; state = 'failed';
    if (was === 'on') io.send({t: 'live_end', why: 'failed'});
    if (io.log) io.log('live failed: ' + why);
    if (notice) io.status();
    io.fallback();
  }
  function onServer(m) {
    if (m.t === 'live') {
      if (state !== 'starting') return;
      const mk = io.providers && io.providers[m.provider];
      if (!mk) { fail('provider', true); return; }
      const g = ++gen;
      const mine = f => (...a) => { if (g === gen) f(...a); };
      s = mk({
        onTool: mine((id, name, request) => io.send({t: 'live_tool', id: String(id), name, request})),
        onTalk: mine(() => io.heard()),
        onFail: mine(why => fail(why || 'session', true)),
      });
      state = 'on';
      Promise.resolve().then(() => s.open(m)).then(mine(() => {
        opened = true;
        const p = pending; pending = [];
        if (s.audio) for (const f of p) s.audio(f);
      }), mine(e => fail('open: ' + ((e && e.message) || e), true)));
    } else if (m.t === 'live_failed') {
      if (state === 'starting') fail(m.why, !!m.notice);
    } else if (m.t === 'live_result') {
      if (s) s.toolResult(m.id, String(m.text || ''), m.ok !== false);
    } else if (m.t === 'live_context') {
      if (s && typeof m.text === 'string') s.context(m.text);
    }
  }
  function audio(pcm) {
    if (s && opened) { if (s.audio) s.audio(pcm); return; }
    if (state !== 'starting' && state !== 'on') return;
    pending.push(pcm);
    if (pending.length > PENDING_MAX) pending.splice(0, pending.length - PENDING_MAX);
  }
  function end(why) {                      // the window closed (or mute, reset, link loss): back to waiting for a wake
    if (s) { try { s.close(); } catch (e) {} s = null; }
    gen++; opened = false; pending = [];
    if (state === 'on' || state === 'starting') io.send({t: 'live_end', why});
    state = 'off'; failed = false;
  }
  return {configure, start, onServer, audio, end,
          active: () => state === 'starting' || state === 'on', state: () => state, mode: () => mode};
}

const RIDE_OPENAI_EVENTS = 'oai-events';  // VERIFIED (docs/live-providers.md)

// OpenAI realtime over WebRTC with the ephemeral client secret. env: RTCPeerConnection, fetch, micTrack() -> the
// mic's MediaStreamTrack, playStream(stream) (the model's voice), stopStream(), plus the RideLive callbacks.
function RideLiveOpenAI(env) {
  let pc = null, dc = null, closed = false, instructions = null;
  const done = new Set();                  // call ids already forwarded (response.done and the .done event may both come)
  function sendEv(o) { if (dc && dc.readyState === 'open') try { dc.send(JSON.stringify(o)); } catch (e) {} }
  function onEvent(ev) {
    if (!ev || typeof ev.type !== 'string') return;
    if (ev.type === 'input_audio_buffer.speech_started' || ev.type === 'response.created' ||
        ev.type === 'output_audio_buffer.started' || ev.type === 'response.output_audio.delta') env.onTalk();
    const calls = [];
    if (ev.type === 'response.done' && ev.response && Array.isArray(ev.response.output)) {
      for (const it of ev.response.output) if (it && it.type === 'function_call') calls.push(it);
    } else if (ev.type === 'response.function_call_arguments.done') calls.push(ev);       // UNVERIFIED shape
    for (const c of calls) {
      if (!c.call_id || done.has(c.call_id)) continue;
      done.add(c.call_id);
      let args = {};
      try { args = JSON.parse(c.arguments || '{}'); } catch (e) {}
      env.onTool(c.call_id, c.name, typeof args.request === 'string' ? args.request : '');
    }
    if (ev.type === 'error') env.onFail('provider');
  }
  async function open(cred) {
    pc = new env.RTCPeerConnection();
    pc.ontrack = e => { if (!closed) env.playStream(e.streams && e.streams[0]); };
    pc.onconnectionstatechange = () => { if (!closed && (pc.connectionState === 'failed')) env.onFail('network'); };
    const tr = env.micTrack();
    if (!tr) throw new Error('no mic track');
    pc.addTrack(tr);
    dc = pc.createDataChannel(RIDE_OPENAI_EVENTS);
    dc.onmessage = e => { let ev; try { ev = JSON.parse(e.data); } catch (x) { return; } onEvent(ev); };
    dc.onopen = () => { if (instructions) context(instructions.ctx); };
    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    const r = await env.fetch(cred.url, {method: 'POST', body: offer.sdp,
                                         headers: {Authorization: 'Bearer ' + cred.token, 'Content-Type': 'application/sdp'}});
    if (closed) return;
    if (!r.ok) throw new Error('calls HTTP ' + r.status);
    await pc.setRemoteDescription({type: 'answer', sdp: await r.text()});
    instructions = {base: cred.instructions || null, ctx: null};
  }
  function toolResult(id, text, ok) {
    sendEv({type: 'conversation.item.create',
            item: {type: 'function_call_output', call_id: id, output: JSON.stringify(ok ? {answer: text} : {error: text})}});
    sendEv({type: 'response.create'});
  }
  function context(text) {                 // session.update with the instructions + the latest sensor line (VERIFIED)
    if (!instructions) return;
    instructions.ctx = text;
    if (!instructions.base) return;        // the server sends the full instructions with the credential
    sendEv({type: 'session.update', session: {type: 'realtime',
            instructions: instructions.base + (text ? ' Live ride context (not said by the rider): ' + text : '')}});
  }
  function close() {
    closed = true;
    try { if (dc) dc.close(); } catch (e) {}
    try { if (pc) pc.close(); } catch (e) {}
    try { env.stopStream(); } catch (e) {}
    dc = pc = null;
  }
  return {open, toolResult, context, close, onEvent};
}

// ElevenLabs Agents over the signed URL's WebSocket. The agent's own LLM talks; ask_hermes is a CLIENT tool, called
// here on the phone. env: WebSocket, setTimeout, playPcm(Int16Array, rate) (the agent's voice through the page's
// AudioContext), stopPcm() (barge-in, close), plus the RideLive callbacks. The voice is set in the agent (an override
// would need the agent's override setting; docs/elevenlabs-agent-setup.md). Mic: the gate's 16 kHz frames, 100 ms
// per user_audio_chunk.
function rideB64(bytes) {
  let bin = '';
  for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  return btoa(bin);
}
function rideUnB64(b64) {
  const bin = atob(b64), out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}
function RideLiveElevenLabs(env) {
  let ws = null, closed = false, rate = 16000, up = [], upN = 0;
  const UP_SAMPLES = 1600;                 // 100 ms at 16 kHz
  function sendJ(o) { if (ws && ws.readyState === 1) try { ws.send(JSON.stringify(o)); } catch (e) {} }
  function open(cred) {
    return new Promise((resolve, reject) => {
      let ready = false;
      ws = new env.WebSocket(cred.url);
      ws.onopen = () => sendJ({type: 'conversation_initiation_client_data'});
      ws.onerror = () => {};
      ws.onclose = () => {
        if (closed) return;
        if (!ready) reject(new Error('socket closed before the conversation started'));
        else env.onFail('network');
      };
      ws.onmessage = e => {
        let m; try { m = JSON.parse(e.data); } catch (x) { return; }
        if (!m || typeof m.type !== 'string') return;
        if (m.type === 'conversation_initiation_metadata') {
          const md = m.conversation_initiation_metadata_event || {};
          if (md.user_input_audio_format && md.user_input_audio_format !== 'pcm_16000') {
            reject(new Error('user input format ' + md.user_input_audio_format)); return;
          }
          const r = /^pcm_(\d+)$/.exec(md.agent_output_audio_format || 'pcm_16000');
          if (!r) { reject(new Error('agent output format ' + md.agent_output_audio_format)); return; }
          rate = +r[1]; ready = true;
          if (cred.context) sendJ({type: 'contextual_update', text: cred.context});
          resolve();
        } else if (m.type === 'audio') {
          const a = m.audio_event || {};
          if (typeof a.audio_base_64 === 'string' && a.audio_base_64) {
            const b = rideUnB64(a.audio_base_64);
            env.playPcm(new Int16Array(b.buffer, b.byteOffset, b.byteLength >> 1), rate);
            env.onTalk();
          }
        } else if (m.type === 'interruption') {
          env.stopPcm();
        } else if (m.type === 'ping') {
          const p = m.ping_event || {};
          (env.setTimeout || setTimeout)(() => sendJ({type: 'pong', event_id: p.event_id}), Math.min(1000, p.ping_ms || 0));
        } else if (m.type === 'user_transcript' || m.type === 'agent_response') {
          env.onTalk();
        } else if (m.type === 'client_tool_call') {
          const c = m.client_tool_call || {};
          if (!c.tool_call_id) return;
          const req = c.parameters && typeof c.parameters.request === 'string' ? c.parameters.request : '';
          if (c.tool_name === 'ask_hermes' && req) env.onTool(c.tool_call_id, 'ask_hermes', req);
          else sendJ({type: 'client_tool_result', tool_call_id: c.tool_call_id, result: 'Only ask_hermes(request) exists.', is_error: true});
        }
      };
    });
  }
  function audio(pcm) {                    // Int16Array of 16 kHz samples
    up.push(pcm); upN += pcm.length;
    if (upN < UP_SAMPLES) return;
    const all = new Int16Array(upN);
    let off = 0; for (const x of up) { all.set(x, off); off += x.length; }
    up = []; upN = 0;
    sendJ({user_audio_chunk: rideB64(new Uint8Array(all.buffer))});
  }
  function toolResult(id, text, ok) { sendJ({type: 'client_tool_result', tool_call_id: id, result: text, is_error: !ok}); }
  function context(text) { sendJ({type: 'contextual_update', text}); }
  function close() {
    closed = true;
    try { if (ws) ws.close(); } catch (e) {}
    try { env.stopPcm(); } catch (e) {}
    ws = null;
  }
  return {open, audio, toolResult, context, close};
}

if (typeof module === 'object' && module.exports) module.exports = {RideLive, RideLiveOpenAI, RideLiveElevenLabs, RIDE_OPENAI_EVENTS};
