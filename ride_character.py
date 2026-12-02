"""hermes-ride: the ride's character against the rider's own baseline (round 3, B3). Pure standard library.

One ride log is the phone's 1 Hz upload (see ride_telemetry.py): ``t`` epoch ms, ``spd`` km/h, ``lon_g`` forward
acceleration in G (negative = braking), ``lean`` degrees, ``d_m`` metres since the previous fix, ``acc`` GPS accuracy,
``cal`` = {'fwd', 'sign', ...}. Rows with ``summary`` are the phone's own minute totals and are ignored.

    features(path)            one ride (a list of paths = several page loads of one session, joined by time)
    baseline(paths)           the rider's other rides: medians of each feature over up to 20 rides with 3 min moving
    character(features, base) a label, plain-words reasons, the z-scores behind them, and the caveats

R4-2b: ``trail_braking(chunks, rows)`` (output key ``braking`` since R5) judges the set-up, the trail release, the drive out and coast gaps from the
page's continuous 30 Hz stream (``<ride>.hz30.jsonl``, chunks of up to 30 s); ``ride_character`` adds it as
``trail_braking`` (None without the stream), compared with the rider's own rides. Feedback only in the Ride Summary or
when the rider asks (mid-ride it works on the chunks received so far); never pushed during a ride.

Labels are fixed: ``calm``, ``spirited``, ``stop-start``, ``congested filtering``, ``mixed``, ``too short``.
Nothing is invented: a missing part is a caveat, and with fewer than 5 rides in the baseline the ride is described on
its own terms (label from absolute thresholds, ``baseline_rides`` says how many there were).
"""
import json
import math
import os
import statistics
import time

MOVING_KMH = 2.0          # below this the bike counts as stopped
SLOW_KMH = 15.0           # filtering/congestion threshold
LEAN_DEG = 20.0
MIN_MOVING_S = 180.0      # a ride shorter than this is 'too short'
MIN_BASELINE = 5          # fewer rides than this: not a baseline
BASELINE_MAX = 20
CAL_LEARN_S = 120.0       # lean/G calibration is expected to settle in the first two minutes
EPS = 1e-9

LABELS = ('calm', 'spirited', 'stop-start', 'congested filtering', 'mixed', 'too short')
FEATURES = ('duration_s', 'moving_s', 'distance_km', 'stopped_share', 'slow_share', 'brake_mean', 'brake_p95',
            'accel_mean', 'accel_p95', 'stops_per_km', 'top_kmh', 'speed_sd', 'lean_share')


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _pct(values, q):
    """q-th percentile (0..1) by linear interpolation; None for no values."""
    v = sorted(values)
    if not v:
        return None
    if len(v) == 1:
        return v[0]
    pos = q * (len(v) - 1)
    i = int(pos)
    f = pos - i
    return v[i] if i + 1 >= len(v) else v[i] + (v[i + 1] - v[i]) * f


def _haversine_m(a, b):
    R, p = 6371000.0, math.pi / 180
    dlat, dlon = (b['lat'] - a['lat']) * p, (b['lon'] - a['lon']) * p
    h = math.sin(dlat / 2) ** 2 + math.cos(a['lat'] * p) * math.cos(b['lat'] * p) * math.sin(dlon / 2) ** 2
    return 2 * R * math.asin(math.sqrt(min(1.0, h)))


def read_records(paths):
    """The ride's 1 Hz rows, sorted by t, without the phone's minute summaries. A list joins page loads."""
    if isinstance(paths, (str, bytes, os.PathLike)):
        paths = [paths]
    rows = []
    for p in paths:
        try:
            with open(p, encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(r, dict) and _num(r.get('t')) and not r.get('summary'):
                        rows.append(r)
        except OSError:
            continue
    rows.sort(key=lambda r: r['t'])
    return rows


def features(paths):
    """One ride's numbers (km/h, G, degrees; see the module docstring). None where the phone had no such data."""
    one = isinstance(paths, (str, bytes, os.PathLike))
    rows = read_records(paths)
    out = {k: None for k in FEATURES}
    out.update({'rides': 1 if one else len(paths), 'records': len(rows), 'has_speed': False, 'has_motion': False,
                'has_gps': False, 'cal_learning': False, 't_start': None, 't_end': None})
    if not rows:
        return out
    t0, t1 = rows[0]['t'], rows[-1]['t']
    out.update({'t_start': t0, 't_end': t1, 'duration_s': round((t1 - t0) / 1000.0, 1)})
    # each record stands for the gap to the next one (1 s; capped at 5 s: a connection gap is not riding time)
    for i, r in enumerate(rows):
        gap = (rows[i + 1]['t'] - r['t']) / 1000.0 if i + 1 < len(rows) else 1.0
        r['_dt'] = max(0.0, min(5.0, gap))
    timed = [(r['_dt'], r['spd']) for r in rows if _num(r.get('spd'))]
    out['has_speed'] = bool(timed)
    if timed:
        out['moving_s'] = round(sum(dt for dt, s in timed if s >= MOVING_KMH), 1)
        spd = [s for _, s in timed]
        stopped = [s for s in spd if s < MOVING_KMH]
        slow = [s for s in spd if MOVING_KMH <= s < SLOW_KMH]
        moving = [s for s in spd if s >= MOVING_KMH]
        out['stopped_share'] = round(len(stopped) / len(spd), 3)
        out['slow_share'] = round(len(slow) / len(moving), 3) if moving else None
        out['top_kmh'] = round(max(spd), 1)
        out['speed_sd'] = round(statistics.pstdev(spd), 2) if len(spd) > 1 else 0.0
    dist = 0.0
    prev = None
    for r in rows:
        if _num(r.get('lat')) and _num(r.get('lon')):
            out['has_gps'] = True
        if _num(r.get('d_m')):
            dist += max(0.0, float(r['d_m']))
        elif _num(r.get('lat')) and _num(r.get('lon')) and (not _num(r.get('acc')) or r['acc'] < 50):
            if prev is not None:
                d = _haversine_m(prev, r)
                if d < 200:
                    dist += d
            prev = r
    out['distance_km'] = round(dist / 1000.0, 3)
    rolling = [r for r in rows if _num(r.get('spd'))]
    stops = sum(1 for a, b in zip(rolling, rolling[1:]) if a['spd'] < MOVING_KMH <= b['spd'])
    out['stops_per_km'] = round(stops / dist * 1000.0, 2) if dist >= 200 else None
    lon = [r['lon_g'] for r in rows if _num(r.get('lon_g'))]
    if lon:
        out['has_motion'] = True
        brakes = [-v for v in lon if v < 0]
        accels = [v for v in lon if v > 0]
        out['brake_mean'] = round(statistics.fmean(brakes), 3) if brakes else 0.0
        out['brake_p95'] = round(_pct(brakes, 0.95), 3) if brakes else 0.0     # 95th percentile of braking
        out['accel_mean'] = round(statistics.fmean(accels), 3) if accels else 0.0
        out['accel_p95'] = round(_pct(accels, 0.95), 3) if accels else 0.0
    leans = [abs(r['lean']) for r in rows if _num(r.get('lean'))]
    if leans:
        out['has_motion'] = True
        out['lean_share'] = round(sum(1 for v in leans if v > LEAN_DEG) / len(leans), 3)
    cal = [r.get('cal') for r in rows if r['t'] - t0 <= CAL_LEARN_S * 1000 and isinstance(r.get('cal'), dict)]
    out['cal_learning'] = bool(cal) and any(not (c.get('fwd') and c.get('sign')) for c in cal)
    return out


def baseline(paths, exclude=()):
    """The rider's own baseline: per feature, the median over up to 20 other rides with 3 min moving."""
    skip = {os.path.abspath(p) for p in (exclude or ())}
    cands = []
    for p in paths or ():
        if os.path.abspath(str(p)) in skip or not os.path.isfile(p):
            continue
        try:
            m = os.path.getmtime(p)
        except OSError:
            m = 0.0
        cands.append((m, p))
    cands.sort(reverse=True)
    rides = [features(p) for _, p in cands]
    rides = [f for f in rides if (f.get('moving_s') or 0) >= MIN_MOVING_S]
    rides = rides[:BASELINE_MAX]
    out = {'rides': len(rides), 'features': {}}
    for k in FEATURES:
        vals = [f[k] for f in rides if _num(f.get(k))]
        out['features'][k] = round(statistics.median(vals), 3) if vals else None
    return out


def _z(value, base):
    if not _num(value) or not _num(base):
        return None
    return round((value - base) / max(0.02, abs(base) * 0.25), 2)      # a quarter of the baseline as one step


def character(feat, base=None):
    """-> {'label', 'why', 'vs', 'baseline_rides', 'caveats'} (see the module docstring)."""
    base = base or {'rides': 0, 'features': {}}
    bf = base.get('features') or {}
    n = int(base.get('rides') or 0)
    caveats = []
    if not feat.get('records'):
        return {'label': 'too short', 'why': ['there is no ride log to read'], 'vs': {}, 'baseline_rides': n,
                'caveats': ['no telemetry']}
    if (feat.get('moving_s') or 0) < MIN_MOVING_S:
        return {'label': 'too short', 'why': ['less than three minutes of moving time: not enough to describe'],
                'vs': {}, 'baseline_rides': n, 'caveats': ['too short']}
    if not feat.get('has_motion'):
        caveats.append('no motion data (lean and acceleration missing): pace only')
    if feat.get('cal_learning'):
        caveats.append('lean and acceleration were still calibrating at the start')
    if not feat.get('has_speed'):
        caveats.append('no speed data')
    if feat.get('brake_p95') is None and feat.get('has_motion'):
        caveats.append('no braking/acceleration data')
    vs, why = {}, []
    for k in ('brake_p95', 'accel_p95', 'stopped_share', 'slow_share', 'stops_per_km', 'lean_share', 'top_kmh'):
        z = _z(feat.get(k), bf.get(k))
        if z is not None:
            vs[k] = {'value': feat.get(k), 'baseline': bf.get(k), 'z': z}
    if n < MIN_BASELINE:
        caveats.insert(0, f'not enough history for a baseline ({n} ride{"s" if n != 1 else ""} with 3+ min moving)')
        label, why = _own_terms(feat)
    else:
        label, why = _against_baseline(feat, vs)
    return {'label': label, 'why': why, 'vs': vs, 'baseline_rides': n, 'caveats': caveats}


def _own_terms(f):
    """Fewer than 5 rides behind us: absolute thresholds, the ride described on its own terms."""
    if (f.get('stopped_share') or 0) >= 0.35:
        return 'stop-start', ['a lot of the ride was standing still']
    if (f.get('slow_share') or 0) >= 0.5:
        return 'congested filtering', ['most of the moving time was slow, stop-and-go traffic pace']
    if (f.get('brake_p95') or 0) >= 0.35 or (f.get('accel_p95') or 0) >= 0.3:
        return 'spirited', ['hard braking or hard acceleration for a road ride']
    return 'calm', ['steady pace without hard braking or acceleration']


def _against_baseline(f, vs):
    z = {k: v['z'] for k, v in vs.items()}

    def zz(k):
        return z.get(k) or 0.0

    scores = {'spirited': max(zz('brake_p95'), zz('accel_p95')),
              'stop-start': max(zz('stopped_share'), zz('stops_per_km')),
              'congested filtering': zz('slow_share')}
    best = max(scores, key=lambda k: scores[k])
    why = []
    if scores[best] >= 1.0:
        if best == 'spirited':
            why.append('braking and acceleration are harder than your usual rides')
        elif best == 'stop-start':
            why.append('you stopped more often than on your usual rides')
        else:
            why.append('more of the ride was slow filtering than usual')
        if zz('lean_share') >= 1.0:
            why.append('and you leaned further than usual')
        return best, why
    if zz('brake_p95') <= 0.25 and zz('accel_p95') <= 0.25:
        if zz('brake_p95') <= -0.5 and zz('accel_p95') <= -0.5:
            return 'calm', ['gentler braking and acceleration than your usual rides']
        return 'calm', ['in line with your usual rides: no hard braking or acceleration']
    return 'mixed', ['a mix: more than usual of some things, less of others']


# ---------------------------------------------------------------- R4-2b: trail braking from the 30 Hz stream
# The page samples the whole ride at 30 Hz (static/telemetry.js RideHz30) and stores it next to the 1 Hz log, in
# ``<ride>.hz30.jsonl`` (one chunk of up to 30 s per line: t0 epoch ms, hz, s = [[t_ms_offset, lon_g, lat_g, lean_deg,
# pitch_dps, yaw_dps], ...]; nulls before calibration settled). The chunks are joined back into continuous runs (a gap
# over RUN_GAP_MS starts a new run) and the corners and braking events are found in the runs. The model is the
# rider's: abruptness is the fault, not hard braking or hard acceleration. The two faults: an abrupt initial
# application (no light set-up BEFORE the main rise = a grab) and an abrupt release (the last 10 % to zero not
# gradual; 50 % to 0 in one or two samples at lean = a pogo). Main braking (any rise rate, any peak) and hard braking
# while leaned are never faults; braking that eases as the lean builds is noted as the safer pattern. Also reported:
# the drive out (its start must not be a step) and a coast gap at lean between release and drive. No absolute scale
# in the notes: the shape of the curve, and how it compares with the rider's own rides. Every threshold below is a
# default; the ones marked "default, to tune" are the open points.
RUN_GAP_MS = 500
TB = {
    'brake_on_g': 0.05,          # smoothed deceleration from here is braking
    'brake_min_peak_g': 0.15,    # a braking event needs at least this peak
    'brake_min_s': 0.3,
    'zero_g': 0.02,              # |lon| below this is "nothing" (brake released, no throttle)
    'setup_lo': 0.05,            # set-up: the time from 5 % to 30 % of the event's peak ...
    'setup_hi': 0.30,
    'setup_min_s': 0.10,         # ... at least this long (about 0.1 to 0.6 s), else a grab; default, to tune
    'tail_from': 0.10,           # the tail: from 10 % of peak down to zero
    'tail_smooth_s': 0.15,       # a smooth tail takes at least this long; default, to tune
    'smooth_max_drop': 0.15,     # and no single-sample drop above this share of the peak (from 50 % down)
    'pogo_from': 0.40,           # pogo: from 40 % or more of peak to 5 % or less within two samples, at lean
    'pogo_to': 0.05,
    'lean_on_deg': 5.0,          # leaned from here (turn-in)
    'corner_lean_deg': 8.0,      # a corner: smoothed lean over this for at least corner_min_s
    'corner_min_s': 0.5,
    'drive_min_peak_g': 0.08,    # a drive out needs at least this acceleration
    'drive_step': 0.35,          # drive start: a rise of this share of its peak within two samples is a step
    'drive_min_step_g': 0.05,    # a one-sample rise below this is never abrupt (picking up maintenance throttle)
    'coast_s': 0.3,              # neither brake nor throttle at lean for this long: a coast gap
    'eased_ratio': 0.8,          # eased: deceleration at half the corner's lean <= this share of it at turn-in
    'usual_min_rides': 3,        # the rider's own rides with 30 Hz data needed for a comparison
    'usual_diff_pct': 15,        # a share this many points off the rider's median is 'more/less often than usual'
}
TB_DEFAULTS = {                  # the open points, as the analysis applies them (default, to tune)
    'trail_may_end': 'anywhere up to the apex (no fault either way)',
    'maintenance_throttle_g': [0.02, 0.10],
    'deceleration': 'all deceleration counts: the phone cannot tell the brake from engine braking or a hill',
    'feedback': 'in the Ride Summary only',
}
# R5: the squeeze-on and the release are judged on EVERY braking event, upright or leaned (the rider, 28 Nov: "good
# braking without abrupt initial application and release is for ALL riding not just cornering"). Lean is context,
# except that an abrupt release while leaned (a pogo: the fork springs back and unloads the front tyre at lean) ranks
# above the same release upright.
_SEVERITY = {'pogo': 3, 'grab': 2, 'abrupt drive': 2, 'abrupt release': 2, 'coast gap': 1}


def hz30_path(log_path):
    """The 30 Hz file next to a 1 Hz ride log (``ride-x.jsonl`` -> ``ride-x.hz30.jsonl``)."""
    p = str(log_path)
    return p[:-6] + '.hz30.jsonl' if p.endswith('.jsonl') else p + '.hz30.jsonl'


def read_hz30(paths):
    if isinstance(paths, (str, bytes, os.PathLike)):
        paths = [paths]
    out = []
    for p in paths:
        try:
            with open(hz30_path(p), encoding='utf-8') as f:
                for line in f:
                    try:
                        b = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(b, dict) and b.get('kind', 'hz30') == 'hz30' and _num(b.get('t0')) \
                            and isinstance(b.get('s'), list):
                        out.append(b)
        except OSError:
            continue
    out.sort(key=lambda b: b['t0'])
    return out


# 1 Dec: the page records at 60 Hz. The rules were set on 30 Hz, where 'one sample' is 1/30 s; they count time, not
# samples: r = samples per 1/30 s (1 at 30 Hz, 2 at 60 Hz). The median spans +-1/30 s, the mean +-2/30 s, a 'single
# sample' drop or rise is the change over 1/30 s and 'within two samples' is within 2/30 s, at any rate.
def _per30(hz):
    return max(1, int(round(hz / 30.0)))


def _median3(x, r=1):            # +-r samples: 3 at 30 Hz, 5 at 60 Hz (spikes removed, steps kept)
    return [sorted(x[max(0, i - r):i + r + 1])[len(x[max(0, i - r):i + r + 1]) // 2] for i in range(len(x))]


def _mean5(x, r=1):              # +-2r samples
    return [statistics.fmean(x[max(0, i - 2 * r):i + 2 * r + 1]) for i in range(len(x))]


def _runs(flags, min_n):
    out, start = [], None
    for i, f in enumerate(flags + [False]):
        if f and start is None:
            start = i
        elif not f and start is not None:
            if i - start >= min_n:
                out.append((start, i - 1))
            start = None
    return out


def _where(rows, t):
    best = None
    for r in rows:
        if _num(r.get('lat')) and _num(r.get('lon')) and abs(r['t'] - t) <= 5000:
            if best is None or abs(r['t'] - t) < abs(best['t'] - t):
                best = r
    return {'lat': round(best['lat'], 3), 'lon': round(best['lon'], 3)} if best else None


def _brake_event(t, dm, ds, lean, a, b, hz):
    """One braking event between samples a..b (smoothed deceleration over brake_on_g), or None."""
    c, r = TB, _per30(hz)
    while a > 0 and dm[a - 1] > c['zero_g']:
        a -= 1
    while b + 1 < len(dm) and dm[b + 1] > c['zero_g']:
        b += 1
    seg = dm[a:b + 1]
    peak = max(seg)
    if peak < c['brake_min_peak_g'] or (b - a + 1) / hz < c['brake_min_s']:
        return None
    ip = a + seg.index(peak)
    ev = {'i0': a, 'i1': b, 'ip': ip, 't': t[ip], 'peak_g': round(peak, 3), 'lean_at_peak': round(abs(lean[ip]), 1)}
    # (1) set-up: from 5 % to 30 % of the peak, judged on every event (R5: leaned too; the lean is kept as context)
    i_lo = next(i for i in range(a, ip + 1) if dm[i] >= c['setup_lo'] * peak)
    i_hi = next(i for i in range(i_lo, ip + 1) if dm[i] >= c['setup_hi'] * peak)
    ev['setup_s'] = round((t[i_hi] - t[i_lo]) / 1000.0, 3)
    ev['setup'] = ev['setup_s'] >= c['setup_min_s']
    ev['setup_lean'] = round(abs(lean[i_lo]), 1)
    ev['rise_s'] = round((t[ip] - t[i_hi]) / 1000.0, 3)           # (2) reported, never scored
    # (3) the release: the last 10 % of the peak down to zero, and the largest single-sample drop from 50 % down
    i10 = max(i for i in range(ip, b + 1) if dm[i] >= c['tail_from'] * peak)
    iz = next((i for i in range(i10, len(dm)) if dm[i] <= max(c['zero_g'], 0.02 * peak)), len(dm) - 1)
    i50 = max(i for i in range(ip, i10 + 1) if dm[i] >= 0.5 * peak)
    drops = [(dm[max(i50, i - r)] - dm[i]) / peak for i in range(i50 + 1, iz + 1)]   # the drop over 1/30 s
    ev['tail_s'] = round((t[iz] - t[i10]) / 1000.0, 3)
    ev['max_drop_share'] = round(max(drops), 3) if drops else 0.0
    step = None
    for i in range(i50 + 1, iz + 1):
        if dm[i] <= c['pogo_to'] * peak and max(dm[max(ip, i - 2 * r):i]) >= c['pogo_from'] * peak:
            step = i
            break
    ev['release_t'] = t[step] if step is not None else t[iz]
    ev['release_lean'] = round(abs(lean[step if step is not None else iz]), 1)
    ev['pogo'] = step is not None and abs(lean[step]) >= c['lean_on_deg']
    ev['abrupt_release'] = step is not None and not ev['pogo']
    ev['smooth_tail'] = (step is None and ev['tail_s'] >= c['tail_smooth_s']
                         and ev['max_drop_share'] <= c['smooth_max_drop'])
    ev['iz'] = iz
    return ev


def runs_of(chunks):
    """The chunks joined into continuous runs ({t0, hz, s} with offsets from the run's t0, chunk boundaries gone); a
    gap over RUN_GAP_MS between samples (signal, page in the background) starts a new run."""
    runs, cur, last = [], None, None
    for c in sorted(chunks, key=lambda c: c['t0']):
        hz = c.get('hz') if _num(c.get('hz')) and c.get('hz') > 0 else 30
        for x in c['s']:
            if not (isinstance(x, list) and x and _num(x[0])):
                continue
            t = c['t0'] + x[0]
            if last is not None and t <= last:
                continue                               # an overlap (a re-sent chunk): keep the first
            if cur is None or t - last > RUN_GAP_MS:
                cur = {'t0': t, 'hz': hz, 's': []}
                runs.append(cur)
            cur['s'].append([t - cur['t0']] + list(x[1:]))
            last = t
    return runs


def _analyse_run(b, rows):
    hz = b.get('hz') if _num(b.get('hz')) and b.get('hz') > 0 else 30
    t0 = b['t0']
    keep = [s for s in b['s'] if isinstance(s, list) and len(s) >= 6 and _num(s[0]) and _num(s[1]) and _num(s[3])]
    skipped = len(b['s']) - len(keep)
    if len(keep) < hz:                                   # under a second of calibrated samples: nothing to judge
        return [], [], skipped, []
    span = keep[-1][0] - keep[0][0]
    if hz > 30 and len(keep) > 1 and span > 0:       # 0.4.2 raw capture: the label is nominal, the phone sets the rate
        hz = (len(keep) - 1) * 1000.0 / span
    t = [t0 + s[0] for s in keep]
    lon = [float(s[1]) for s in keep]
    lean = [float(s[3]) for s in keep]
    r = _per30(hz)
    dm = _median3([max(0.0, -v) for v in lon], r)       # deceleration, spikes removed, steps kept
    am = _median3([max(0.0, v) for v in lon], r)        # acceleration
    ds = _mean5(dm, r)
    ls = _mean5([abs(v) for v in lean], r)
    c = TB
    events = []
    for a, z in _runs([v >= c['brake_on_g'] for v in ds], 2 * r):
        if events and a <= events[-1]['i1']:
            continue
        ev = _brake_event(t, dm, ds, lean, a, z, hz)
        if ev is not None:
            events.append(ev)
    corners = []
    for a, z in _runs([v >= c['corner_lean_deg'] for v in ls], int(round(c['corner_min_s'] * hz))):
        while a > 0 and ls[a - 1] >= c['lean_on_deg']:
            a -= 1
        while z + 1 < len(ls) and ls[z + 1] >= c['lean_on_deg']:
            z += 1
        if corners and a <= corners[-1]['i1']:
            continue
        ia = max(range(a, z + 1), key=lambda i: ls[i])
        co = {'i0': a, 'i1': z, 't': t[ia], 'apex_lean': round(ls[ia], 1), 'turn_in_t': t[a]}
        before = [e for e in events if e['i0'] < ia and e['iz'] >= a - int(2 * hz)]
        ev = before[-1] if before else None
        co['braked'] = ev is not None
        if ev is not None:
            ev['corner'] = True
            co['trail'] = ev['iz'] > a
            span = max(1, ia - a)
            ev['trail'] = co['trail']
            ev['trail_into_lean'] = round(max(0.0, min(1.5, (ev['iz'] - a) / span)), 2)
            # eased: still braking at turn-in, and less by the time the lean is half built (the safer pattern;
            # firm braking into the lean is no fault). None when the brake was already off at turn-in.
            ih = next((i for i in range(a, ia + 1) if ls[i] >= 0.5 * ls[ia]), ia)
            ev['eased'] = co['eased'] = (dm[ih] <= c['eased_ratio'] * dm[a]) if dm[a] > c['zero_g'] else None
        # (4) drive out after the apex: the rise to its peak while the lean falls
        after = range(ia, min(len(am), z + int(1.5 * hz)))
        dpk = max((am[i] for i in after), default=0.0)
        co['drive'] = None
        if dpk >= c['drive_min_peak_g']:
            ipk = max(after, key=lambda i: am[i])
            win = range(ia + 1, next((i for i in range(ia, ipk + 1) if am[i] >= 0.5 * dpk), ipk) + 1)
            rises = [(am[i] - am[max(ia, i - r)]) / dpk for i in win]                 # the rise over 1/30 s
            step = any(am[i] - min(am[max(ia, i - 2 * r):i] or [am[i]]) >= c['drive_step'] * dpk for i in win)
            co['drive'] = {'peak_g': round(dpk, 3), 'max_rise_share': round(max(rises), 3) if rises else 0.0,
                           'step': step, 'lean_falling': ls[ipk] < ls[ia] - 3.0,
                           'smooth': not step and (not rises or max(rises) <= c['smooth_max_drop']
                                                   or max(rises) * dpk <= c['drive_min_step_g'])}
            co['drive']['t'] = t[ipk]
        # coast gap: after the brake is off, at lean, before any throttle
        co['coast_s'] = 0.0
        if ev is not None:
            i = ev['iz']
            j = next((k for k in range(i, min(len(am), z + 1)) if am[k] > c['zero_g']), None)
            if j is not None and abs(lean[i]) >= c['lean_on_deg']:
                co['coast_s'] = round((t[j] - t[i]) / 1000.0, 2)
        co['coast_gap'] = co['coast_s'] >= c['coast_s']
        corners.append(co)
    issues = []
    for e in events:
        if e['pogo']:
            issues.append(('pogo', e['release_t'], e['release_lean'], e['peak_g']))
        elif e['abrupt_release']:
            issues.append(('abrupt release', e['release_t'], e['release_lean'], e['peak_g']))
        if e['setup'] is False:
            issues.append(('grab', e['t'], e['lean_at_peak'], e['peak_g']))
    for co in corners:
        if co['drive'] and co['drive']['step']:
            issues.append(('abrupt drive', co['drive']['t'], co['apex_lean'], co['drive']['peak_g']))
        if co['coast_gap']:
            issues.append(('coast gap', co['t'], co['apex_lean'], None))
    worst = [{'kind': k, 't': int(tt), 'lean_deg': ln, 'peak_g': pk, 'where': _where(rows, tt)}
             for k, tt, ln, pk in issues]
    return events, corners, skipped, worst


def _share(n, d):
    return round(100.0 * n / d) if d else None


def trail_braking(chunks, rows=(), now_ms=None):
    """The trail-braking part of the ride character from the ride's 30 Hz chunks (None when there are none).
    ``now_ms``: mid-ride, how old the newest chunk is (``newest_age_s``, and a caveat)."""
    if not chunks:
        return None
    runs = runs_of(chunks)
    events, corners, worst, skipped, samples = [], [], [], 0, 0
    for b in runs:
        samples += len(b['s'])
        e, c, s, w = _analyse_run(b, rows)
        events += e
        corners += c
        skipped += s
        worst += w
    setups = [e for e in events if e['setup'] is not None]
    trailed = [c for c in corners if c['braked']]
    drives = [c for c in corners if c['drive']]
    pogo = sum(1 for e in events if e['pogo'])
    eased = [c for c in trailed if c['trail'] and c.get('eased') is not None]
    newest = max(c['t0'] + c['s'][-1][0] for c in chunks if c['s'] and _num(c['s'][-1][0])) if samples else None
    age = round(max(0.0, now_ms - newest) / 1000.0) if now_ms is not None and newest is not None else None
    out = {
        'chunks': len(chunks), 'runs': len(runs), 'samples': samples, 'skipped_uncal': skipped,
        'corners': len(corners), 'braking_events': len(events),
        'setup_present_pct': _share(sum(1 for e in setups if e['setup']), len(setups)),
        'smooth_tail_pct': _share(sum(1 for e in events if e['smooth_tail']), len(events)),
        'pogo_count': pogo,
        'abrupt_release_count': sum(1 for e in events if e['pogo'] or e['abrupt_release']),
        'trail_present_pct': _share(sum(1 for c in trailed if c['trail']), len(trailed)),
        'eased_into_lean_pct': _share(sum(1 for c in eased if c['eased']), len(eased)),
        'smooth_drive_pct': _share(sum(1 for c in drives if c['drive']['smooth']), len(drives)),
        'coast_gaps': sum(1 for c in corners if c['coast_gap']),
        'worst': sorted(worst, key=lambda w: (-_SEVERITY[w['kind']], w['t']))[:5],
        'events': [{k: v for k, v in e.items() if not k.startswith('i')} for e in events],
        'corner_list': [{k: v for k, v in c.items() if k not in ('i0', 'i1')} for c in corners],
        'newest_age_s': age, 'vs_usual': None,
        'defaults': dict(TB_DEFAULTS),
        'caveats': ['all deceleration counts (the phone cannot tell the brake from engine braking or a hill)',
                    'the phone mount\'s calibration limits the lean and G values'],
    }
    if skipped:
        out['caveats'].append(f'{skipped} samples before the calibration settled were skipped')
    if age is not None and age <= 3600:
        out['caveats'].append(f'mid-ride: the newest 30 Hz data is {age} s old (the phone sends it about every 30 s)')
    out['notes_braking'], out['notes_corners'] = _trail_notes(out, setups, trailed, drives, eased)
    out['notes'] = out['notes_braking'] + out['notes_corners']
    return out


_USUAL = (('setup_present_pct', 'set up the brakes before the main braking'),
          ('smooth_tail_pct', 'let the brake off gradually at the end'),
          ('eased_into_lean_pct', 'eased the brake off as the lean built'),
          ('trail_present_pct', 'trailed the brake into the corner'),
          ('smooth_drive_pct', 'picked up the throttle smoothly'))


def trail_usual(logs, exclude=()):
    """The rider's usual trail-braking shares: medians over their other rides with 30 Hz data (latest 20), or None
    with fewer than usual_min_rides of them."""
    ex = {os.path.abspath(p) for p in exclude}
    found = []
    for p in sorted(logs, reverse=True):
        if os.path.abspath(p) in ex or not os.path.exists(hz30_path(p)):
            continue
        tb = trail_braking(read_hz30([p]))
        if tb is not None and (tb['braking_events'] or tb['corners']):
            found.append(tb)
        if len(found) >= BASELINE_MAX:
            break
    if len(found) < TB['usual_min_rides']:
        return None
    usual = {'rides': len(found)}
    for k, _ in _USUAL:
        vals = [t[k] for t in found if t[k] is not None]
        usual[k] = statistics.median(vals) if vals else None
    return usual


def compare_trail(out, usual):
    """Shares against the rider's own usual: words, not numbers ('more often than usual', ...), and a note."""
    if out is None:
        return out
    if usual is None:
        out['caveats'].append(f"fewer than {TB['usual_min_rides']} of the rider's own rides have 30 Hz data: no "
                              'comparison with their own rides yet')
        return out
    vs, said = {'rides': usual['rides']}, []
    for k, words in _USUAL:
        a, b = out.get(k), usual.get(k)
        if a is None or b is None:
            vs[k] = None
            continue
        d = a - b
        vs[k] = ('more often than usual' if d >= TB['usual_diff_pct'] else
                 'less often than usual' if d <= -TB['usual_diff_pct'] else 'about as usual')
        if vs[k] != 'about as usual':
            said.append(f'{words} {vs[k]}')
    out['vs_usual'] = vs
    out['notes_braking'].append('against your own rides: ' + ('; '.join(said) if said else 'about as usual'))
    out['notes'] = out['notes_braking'] + out['notes_corners']
    return out


def _trail_notes(o, setups, trailed, drives, eased=()):
    """Plain words for the Ride Summary (no raw numbers beyond counts) -> (braking notes for the whole ride, corner
    notes). R5: the squeeze-on and the release are about every braking event, straight or leaned; trailing, easing
    into the lean, the drive out and coast gaps are about corners only."""
    braking, corners = [], []
    if not o['braking_events'] and not o['corners']:
        return ['no braking or cornering in the 30 Hz data to judge'], []
    if setups:
        n = sum(1 for e in setups if e['setup'])
        braking.append(f'set up the brakes with a light first squeeze before the main braking in {n} of {len(setups)} '
                       'braking events' + ('' if n == len(setups) else
                                           '; the other one went' if len(setups) - n == 1 else '; the others went')
                       + ('' if n == len(setups) else ' straight to the main braking (a grab)'))
    if o['braking_events']:
        n = sum(1 for e in o['events'] if e['smooth_tail'])
        braking.append(f'let the brake off gradually at the end in {n} of {o["braking_events"]}')
    k, p = o['abrupt_release_count'], o['pogo_count']
    if k:
        braking.append(f'{k} time{"s" if k != 1 else ""} the brake came off abruptly, all at once from about half the '
                       'braking' + ('' if not p else ', while leaned (this unsettles the bike most)' if p == k else
                                    f'; {p} of them while leaned, which unsettles the bike most'))
    if trailed:
        n = sum(1 for c in trailed if c['trail'])
        corners.append(f'still trailing the brake after turning in on {n} of {len(trailed)} corners braked for')
    if eased:
        n = sum(1 for c in eased if c['eased'])
        if n == len(eased):
            corners.append(f'eased the brake off as the lean built on all {n} of the corners braked into (the safer '
                           'pattern)' if n > 1 else 'eased the brake off as the lean built into the corner (the safer '
                           'pattern)')
        elif n == 0:
            corners.append('in the corners the braking stayed firm as the lean built, which is fine; easing off as the '
                           'lean builds is the safer habit')
        else:
            corners.append(f'eased the brake off as the lean built on {n} of {len(eased)} corners braked into; on the '
                           'rest the braking stayed firm into the lean, which is fine, but easing off as the lean '
                           'builds is the safer habit')
    if drives:
        n = sum(1 for c in drives if c['drive']['smooth'])
        corners.append(f'picked up the throttle smoothly out of {n} of {len(drives)} corners')
    if o['coast_gaps']:
        corners.append(f'{o["coast_gaps"]} corner{"s" if o["coast_gaps"] != 1 else ""} had a coast at lean (neither '
                       'brake nor throttle) between the release and the drive')
    return braking, corners


def ride_logs(rides_dir):
    """The 1 Hz ride logs in a rides folder (never the ``.hz30.jsonl`` files or any other ``<ride>.<x>.jsonl``)."""
    if not rides_dir or not os.path.isdir(rides_dir):
        return []
    return [os.path.join(rides_dir, n) for n in sorted(os.listdir(rides_dir))
            if n.endswith('.jsonl') and '.' not in n[:-6]]


def ride_character(paths, rides_dir=None, now_ms=None):
    """features + character for one ride (one path or a session's logs), its baseline from ``rides_dir``. Works
    mid-ride: the trail braking is judged on the 30 Hz chunks received so far."""
    if isinstance(paths, (str, bytes, os.PathLike)):
        paths = [paths]
    feat = features(paths)
    logs = ride_logs(rides_dir)
    base = baseline(logs, exclude=paths)
    out = character(feat, base)
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    tb = trail_braking(read_hz30(paths), read_records(paths), now_ms=now_ms)     # R4-2b
    # R5: the key is 'braking' (was trail_braking): the squeeze-on and release are judged on every braking event
    out['braking'] = compare_trail(tb, trail_usual(logs, exclude=paths)) if tb is not None else None
    if out['braking'] is None and out['label'] != 'too short':
        out['caveats'].append('no 30 Hz data next to this ride log: braking not assessed '
                              '(the page records it from round 4 on)')
    out['ride'] = {'logs': [str(os.path.abspath(p)) for p in paths], 'records': feat.get('records'),
                   't_start': feat.get('t_start'), 't_end': feat.get('t_end'),
                   'duration_s': feat.get('duration_s'), 'moving_s': feat.get('moving_s'),
                   'distance_km': feat.get('distance_km')}
    out['features'] = {k: feat.get(k) for k in FEATURES}
    out['generated'] = int(time.time() * 1000)
    return out
