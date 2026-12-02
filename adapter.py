"""hermes-ride gateway adapter: the phone on the motorcycle is a chat on platform ``ride``.

What Hermes does (not re-implemented here): the agent session, history, memory, tools, user authorization,
approvals and clarify bookkeeping, the system-prompt ``platform_hint``, and — engine ``hermes`` — streaming
TTS (LLM deltas -> sentence chunks -> the configured TTS provider -> PCM to ``write_streaming_tts``).

What this adapter adds: the phone page + WebSocket behind an access key, always-on Scribe v2 realtime STT
with road-noise filtering and barge-in, one turn at a time with queued utterances joined, the live sensor
context line, audio delivery to the phone, spoken approval/clarify notices, and direct ElevenLabs TTS when
Hermes's own TTS can't stream here (engine ``direct``).
"""
from __future__ import annotations

import asyncio
import collections
import dataclasses
import html
import importlib.util
import json
import logging
import mimetypes
import os
import re
import threading
import time
import uuid
import weakref
from typing import Any, Optional

from gateway.config import Platform
from gateway.platform_registry import PlatformEntry
from gateway.platforms._shared import coerce_port, extra_or_secret, get_scoped_secret
from gateway.platforms.base import (AudioFormat, BasePlatformAdapter, ExecApprovalPrompt, SendResult,
                                    StreamingTTSHandle, cache_audio_from_bytes_async)
from gateway.platforms.event import MessageEvent, MessageType, ProcessingOutcome

from . import ride_logic as rl
from .ride_core import RideServer, floor_margin, redact

log = logging.getLogger('hermes_ride')

PLUGIN_NAME = 'hermes-ride'
PLATFORM = 'ride'
_TRUTHY = {'1', 'true', 'yes', 'on'}
_AUDIO_MIME = {'.mp3': 'audio/mpeg', '.wav': 'audio/wav', '.m4a': 'audio/mp4', '.aac': 'audio/aac',
               '.ogg': 'audio/ogg', '.opus': 'audio/ogg', '.flac': 'audio/flac'}
_MAX_VOICE_FILE = 8 << 20
# R3-1 / AUD-R3-04: Hermes's background-review / memory summary ("\U0001f4be Self-improvement review: ...", locale key
# display.review.summary_callback; "\U0001f4be Memory updated") reaches send() as an interim send: metadata
# {"_interim_send": True}, the same as the model's own interim lines (spoken). Only public send metadata is read here:
# an interim send whose text starts with the review glyph is the review (not spoken); anything else is spoken. A core
# metadata tag for review sends would make this exact (proposed upstream); until then a review line without the glyph
# is spoken.
_REVIEW_LINE = re.compile('^\\s*\U0001f4be')


# 0.4.1 (catalog rule 9): which cron jobs may speak in the helmet, without reading Hermes's private job store. Cron
# delivery metadata carries only ``job_id``, and Hermes has no cron plugin hook, so Ride learns its jobs where they
# are made: the public ``post_tool_call`` hook on the agent's cron tool (``cronjob_manage``; ``cronjob`` before it was
# renamed) carries the call's args and its JSON result. A job is Ride's when its ``deliver`` names ``ride`` /
# ``ride:<chat>``, or is ``origin`` and it was created in a Ride session (a reminder set on the bike). Its id is kept
# in plugin-data/hermes-ride/cron_ride_jobs.json; a job the agent removes or repoints away from Ride is forgotten.
# Edits made outside an agent tool call (the ``hermes cron`` CLI, a UI, jobs.json by hand) are not seen: a known job
# repointed there keeps speaking until the agent touches it again (0.4.0 re-read the job at delivery).
# Unknown ids are silent: jobs made before 0.4.1, or outside an agent turn (the ``hermes cron`` CLI), stay quiet
# in the helmet until the agent creates them again or sets their deliver to include ``ride``.
_CRON_TOOLS = ('cronjob_manage', 'cronjob')   # Hermes maps the legacy 'cronjob' alias before the hook; kept as insurance
_CRON_FILE = 'cron_ride_jobs.json'
_CRON_MAX = 500
_CRON_LOCK = threading.Lock()   # threads in this process; fcntl.flock on a sidecar file covers other processes


def _cron_store_path():
    from plugins.plugin_storage import plugin_data_dir      # follows the active profile on every call
    return plugin_data_dir(PLUGIN_NAME) / _CRON_FILE


def _cron_parse(f) -> list:
    jobs = (json.load(f) or {}).get('jobs')
    return [str(j) for j in jobs if isinstance(j, (str, int)) and not isinstance(j, bool)] \
        if isinstance(jobs, list) else []


def _cron_ids() -> list:
    """The known Ride job ids; anything unreadable reads as none (silent), never an exception into a delivery."""
    try:
        with open(_cron_store_path(), encoding='utf-8') as f:
            return _cron_parse(f)
    except Exception:
        return []


def _cron_remember(job_id: str, keep: bool) -> None:
    job_id = str(job_id or '').strip()[:128]
    if not job_id:
        return
    try:
        import fcntl, tempfile
        path = _cron_store_path()
        with _CRON_LOCK, open(path.with_name(path.name + '.lock'), 'a') as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            try:
                with open(path, encoding='utf-8') as f:
                    ids = _cron_parse(f)
            except FileNotFoundError:
                ids = []
            # any other read error raises: never overwrite a list we could not read
            if (job_id in ids) == keep:
                return      # no change, no write, no log
            ids = [j for j in ids if j != job_id] + ([job_id] if keep else [])
            fd, tmp = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=str(path.parent))
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as f:
                    json.dump({'jobs': ids[-_CRON_MAX:]}, f)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, path)
            except BaseException:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
    except Exception as e:
        log.warning('ride: cron job list not saved: %s', redact(repr(e))[:160])
        return
    log.info('ride: cron job %s %s', job_id[:12], 'may speak in the helmet' if keep else 'stays silent here')


def _cron_meant_for_ride(job_id) -> bool:
    """True when the job is known to be Ride's (learned when the agent created or updated it). Unknown = silent."""
    return bool(job_id) and str(job_id) in _cron_ids()


def _cron_targets(deliver) -> tuple:
    """(names Ride, includes origin) for a job's deliver string."""
    targets = [x.strip().lower() for x in str(deliver or '').split(',') if x.strip()]
    return any(x == 'ride' or x.startswith('ride:') for x in targets), 'origin' in targets


def learn_cron_job(tool_name, args, result, from_ride: bool) -> None:
    """The ``post_tool_call`` side of the cron filter: remember or forget a job id from the cron tool's own result
    (create / update / remove). Anything else, a failed call or an unreadable result, changes nothing."""
    if str(tool_name or '') not in _CRON_TOOLS or not isinstance(args, dict):
        return
    action = str(args.get('action') or '').strip().lower()
    if action not in ('create', 'update', 'remove'):
        return
    try:
        res = json.loads(result) if isinstance(result, (str, bytes)) else result
    except ValueError:
        return
    if not isinstance(res, dict) or res.get('success') is not True:
        return
    job = res.get('job') if isinstance(res.get('job'), dict) else {}
    if action == 'remove':
        gone = res.get('removed_job') if isinstance(res.get('removed_job'), dict) else {}
        _cron_remember(gone.get('id'), False)
        return
    job_id = res.get('job_id') or job.get('job_id')
    if not job_id:
        return
    named, origin = _cron_targets(job.get('deliver', res.get('deliver')))
    if action == 'create':
        _cron_remember(job_id, named or (origin and from_ride))
    elif named:
        _cron_remember(job_id, True)
    elif not origin:   # update away from Ride; an origin job keeps whatever was learned when it was made
        _cron_remember(job_id, False)


def _notice_kind(metadata: Optional[dict], content: str) -> Optional[str]:
    """'review' for the background review, 'cron' for a scheduled job's delivery not meant for Ride, else None
    (spoken)."""
    job_id = (metadata or {}).get('job_id')
    if job_id and not _cron_meant_for_ride(job_id):
        # R7: a cron job fanned out here (deliver 'all' reaches every connected platform, the helmet included; the
        # rider's 30 Nov ride heard an hourly odds table read out). Never spoken; the other targets still get it.
        # A job the rider set up from Ride (deliver origin) or one aimed at Ride is spoken as before.
        return 'cron'
    if (metadata or {}).get('_interim_send') and _REVIEW_LINE.match(content or ''):
        return 'review'
    return None


def rider_tz(minutes_east):
    """0.4.1: the phone's UTC offset (minutes east of UTC, sent in its hello) as a tzinfo; None when absent or not a
    real offset (whole minutes, -14 h to +14 h)."""
    import datetime
    if isinstance(minutes_east, bool) or not isinstance(minutes_east, int) or not -840 <= minutes_east <= 840:
        return None
    return datetime.timezone(datetime.timedelta(minutes=minutes_east))


def ride_session_title(when=None, tz=None) -> str:
    """R7: the uniform title of a new Ride session, Ride-YYYY-MM-DD-HHMM. 0.4.1: in the rider's local time from the
    phone's clock (``tz``, see ``rider_tz``); the host's clock when the phone sent none (a container is often UTC).
    Sorts by date in any session list."""
    import datetime
    when = when or datetime.datetime.now(datetime.timezone.utc)
    local = when.astimezone(tz) if tz is not None else when.astimezone()
    return local.strftime('Ride-%Y-%m-%d-%H%M')


def _secret(name: str) -> Optional[str]:
    """Credential read through Hermes's profile-scoped secrets (``external_fallback`` covers reads from the
    adapter's own background tasks, outside any turn)."""
    v = get_scoped_secret(name, None, external_fallback=True)
    v = str(v).strip() if v is not None else ''
    return rl.remember_secret(v) or None           # R6: known to redact() from now on


def _hermes_config() -> dict:
    try:
        from hermes_cli.config import load_config
        return load_config() or {}
    except Exception:
        return {}


def resolve_engine(setting: Optional[str], tts_cfg: dict) -> str:
    """``auto`` -> ``hermes`` when Hermes's TTS is ElevenLabs and its SDK is importable (so the gateway's
    streaming-TTS consumer can actually produce audio), else ``direct``."""
    s = str(setting or 'auto').strip().lower()
    if s in ('hermes', 'direct'):
        return s
    provider = str((tts_cfg or {}).get('provider') or '').strip().lower()
    if provider == 'elevenlabs' and importlib.util.find_spec('elevenlabs') is not None:
        return 'hermes'
    return 'direct'


def _whistle_defaults(hermes_cfg: dict):
    """(python, weights) for stt_engine whistle from Hermes's own `stt.providers.whistle.command` when it exists:
    the first token if it is a file, and whistle.cact next to the command's script. Else ('python3', '')."""
    try:
        from .ride_whistle import hermes_whistle_paths
    except ImportError:
        from ride_whistle import hermes_whistle_paths
    py, weights = hermes_whistle_paths(hermes_cfg)
    return py or 'python3', weights


VOICE_MODES = ('chained', 'live')             # R4: chained = today's pipeline (and live's fallback)
LIVE_PROVIDERS = ('elevenlabs', 'openai')     # R4: Gemini is for the next revision


def _choice(value, known, key) -> str:
    """A setting from a fixed list: lower-cased; anything else is the first (the default), with a warning."""
    v = str(value if value is not None else '').strip().lower()
    if v in known:
        return v
    if v:
        log.warning('ride: %s %r is not known (%s): using %s', key, v[:40], ', '.join(known), known[0])
    return known[0]


def core_config(extra: dict, hermes_cfg: dict) -> dict:
    """Plugin settings: env (profile-scoped) -> ``platforms.ride.extra`` in config.yaml -> defaults; voice
    defaults follow Hermes's own ``tts.elevenlabs`` settings."""
    el = ((hermes_cfg.get('tts') or {}).get('elevenlabs') or {})

    def get(key, env, default=''):
        return extra_or_secret(extra, key, env, default)

    def num(key, env, default):
        try:
            return float(get(key, env, default))
        except (TypeError, ValueError):
            return default

    whisper_py, whisper_weights = _whistle_defaults(hermes_cfg)     # round 3 (B2): Whistle on this host
    mic_db = num('mic_base_db', 'RIDE_MIC_BASE_DB', -38.0)   # Fix E: the gate's loud threshold at standstill (dB)
    wake_th = num('wake_threshold', 'RIDE_WAKE_THRESHOLD', 0.25)   # R6: the spotter's threshold (lower = easier)
    floor_db = num('vad_floor_db', 'RIDE_VAD_FLOOR_DB', 0.0)   # R8: adaptive VAD margin over the noise floor, 0 = off
    play_buf = num('play_buffer_ms', 'RIDE_PLAY_BUFFER_MS', 250)
    play_buf = int(max(0.0, min(1000.0, play_buf))) if play_buf == play_buf else 250   # NaN -> the default
    orb_motion = num('orb_motion', 'RIDE_ORB_MOTION', 1.0)   # P4: how much the orb moves with the bike
    orb_motion = max(0.0, min(2.0, orb_motion)) if orb_motion == orb_motion else 1.0   # NaN -> the default
    cfg = {
        'host': str(get('host', 'RIDE_HOST', '127.0.0.1')),
        'port': coerce_port(get('port', 'RIDE_PORT', 8790), 8790),
        'rider_name': str(get('rider_name', 'RIDE_RIDER_NAME', 'the rider')),
        'end_of_turn_silence_s': max(0.5, min(5.0, num('end_of_turn_s', 'RIDE_END_OF_TURN_S', 1.2))),
        'stt_language': str(get('language', 'RIDE_LANGUAGE', 'en')),   # English locked by default
        'languages': str(get('languages', 'RIDE_LANGUAGES', 'en')),
        'keyterms': str(get('keyterms', 'RIDE_KEYTERMS', '')),
        'stt_route': 'server' if str(get('stt_route', 'RIDE_STT_ROUTE', 'phone')).strip().lower() == 'server'
                     else 'phone',
        # round 3 (B2): which engine transcribes a finished phrase on the server route. Unknown names are read by
        # RideCore as scribe with a logged warning (adapter here: scribe unless it is exactly whistle).
        # R4-1: hermes = the finished phrase goes to the gateway as a VOICE clip, transcribed by Hermes's own stt provider
        'stt_engine': str(get('stt_engine', 'RIDE_STT_ENGINE', 'scribe')).strip().lower() or 'scribe',
        'voice_mode': _choice(get('voice_mode', 'RIDE_VOICE_MODE', 'chained'), VOICE_MODES, 'voice_mode'),
        'live_provider': _choice(get('live_provider', 'RIDE_LIVE_PROVIDER', 'elevenlabs'), LIVE_PROVIDERS,
                                 'live_provider'),
        'live_model': str(get('live_model', 'RIDE_LIVE_MODEL', '')).strip()[:64],   # R4-3: '' = gpt-realtime
        'elevenlabs_agent_id': str(get('elevenlabs_agent_id', 'RIDE_ELEVENLABS_AGENT_ID', '')).strip()[:64],   # R4-4
        'stt_fallback': 'none' if str(get('stt_fallback', 'RIDE_STT_FALLBACK', 'scribe')).strip().lower() == 'none'
                        else 'scribe',
        'whistle_python': str(get('whistle_python', 'RIDE_WHISTLE_PYTHON', whisper_py)) or 'python3',
        'whistle_weights': str(get('whistle_weights', 'RIDE_WHISTLE_WEIGHTS', whisper_weights)),
        'whistle_language': '',          # filled below from stt_language (or the setting when it is not empty)
        'whistle_end_s': max(0.3, min(3.0, num('whistle_end_s', 'RIDE_WHISTLE_END_S', 0.9))),
        'min_phrase_s': max(0.0, min(10.0, num('min_phrase_s', 'RIDE_MIN_PHRASE_S', 0.0))),
        'sleep_keep_s': max(0.0, min(10.0, num('sleep_keep_s', 'RIDE_SLEEP_KEEP_S', 2.5))),
        'hermes_phrase_cap_s': max(10.0, min(300.0, num('hermes_phrase_cap_s', 'RIDE_HERMES_PHRASE_CAP_S', 60.0))),
        'keep_audio_mb': max(0.0, num('keep_audio_mb', 'RIDE_KEEP_AUDIO_MB', 200)),
        'whistle_timeout_s': max(1.0, min(120.0, num('whistle_timeout_s', 'RIDE_WHISTLE_TIMEOUT_S', 20.0))),
        'window_s': max(0.0, min(300.0, num('window_s', 'RIDE_WINDOW_S', 15))),
        'vad_hangover_ms': max(0, min(5000, int(num('vad_hangover_ms', 'RIDE_VAD_HANGOVER_MS', 2000)))),
        'vad_base_db': max(-70.0, min(-5.0, mic_db if mic_db == mic_db else -38.0)),   # NaN -> the default
        'wake_threshold': round(max(0.05, min(0.9, wake_th if wake_th == wake_th else 0.25)), 3),
        'vad_floor_db': floor_margin(floor_db),   # R8: 0..20, NaN and anything under 3 dB = 0 (off)
        'wake_engine': 'transcript' if str(get('wake_engine', 'RIDE_WAKE_ENGINE', 'sherpa')).strip().lower()
                       == 'transcript' else 'sherpa',
        'cue_dir': str(get('cue_dir', 'RIDE_CUE_DIR', '')) or None,
        'cue_gain': max(0.0, min(1.0, num('cue_gain', 'RIDE_CUE_GAIN', 0.5))),   # R3-2: cues/clips, not the voice
        'tone_first_s': max(0.0, min(30.0, num('tone_first_s', 'RIDE_TONE_FIRST_S', 1.2))),   # WP2: doo-doo lead-in
        'double_tap_ms': int(max(150.0, min(1000.0, num('double_tap_ms', 'RIDE_DOUBLE_TAP_MS', 350)))),   # WP4: mute
        'play_buffer_ms': play_buf,   # the phone holds the first reply segment this long (ms, 0 = off)
        'orb_design': str(get('orb_design', 'RIDE_ORB_DESIGN', 'simple')).strip().lower() or 'simple',   # WP5
        'orb_motion': orb_motion,     # P4: gain of the orb's motion physics on the phone (0 = off, 1, up to 2)
        'wake_word': rl.wake_word(get('wake_word', 'RIDE_WAKE_WORD', rl.DEFAULT_WAKE_WORD))['key'],   # Hermes-Ride
        'show_word': str(get('show_word', 'RIDE_SHOW_WORD', '')).strip().lower() in _TRUTHY,   # WP5: debug word
        # at a reset, the agent first posts a short "Ride summary available?" yes/no card in the old session (default on)
        'summary_prompt': str(get('summary_prompt', 'RIDE_SUMMARY_PROMPT', 'true')).strip().lower() in _TRUTHY,
        # a local reverse proxy (tailscale serve) is in front: the lockout counts its X-Forwarded-For client
        'trusted_proxy': str(get('trusted_proxy', 'RIDE_TRUSTED_PROXY', 'false')).strip().lower() in _TRUTHY,
        'price_stt_per_hour': max(0.0, num('price_stt_per_hour', 'RIDE_PRICE_STT_PER_HOUR', 0.39)),
        'price_tts_per_1k_chars': max(0.0, num('price_tts_per_1k_chars', 'RIDE_PRICE_TTS_PER_1K', 0.04)),
        'voice_id': str(get('voice_id', 'RIDE_VOICE_ID', el.get('voice_id') or 'JBFqnCBsd6RMkjVDRZzb')),
        'tts_model_id': str(get('tts_model', 'RIDE_TTS_MODEL',
                                el.get('streaming_model_id') or 'eleven_flash_v2_5')),
    }
    if str(get('language', 'RIDE_LANGUAGE', 'en')).strip().lower() in ('', 'auto'):
        cfg['stt_language'] = ''
    cfg['whistle_language'] = str(get('whistle_language', 'RIDE_WHISTLE_LANGUAGE', cfg['stt_language'] or 'en'))
    cfg['echo_transcripts'] = stt_echo_on(hermes_cfg)
    return cfg


def stt_echo_on(hermes_cfg: dict) -> bool:
    """R5: the gateway's transcript echo setting as the gateway reads it (``stt_echo_transcripts``, else
    ``stt.echo_transcripts``; on by default). With it off Ride can not tell an empty clip from a good one."""
    v = hermes_cfg.get('stt_echo_transcripts')
    if v is None:
        v = (hermes_cfg.get('stt') or {}).get('echo_transcripts') if isinstance(hermes_cfg.get('stt'), dict) else None
    if v is None:
        return True
    if isinstance(v, str):
        return v.strip().lower() not in ('0', 'false', 'no', 'off', '')
    return bool(v)



def ride_character_tool_path() -> str:
    """The installed plugin's own tools/ride_character.py: the Yes prompt tells the agent to run this path."""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), 'tools', 'ride_character.py')


def summary_yes_prompt(logs, poster_path=None) -> str:
    """The prompt the card's Yes button sends into the old Ride session (the agent there has the ride's
    conversation). No HTML poster any more: the agent answers in chat with the ride's character against the rider's
    own baseline, the ride as a story, and Ideas / Fix / Maintain from this conversation (listed only)."""
    tool = ride_character_tool_path()
    if logs:
        data = ("This session's ride log(s), 1 Hz JSON lines (t epoch ms, spd km/h, lon_g G with negative = "
                "braking, lean deg, d_m m, acc m, cal, ev): " + ', '.join(logs) + '. Next to each, a '
                '.hz30.jsonl file may hold the whole ride\'s motion at 60 Hz (30 Hz in older rides; the tool reads it).')
        char = ("Run this command first and use its JSON (label, why, vs, baseline_rides, caveats, features):\n"
                f"    python3 {tool} " + ' '.join(logs) + " --rides-dir " + os.path.dirname(logs[0]) + " --json\n"
                "Several logs given together are one ride; the baseline is the rider's other rides there.")
    else:
        data = 'There is no telemetry for this session.'
        char = 'Skip the ride-character part: there is no ride log for this session.'
    return ('Yes, make the Ride Summary for this ride. ' + data + '\n' + char + '\n'
            'Then answer IN CHAT, in three parts, as plain text: no map, no stats table, no page to open:\n'
            "1. **Ride character**: the label and what it means, in plain words against the rider's own baseline. "
            'Keep the numbers in the background (no table); say the caveats the tool reports, and say plainly when '
            'there is not enough history yet. If the JSON has "braking" (not null), add a few plain sentences on the '
            'braking from its notes_braking, notes_corners, vs_usual and worst events, as the shape of the braking '
            "curve against the rider's own rides. First the whole ride, every stop and slow-down, straight or "
            'leaned: whether they set up the brakes gently before the main braking (an abrupt initial application '
            'is a grab) '
            'and let them off gradually at the end (an abrupt release; at lean, a "pogo", it unsettles the bike '
            'most). Then the corners (the trail braking): whether the braking eased as the lean built (the safer '
            'pattern), how they picked up the throttle out of the corner, and any coast at lean. Hard braking, even '
            'leaned in, and hard acceleration are never faults: abruptness is. Quote no raw numbers unless asked; if '
            '"braking" is null, say in one line that it was not assessed for this ride.\n'
            '2. **The ride**: a short story of this ride from this conversation and the log (where it went, what was '
            'talked about, memorable moments), a few sentences.\n'
            "3. **Ideas / Fix / Maintain**: three short lists from this ride's conversation: new things to try, "
            "bugs and problems raised, and things that work and must keep working. Every item quotes the rider's "
            'own words or says when it was said, so it can be checked. List them only: write nothing to any file.\n'
            'If there is no telemetry, do parts 2 and 3 only. Private to this session: the rider only.')


def summary_widget_html(yes_prompt: str, no_prompt: str) -> str:
    """P3: two big buttons for Hermes Desktop's inline preview; the frame supplies theme vars and font."""
    y, n = html.escape(yes_prompt, quote=True), html.escape(no_prompt, quote=True)
    return f"""<!doctype html><meta charset="utf-8">
<style>
.rs{{display:flex;gap:12px;padding:4px 0}}
.rs button{{font:inherit;font-size:16px;font-weight:600;padding:12px 28px;border-radius:12px;cursor:pointer;
  border:1px solid var(--border);background:var(--card);color:var(--foreground)}}
.rs button.y{{background:var(--accent);color:var(--card);border-color:var(--accent)}}
.rs button:disabled{{opacity:.4;cursor:default}}
</style>
<div class="rs">
  <button class="y" data-hermes-send="{y}">Yes, make the summary</button>
  <button data-hermes-send="{n}">No</button>
</div>
<script>
document.querySelectorAll('.rs button').forEach(b => b.addEventListener('click', () =>
  document.querySelectorAll('.rs button').forEach(x => x.disabled = true)));
</script>
"""


def summary_card(widget_path: str, logs) -> str:
    """The short card the agent posts as the old session's last reply at a reset: a question, the Yes / No widget for
    Hermes Desktop, and the ride log paths so a typed "yes" works too. Nothing is summarised unless the rider says yes."""
    return '\n'.join(['**Ride summary available.** Want it?', '', f'::preview{{file="{widget_path}"}}', '',
                      'Or reply **yes** / **no**. Ride log: ' + (', '.join(f'`{p}`' for p in logs) if logs
                                                                else 'none (no telemetry this session).')])


def summary_card_request(card: str) -> str:
    """The ordinary inbound message that asks the agent to post the card. Public path only: the card becomes the
    agent's own reply, so the gateway stores it in the session like any turn (no write into a session from outside)."""
    return ('[Ride] The rider held the reset bar: this ride session is closing now. Reply with exactly the message '
            'between the two lines below, unchanged, and nothing else. Use no tools.\n-----\n' + card + '\n-----')


class RideAdapter(BasePlatformAdapter):
    """One phone page = one chat (``RIDE_CHAT_ID``), one user (``RIDE_USER_ID``)."""

    def __init__(self, config, **kwargs):
        super().__init__(config=config, platform=Platform(PLATFORM))
        self._extra = dict(getattr(config, 'extra', None) or {})
        self.chat_id = str(extra_or_secret(self._extra, 'chat_id', 'RIDE_CHAT_ID', 'ride'))
        self.user_id = str(extra_or_secret(self._extra, 'user_id', 'RIDE_USER_ID', 'rider'))
        self._engine_setting = extra_or_secret(self._extra, 'tts_engine', 'RIDE_TTS_ENGINE', 'auto')
        self.engine = 'direct'
        self.server: Optional[RideServer] = None
        self._event_turns: dict[str, Any] = {}     # gateway event id -> core Turn
        self._streams: dict[int, Any] = {}         # id(StreamingTTSHandle) -> core PCM stream
        self._seq = 0
        self._boot = uuid.uuid4().hex[:6]
        self._cron_quiet_until = 0.0              # R7: a silenced cron's audio attachment arrives right after its text
        self._title_ids: collections.deque = collections.deque(maxlen=8)   # R7: the phone reset's own /title
        self._reset_ids: collections.deque = collections.deque(maxlen=8)   # message ids of the phone's own /new
        self._reset_waiting: Optional[asyncio.Future] = None   # set by the on_session_reset hook for the Ride lane
        # /new may spend up to 30 s on agent cleanup. Worst case 5 (idle) + 15 (card) + 5 (idle) + 32 (/new) = 57 s,
        # inside the core's reset_timeout_s (60 s), so the page never hears 'timeout' for a reset that then completes.
        self._reset_wait_s = 32.0
        self._card_ids: collections.deque = collections.deque(maxlen=8)    # message ids of the summary-card requests
        self._card_waiting: Optional[asyncio.Future] = None   # set by on_processing_complete for the card turn
        self._card_wait_s = 15.0
        self._quiet = False                        # the card turn is running: nothing of it reaches the rider's ears
        self._summary_prompt = True
        self._summary_dir: Optional[str] = None
        self._bg_tasks: set = set()
        _ADAPTERS.add(self)

    @property
    def core(self):
        return self.server.core if self.server is not None else None

    # ------------------------------------------------------------ lifecycle
    async def connect(self, *, is_reconnect: bool = False) -> bool:
        key = _secret('RIDE_ACCESS_KEY')
        if not key or len(key) < 16:
            self._set_fatal_error('ride_access_key', 'RIDE_ACCESS_KEY is missing or shorter than 16 characters',
                                  retryable=False)
            return False
        if not _secret('ELEVENLABS_API_KEY'):
            self._set_fatal_error('ride_elevenlabs_key', 'ELEVENLABS_API_KEY is not available (speech-to-text)',
                                  retryable=False)
            return False
        hermes_cfg = _hermes_config()
        cfg = core_config(self._extra, hermes_cfg)
        self.engine = resolve_engine(self._engine_setting, hermes_cfg.get('tts') or {})
        self._summary_prompt = cfg['summary_prompt']
        cfg['tts_engine'] = self.engine
        try:
            from plugins.plugin_storage import plugin_data_dir
            cfg['log_dir'] = str(plugin_data_dir(PLUGIN_NAME) / 'logs')
            cfg['ride_dir'] = str(plugin_data_dir(PLUGIN_NAME) / 'rides')
            self._summary_dir = str(plugin_data_dir(PLUGIN_NAME) / 'summaries')   # the card's Yes / No widgets
        except Exception as e:
            log.warning('ride: no plugin data dir, turn log off: %s', e)
        self.server = RideServer(cfg, self._submit, _secret, key, reset=self._reset_lane)
        try:
            port = await self.server.start()
        except OSError as e:
            self.server = None
            self._set_fatal_error('ride_bind', f"can't listen on {cfg['host']}:{cfg['port']}: {e}", retryable=True)
            return False
        log.info('ride: phone page on http://%s:%s (tts engine %s, voice %s)', cfg['host'], port, self.engine,
                 cfg['voice_id'])
        self._mark_connected(listener_base=f"http://{cfg['host']}:{port}")
        return True

    async def disconnect(self) -> None:
        server, self.server = self.server, None
        if server is not None:
            await server.stop()
        self._mark_disconnected()

    async def get_chat_info(self, chat_id: str) -> dict[str, Any]:
        return {'name': 'Ride', 'type': 'dm', 'chat_id': chat_id}

    # ------------------------------------------------------------ inbound: one turn -> gateway
    async def _submit(self, turn, text: str, meta: dict) -> None:
        self._seq += 1
        clarify = bool(meta.get('clarify_answer'))
        event_id = f'ride-{self._boot}-{turn.id}' + (f'-a{self._seq}' if clarify else '')
        source = self.build_source(chat_id=self.chat_id, chat_name='Ride', chat_type='dm', user_id=self.user_id,
                                   user_name=str(self.server.cfg.get('rider_name') or 'rider'),
                                   message_id=event_id)
        mtype = MessageType.VOICE if self.engine == 'hermes' and not clarify else MessageType.TEXT
        clips = list(meta.get('audio') or ())
        media = {}
        if clips:
            # R4-1 (stt_engine hermes): the phrase is an ordinary inbound voice message, the shape the Housemate plugin
            # uses: WAV clips in Hermes's audio cache (the public cache_audio_from_bytes_async), transcribed by the
            # gateway with the user's own stt provider; the sensor line rides along as channel_context, not as text.
            paths = [await cache_audio_from_bytes_async(c, '.wav') for c in clips]
            mtype = MessageType.VOICE
            media = {'media_urls': paths, 'media_types': ['audio/wav'] * len(paths)}
            if meta.get('context'):
                media['channel_context'] = str(meta['context'])
        # No ``metadata``: Hermes's native admission has a closed metadata contract and refuses any key it
        # doesn't know (``invalid_params (metadata)``, found in the live test). The rider's raw words and the
        # sensors stay in the plugin's own turn log.
        event = MessageEvent(text=text, message_type=mtype, source=source, message_id=event_id,
                             user_id=self.user_id, user_name=source.user_name, reply_expected=True, **media)
        if not clarify:
            self._event_turns[event_id] = turn
            await self._wait_session_idle(event)
        await self.handle_message(event)

    async def _wait_session_idle(self, event, timeout=5.0):
        """The previous turn's background task may still be releasing its session guard right after
        ``on_processing_complete``; a message arriving then would take the gateway's busy path (interrupt)."""
        import asyncio
        active = getattr(self, '_active_sessions', None)
        if not isinstance(active, dict):
            return
        key = self._event_session_key(event)
        for _ in range(int(timeout / 0.05)):
            if key not in active:
                return
            await asyncio.sleep(0.05)

    # ------------------------------------------------------------ WP6 (D5, P6): the phone's reset, gateway part
    async def _reset_lane(self) -> dict:
        """Called by the core after the phone held the reset bar (epoch and socket already checked there). In order:
        interrupt the lane's running turn (``cancel_session_processing``), then an ordinary inbound ``/new`` through
        ``handle_message`` so the gateway's own slash handling runs it (it archives the old session, opens a new one and
        clears the lane's conversation state). Held 3 s on the phone, the bar is the rider's confirmation: when the
        gateway asks to confirm this ``/new`` (``send_slash_confirm``), the adapter answers "once" for it. The banner and
        any error text, replies to this event, are dropped in ``send()``: nothing is spoken. Done when the gateway's
        ``on_session_reset`` hook reports the new session; a reply without that hook means ``/new`` failed. The core
        resets its own state after this returns; the old session is never deleted here. Between the interrupt and the
        ``/new`` the agent posts the Ride Summary card (``_post_summary_card``), so it is the old session's last reply."""
        cancel = getattr(self, 'cancel_session_processing', None)
        if getattr(self, 'gateway_runner', None) is None or not callable(cancel):
            log.warning('ride: reset: this gateway has no /new path or turn cancel for plugins')
            return {'ok': False, 'step': 'unsupported'}
        self._seq += 1
        mid = f'ride-{self._boot}-reset{self._seq}'
        source = self.build_source(chat_id=self.chat_id, chat_name='Ride', chat_type='dm', user_id=self.user_id,
                                   user_name=str(self.server.cfg.get('rider_name') or 'rider') if self.server else 'rider',
                                   message_id=mid)
        event = MessageEvent(text='/new', message_type=MessageType.TEXT, source=source, message_id=mid,
                             user_id=self.user_id, user_name=source.user_name)
        try:
            await cancel(self._event_session_key(event), release_guard=True, discard_pending=True)
        except Exception as e:
            log.warning('ride: reset: interrupting the turn failed: %s', redact(repr(e))[:160])
            return {'ok': False, 'step': 'interrupt'}
        self._event_turns.clear()
        await self._post_summary_card(source, cancel)
        loop = asyncio.get_running_loop()
        done = self._reset_waiting = loop.create_future()
        self._reset_ids.append(mid)
        try:
            await self._wait_session_idle(event)
            await self.handle_message(event)
            info = await asyncio.wait_for(asyncio.shield(done), self._reset_wait_s)
        except asyncio.TimeoutError:
            log.warning('ride: reset: the gateway did not report a new session in %.0f s', self._reset_wait_s)
            return {'ok': False, 'step': 'new'}
        except Exception as e:
            log.warning('ride: reset: /new failed: %s', redact(repr(e))[:160])
            return {'ok': False, 'step': 'new'}
        finally:
            if self._reset_waiting is done:
                self._reset_waiting = None
        task = asyncio.ensure_future(self._title_new_session(source))   # R7: never delays reset_done
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return {'ok': True, 'old': info.get('old'), 'new': info.get('new')}

    async def _title_new_session(self, source, title=None, attempt=1) -> None:
        """R7: name the fresh session Ride-YYYY-MM-DD-HHMM through an ordinary inbound ``/title`` (the gateway's own
        command, user provenance, so the automatic titler leaves it alone). Runs as a background task after the reset
        (never on its path); its reply is dropped, never spoken. A title already taken (two resets in one minute) is
        retried as -2, -3. Best effort: a failure never fails the reset or the next turn."""
        title = title or ride_session_title(tz=rider_tz(getattr(self.core, 'rider_tzo', None)))
        self._seq += 1
        mid = f'ride-{self._boot}-title{self._seq}'
        try:
            src = self.build_source(chat_id=source.chat_id, chat_name='Ride', chat_type='dm', user_id=self.user_id,
                                    user_name=source.user_name, message_id=mid)
            event = MessageEvent(text='/title ' + title, message_type=MessageType.TEXT, source=src,
                                 message_id=mid, user_id=self.user_id, user_name=src.user_name)
            self._title_ids.append((mid, source, title, attempt))
            await self._wait_session_idle(event)
            await self.handle_message(event)
        except Exception as e:
            log.warning('ride: reset: titling the new session failed: %s', redact(repr(e))[:160])

    def _title_reply(self, reply_to: str, content: str) -> bool:
        """R7: the gateway's answer to our /title. Never spoken. 'already in use' -> retry with a suffix."""
        for rec in list(self._title_ids):
            mid, source, title, attempt = rec
            if mid != reply_to:
                continue
            self._title_ids.remove(rec)
            text = str(content or '')
            if 'already in use' in text and attempt < 4:
                base = title.rsplit('-', 1)[0] if attempt > 1 else title
                task = asyncio.ensure_future(self._title_new_session(source, f'{base}-{attempt + 1}', attempt + 1))
                self._bg_tasks.add(task)
                task.add_done_callback(self._bg_tasks.discard)
            log.info('ride: reset: /title %s answered (%d chars, not spoken)', title, len(text))
            return True
        return False

    # ------------------------------------------------------------ the Ride Summary card at a reset (public path)
    async def _post_summary_card(self, source, cancel) -> None:
        """Before the ``/new``: ask the agent, through an ordinary inbound message (``handle_message``), to post the
        short *Ride summary available?* card as its reply. The gateway stores that reply in the old session like any
        turn, so the card is the last thing there when the rider reviews it later; nothing is written into a session
        from outside. The turn is never spoken (``_quiet``, and replies to it are dropped in ``send()``). Skipped with
        ``summary_prompt`` off or a session with no turns; best effort: after ``_card_wait_s`` the turn is cancelled
        and the reset goes on."""
        core = self.core
        if not self._summary_prompt or core is None or not core.session_turns or not self._summary_dir:
            return
        rides = list(core.session_rides)
        logs = [p for p in (core.ridelog.path(r) for r in rides) if p and os.path.isfile(p)] or \
               [p for p in (core.ridelog.path(r) for r in rides) if p]
        self._seq += 1
        mid = f'ride-{self._boot}-card{self._seq}'
        ok, why = False, ''
        try:
            os.makedirs(self._summary_dir, exist_ok=True)
            widget = os.path.join(self._summary_dir, f'card-{self._boot}-{self._seq}.html')
            with open(widget, 'w', encoding='utf-8') as f:
                f.write(summary_widget_html(summary_yes_prompt(logs), 'No ride summary, thanks.'))
            src = self.build_source(chat_id=source.chat_id, chat_name='Ride', chat_type='dm', user_id=self.user_id,
                                    user_name=source.user_name, message_id=mid)
            event = MessageEvent(text=summary_card_request(summary_card(widget, logs)), message_type=MessageType.TEXT,
                                 source=src, message_id=mid, user_id=self.user_id, user_name=src.user_name,
                                 reply_expected=True)
        except Exception as e:
            log.warning('ride: reset: Ride Summary card not prepared: %s', redact(repr(e))[:160])
            core.turns.write({'event': 'summary_prompt', 'at': rl.now(), 'ok': False, 'why': 'prepare',
                              'rides': len(rides)})
            return
        done = self._card_waiting = asyncio.get_running_loop().create_future()
        self._card_ids.append(mid)
        self._quiet = True
        try:
            await self._wait_session_idle(event)
            await self.handle_message(event)
            ok = bool(await asyncio.wait_for(asyncio.shield(done), self._card_wait_s))
            why = '' if ok else 'turn_failed'
        except asyncio.TimeoutError:
            why = 'timeout'
            log.warning('ride: reset: the Ride Summary card turn took over %.0f s; cancelled', self._card_wait_s)
            try:
                await cancel(self._event_session_key(event), release_guard=True, discard_pending=True)
            except Exception as e:
                log.warning('ride: reset: cancelling the card turn failed: %s', redact(repr(e))[:160])
        except Exception as e:
            why = 'error'
            log.warning('ride: reset: Ride Summary card failed: %s', redact(repr(e))[:160])
        finally:
            self._quiet = False
            if self._card_waiting is done:
                self._card_waiting = None
        core.turns.write({'event': 'summary_prompt', 'at': rl.now(), 'ok': ok, **({'why': why} if why else {}),
                          'rides': len(rides)})

    def _reset_reported(self, old_sid, new_sid) -> None:
        """On the loop: the gateway's on_session_reset hook for the Ride lane (the phone's /new went through)."""
        done = self._reset_waiting
        if done is not None and not done.done():
            done.set_result({'old': str(old_sid)[:64] if old_sid else None,
                             'new': str(new_sid)[:64] if new_sid else None})

    def _reset_reply(self, reply_to: str, content: str) -> None:
        """A reply to the phone's /new reached send(). After the hook it is the banner; before it, the gateway answered
        without resetting (an error): fail the reset unless the hook still arrives within a moment."""
        log.info('ride: reset: gateway reply to /new dropped (%d chars, not spoken)', len(content or ''))
        done = self._reset_waiting
        if done is None or done.done():
            return

        def fail():
            if not done.done():
                done.set_exception(RuntimeError('the gateway answered /new without a session reset'))
        asyncio.get_running_loop().call_later(1.0, fail)

    async def send_slash_confirm(self, chat_id: str, title: str, message: str, session_key: str, confirm_id: str,
                                 metadata: Optional[dict[str, Any]] = None) -> SendResult:
        """The gateway asks to confirm a destructive slash command. Only the phone's own reset is answered here (the
        held bar was the confirmation): "once", through the adapter-facing ``tools.slash_confirm.resolve``, from its own
        task as a button press would. Anything else falls back to the gateway's text prompt (spoken)."""
        if self._reset_waiting is None or self._reset_waiting.done() or str(title or '').strip() != '/new':
            return SendResult(success=False, error='Not supported')
        try:
            from tools import slash_confirm
        except Exception:
            return SendResult(success=False, error='Not supported')

        async def press():
            try:
                banner = await slash_confirm.resolve(session_key, confirm_id, 'once')
                log.info('ride: reset: /new confirmed by the held bar (%d chars of banner dropped)', len(banner or ''))
            except Exception as e:
                log.warning('ride: reset: confirming /new failed: %s', redact(repr(e))[:160])
        task = asyncio.ensure_future(press())
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return SendResult(success=True, message_id=f'ride-confirm-{uuid.uuid4().hex[:10]}')

    async def on_processing_start(self, event: MessageEvent) -> None:
        turn = self._event_turns.get(getattr(event, 'message_id', None) or '')
        if turn is not None:
            turn.rec.setdefault('agent_start', rl.now())

    async def on_processing_complete(self, event: MessageEvent, outcome: ProcessingOutcome) -> None:
        mid = getattr(event, 'message_id', None) or ''
        card = self._card_waiting
        if mid in self._card_ids and card is not None and not card.done():
            card.set_result(outcome == ProcessingOutcome.SUCCESS)
        turn = self._event_turns.pop(mid, None)
        if turn is not None and self.core is not None:
            self.core.turn_done(turn, ok=outcome == ProcessingOutcome.SUCCESS)

    # ------------------------------------------------------------ outbound: replies -> phone audio
    async def send(self, chat_id: str, content: str, reply_to: Optional[str] = None,
                   metadata: Optional[dict[str, Any]] = None) -> SendResult:
        core = self.core
        if core is None:
            return SendResult(success=False, error='ride platform not connected', retryable=True)
        if self._quiet or (reply_to and reply_to in self._card_ids):
            # The Ride Summary card turn at a reset: stored in the old session by the gateway, never spoken.
            log.info('ride: reset: Ride Summary card reply kept off the phone (%d chars)', len(content or ''))
            return SendResult(success=True, message_id=f'ride-card-{uuid.uuid4().hex[:10]}')
        if reply_to and self._title_reply(reply_to, content):
            return SendResult(success=True, message_id=f'ride-title-{uuid.uuid4().hex[:10]}')
        if reply_to and reply_to in self._reset_ids:
            # A reply to the phone's own /new: the gateway's reset banner (or its error text). Never spoken.
            self._reset_reply(reply_to, content)
            return SendResult(success=True, message_id=f'ride-reset-{uuid.uuid4().hex[:10]}')
        if core.awaiting_transcript():
            # R4-1: the gateway's echo of the transcript of the running clip turn (its public transcript echo,
            # stt_echo_transcripts, on by default). Ride logs it and shows it; the rider already knows what they said.
            heard = rl.echo_transcript(content)
            if heard is not None:
                core.hermes_transcript(heard)
                return SendResult(success=True, message_id=f'ride-heard-{uuid.uuid4().hex[:10]}')
        notice = _notice_kind(metadata, content)
        if notice:
            if notice == 'cron':
                self._cron_quiet_until = time.monotonic() + 60.0   # its attachments follow without a job_id
            core.internal_notice(notice, content)
            return SendResult(success=True, message_id=f'ride-review-{uuid.uuid4().hex[:10]}')
        # Engine hermes: the agent's own words are already being spoken by Hermes's streaming TTS; the text is
        # kept and spoken only if that produced no audio this turn (core safety net).
        speak = self.engine != 'hermes' or core.active is None
        ok = await core.reply_text(content, speak=speak)
        if not ok:
            return SendResult(success=False, error='no phone attached')
        return SendResult(success=True, message_id=f'ride-out-{uuid.uuid4().hex[:10]}')

    async def send_or_update_status(self, chat_id: str, status_key: str, content: str,
                                    metadata: Optional[dict[str, Any]] = None) -> SendResult:
        """R3-1: the gateway's agent-status egress (``gateway/run.py`` ``_send_or_update_status_coro``, fed by
        ``status_callback``): the memory recall indicator, retry / fallback diagnostics, compression progress.
        A voice platform has no status bar, so none of it is spoken; it is logged by kind and word count only.
        A failed turn still speaks: its final error text arrives through ``send()``, and a turn with no text at
        all gets the core's short fallback error."""
        if self.core is not None:
            self.core.internal_notice('status', content)
        return SendResult(success=True)

    async def send_voice(self, chat_id: str, audio_path: str, caption: Optional[str] = None,
                         reply_to: Optional[str] = None, metadata: Optional[dict[str, Any]] = None,
                         **kwargs) -> SendResult:
        """Whole-file audio from Hermes (auto-TTS fallback, a voice reply, the TTS tool) -> one segment."""
        if self._quiet:                           # the Ride Summary card turn at a reset is never spoken
            return SendResult(success=True, message_id=f'ride-card-{uuid.uuid4().hex[:10]}')
        core = self.core
        if core is None:
            return SendResult(success=False, error='ride platform not connected', retryable=True)
        if (metadata or {}).get('job_id') and _notice_kind(metadata, '') == 'cron' or (
                not reply_to and core.active is None and time.monotonic() < self._cron_quiet_until):
            # R7: a cron's audio (MEDIA:) carries no job_id; it follows the silenced text with no reply anchor and
            # no turn running. Not played; logged like the text.
            core.internal_notice('cron', caption or '')
            return SendResult(success=True, message_id=f'ride-cron-{uuid.uuid4().hex[:10]}')
        try:
            if os.path.getsize(audio_path) > _MAX_VOICE_FILE:
                return SendResult(success=False, error='audio file too large for the phone link')
            with open(audio_path, 'rb') as f:
                data = f.read()
        except OSError as e:
            return SendResult(success=False, error=f'cannot read audio: {e}')
        ext = os.path.splitext(audio_path)[1].lower()
        mime = _AUDIO_MIME.get(ext) or mimetypes.guess_type(audio_path)[0] or 'audio/mpeg'
        if not await core.audio_segment(data, mime):
            return SendResult(success=False, error='no phone attached')
        return SendResult(success=True, message_id=f'ride-voice-{uuid.uuid4().hex[:10]}')

    def _should_auto_tts_for_chat(self, chat_id: str) -> bool:
        """Ride is voice-only: Hermes speaks every reply when it owns TTS (engine hermes), never otherwise
        (engine direct speaks the text itself; a second synthesis would double the audio)."""
        return self.engine == 'hermes' and str(chat_id) == self.chat_id and not self._quiet

    # Streaming TTS contract (#60671): PCM from Hermes's TTS provider while the model is still generating ----
    def supports_streaming_tts(self, chat_id: str, audio_format: AudioFormat) -> bool:
        return (self.engine == 'hermes' and str(chat_id) == self.chat_id and self.core is not None
                and not self._quiet and int(getattr(audio_format, 'sample_width', 2)) == 2)

    async def begin_streaming_tts(self, chat_id: str, audio_format: AudioFormat,
                                  metadata: Optional[dict[str, Any]] = None) -> Optional[StreamingTTSHandle]:
        core = self.core
        if core is None:
            return None
        stream = core.pcm_begin(audio_format.sample_rate, audio_format.channels, audio_format.sample_width)
        if stream is None:
            return None
        handle = StreamingTTSHandle(chat_id=str(chat_id), audio_format=audio_format)
        self._streams[id(handle)] = stream
        return handle

    async def write_streaming_tts(self, handle: StreamingTTSHandle, chunk: bytes) -> None:
        stream = self._streams.get(id(handle))
        if stream is not None and not handle.aborted and self.core is not None:
            self.core.pcm_write(stream, chunk)

    async def finish_streaming_tts(self, handle: StreamingTTSHandle, *, interrupted: bool = False) -> None:
        stream = self._streams.pop(id(handle), None)
        if stream is not None and self.core is not None:
            self.core.pcm_end(stream, flush=not interrupted)

    async def abort_streaming_tts(self, handle: StreamingTTSHandle, error: Optional[str] = None) -> None:
        stream = self._streams.pop(id(handle), None)
        if stream is not None and self.core is not None:
            self.core.pcm_end(stream, flush=False)
        if error:
            log.info('ride: streaming TTS aborted: %s', redact(str(error))[:160])

    # ------------------------------------------------------------ approvals / clarify (catalog rule 12)
    async def _send_exec_approval_prompt(self, prompt: ExecApprovalPrompt) -> SendResult:
        """A rider can't tap a card and road noise must never approve anything: speak a notice, never
        resolve it. The approval stays open for another Hermes surface; otherwise Hermes's own timeout
        denies it (its timeout notice is spoken too)."""
        core = self.core
        if core is None:
            return SendResult(success=False, error='ride platform not connected')
        try:
            minutes = max(1, round(int((_hermes_config().get('approvals') or {}).get('timeout', 300)) / 60))
        except (TypeError, ValueError):
            minutes = 5
        await core.speak_notice(
            "That needs approval, and I can't take approvals by voice. Approve it in another Hermes app, "
            f"or it will be declined in about {minutes} minute{'s' if minutes != 1 else ''}.")
        log.info('ride: approval request %s announced by voice (not resolvable here)', prompt.request_id)
        return SendResult(success=True, message_id=f'ride-approval-{uuid.uuid4().hex[:10]}')

    async def send_clarify(self, chat_id: str, question: str, choices: Optional[list], clarify_id: str,
                           session_key: str, metadata: Optional[dict[str, Any]] = None) -> SendResult:
        """Spoken question; the rider's next utterance is the answer (the gateway's clarify text-intercept
        resolves it). An unanswered question runs into Hermes's clarify timeout as usual."""
        core = self.core
        if core is None:
            return SendResult(success=False, error='ride platform not connected')
        text = rl.strip_markdown(question)
        if choices:
            opts = '; '.join(f'{i}: {rl.strip_markdown(str(c))}' for i, c in enumerate(choices, start=1))
            text += f' Options: {opts}. Say the one you want.'
            try:
                from tools.clarify_gateway import mark_awaiting_text
                mark_awaiting_text(clarify_id)
            except Exception as e:
                log.debug('ride: mark_awaiting_text failed: %s', e)
        core.passthrough = True
        await core.speak_notice(text)
        return SendResult(success=True, message_id=f'ride-clarify-{uuid.uuid4().hex[:10]}')


# ---------------------------------------------------------------- tool-state hooks (W11)
# Hermes calls plugin hooks for every session. Only ride sessions matter: pre_llm_call / post_api_request carry
# ``platform`` and teach us the ride session ids (the Raft pattern); pre/post_tool_call carry only session_id.
# Each learned session is bound to the one adapter (core) that owns it, and events carry the Hermes turn_id, so a
# ride event never reaches another profile's core or a later turn (AUD-V2-13).
# The hooks read the tool *name* and token counts, never tool args or results, and only send state frames; the one
# exception is the agent's own cron tool, whose job id and deliver target are read to learn Ride's cron jobs (0.4.1).
_ADAPTERS: 'weakref.WeakSet[RideAdapter]' = weakref.WeakSet()
_RIDE_SESSIONS: 'collections.OrderedDict[str, weakref.ref]' = collections.OrderedDict()   # session -> owner
_HOOK_LOCK = threading.Lock()


def _platform(kwargs: dict) -> str:
    p = kwargs.get('platform')
    return str(getattr(p, 'value', p) or '')


def _owner(kwargs: dict, learn: bool = False):
    """AUD-V2-13: the ride adapter that owns this hook's session, or None. A payload that names another platform
    is never a ride event, even for a learned session id. A ride session is learned (pre_llm_call / a ride
    post_api_request) by the one adapter with a running turn for that sender; ambiguity binds nothing."""
    plat, sid = _platform(kwargs), kwargs.get('session_id')
    sid = sid if isinstance(sid, str) and sid else None
    if plat and plat != PLATFORM:
        return None
    with _HOOK_LOCK:
        ref = _RIDE_SESSIONS.get(sid) if sid else None
        owner = ref() if ref is not None else None
        if owner is not None or not (learn and plat == PLATFORM):
            return owner
        sender = str(kwargs.get('sender_id') or '')
        cands = [a for a in list(_ADAPTERS) if getattr(a, 'core', None) is not None
                 and getattr(a.core, 'active', None) is not None and (not sender or str(a.user_id) == sender)]
        if len(cands) != 1:
            if cands:
                log.info('ride hook: %d busy ride adapters for one session, event not routed', len(cands))
            return None
        if sid:
            _RIDE_SESSIONS[sid] = weakref.ref(cands[0])
            while len(_RIDE_SESSIONS) > 256:
                _RIDE_SESSIONS.popitem(last=False)
        return cands[0]


def _to_core(owner, method: str, *args) -> None:
    core = getattr(owner, 'core', None) if owner is not None else None
    loop = getattr(core, 'loop', None) if core is not None else None
    if loop is None or loop.is_closed():
        return
    try:
        loop.call_soon_threadsafe(getattr(core, method), *args)
    except RuntimeError:
        pass


def _turn_id(kwargs: dict):
    t = kwargs.get('turn_id')
    return str(t)[:64] if t else None


def _on_pre_llm_call(**kwargs) -> None:
    owner = _owner(kwargs, learn=True)
    if owner is not None and _turn_id(kwargs):
        # R9: capture the turn running now (an atomic attribute read); the core binds only if it still runs
        _to_core(owner, 'bind_hook_turn', _turn_id(kwargs), getattr(owner.core, 'active', None))


def _on_pre_tool_call(**kwargs) -> None:
    _to_core(_owner(kwargs), 'on_tool', str(kwargs.get('tool_name') or '')[:64], _turn_id(kwargs))


def _on_post_tool_call(**kwargs) -> None:
    owner = _owner(kwargs)
    _to_core(owner, 'on_tool_done', str(kwargs.get('tool_name') or '')[:64], _turn_id(kwargs))
    if str(kwargs.get('tool_name') or '') in _CRON_TOOLS:   # 0.4.1: the cron filter (see learn_cron_job)
        try:
            learn_cron_job(kwargs.get('tool_name'), kwargs.get('args'), kwargs.get('result'), owner is not None)
        except Exception as e:
            log.warning('ride: cron hook failed: %s', redact(repr(e))[:160])


def _on_post_api_request(**kwargs) -> None:
    usage = kwargs.get('usage')
    if isinstance(usage, dict):
        _to_core(_owner(kwargs, learn=True), 'on_llm_usage',
                 {k: usage.get(k) for k in ('input_tokens', 'output_tokens', 'cache_read_tokens')}, _turn_id(kwargs))


def _on_session_reset(**kwargs) -> None:
    """The gateway's /new finished (public plugin hook, called off the loop). A Ride reset: every ride adapter with a
    phone reset waiting is told on its own loop; one that is not waiting ignores it."""
    if _platform(kwargs) != PLATFORM:
        return
    old, new = kwargs.get('old_session_id'), kwargs.get('new_session_id') or kwargs.get('session_id')
    for a in list(_ADAPTERS):
        core = getattr(a, 'core', None)
        loop = getattr(core, 'loop', None) if core is not None else None
        if getattr(a, '_reset_waiting', None) is None or loop is None or loop.is_closed():
            continue
        try:
            loop.call_soon_threadsafe(a._reset_reported, old, new)
        except RuntimeError:
            pass


HOOKS = (('pre_llm_call', _on_pre_llm_call), ('pre_tool_call', _on_pre_tool_call),
         ('post_tool_call', _on_post_tool_call), ('post_api_request', _on_post_api_request),
         ('on_session_reset', _on_session_reset))


# ---------------------------------------------------------------- registration
def check_requirements() -> bool:
    """Passive: the adapter needs only aiohttp (shipped with Hermes's gateway)."""
    return importlib.util.find_spec('aiohttp') is not None


def validate_config(config) -> bool:
    return bool(_secret('RIDE_ACCESS_KEY') and _secret('ELEVENLABS_API_KEY'))


def is_connected(config) -> bool:
    return validate_config(config)


def _env_enablement() -> Optional[dict]:
    """Seed ``PlatformConfig.extra`` before construction; None until the two required secrets exist."""
    if not validate_config(None):
        return None
    from gateway.platforms._shared import seed_extra_from_env
    return seed_extra_from_env((
        ('RIDE_HOST', 'host', None), ('RIDE_PORT', 'port', int), ('RIDE_TTS_ENGINE', 'tts_engine', None),
        ('RIDE_CHAT_ID', 'chat_id', None), ('RIDE_USER_ID', 'user_id', None),
    ), home_env='RIDE_HOME_CHANNEL', home_default='ride')


def register(ctx):
    kwargs = dict(
        emoji='\U0001F3CD',
        platform_hint=rl.PLATFORM_HINT,
        allowed_users_env='RIDE_ALLOWED_USERS',
        allow_all_env='RIDE_ALLOW_ALL_USERS',
        max_message_length=0,
        is_connected=is_connected,
        env_enablement_fn=_env_enablement,
        cron_deliver_env_var='RIDE_HOME_CHANNEL',
        allow_update_command=False,
        # Spoken platform: no tool-progress chatter, no edit-streaming; the model's own interim lines
        # ("let me check") are kept so the rider isn't left in silence during tool calls.
        display_tier='minimal',
        display_overrides={'interim_assistant_messages': True, 'streaming': False},
        dashboard_description='Hands-free motorcycle voice chat: phone page with mic, GPS and lean angle; '
                              'Scribe speech-to-text; spoken replies.',
        dashboard_env_vars=('RIDE_ACCESS_KEY', 'ELEVENLABS_API_KEY', 'RIDE_ALLOWED_USERS', 'RIDE_PORT'),
    )
    known = {f.name for f in dataclasses.fields(PlatformEntry)}
    dropped = sorted(k for k in kwargs if k not in known)
    if dropped:
        log.info('ride: this Hermes has no PlatformEntry fields %s (skipped)', dropped)
    ctx.register_platform(
        name=PLATFORM,
        label='Ride',
        adapter_factory=RideAdapter,
        check_fn=check_requirements,
        validate_config=validate_config,
        required_env=['RIDE_ACCESS_KEY', 'ELEVENLABS_API_KEY'],
        install_hint='No extra packages (uses aiohttp from the Hermes gateway)',
        **{k: v for k, v in kwargs.items() if k in known},
    )
    for name, fn in HOOKS:
        ctx.register_hook(name, fn)
