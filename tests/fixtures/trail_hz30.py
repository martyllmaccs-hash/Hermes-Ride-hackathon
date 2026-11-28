"""R4-2b fixtures: synthetic continuous 30 Hz streams (the page's RideHz30 chunk format) for the trail-braking
analysis.

    python3 tests/fixtures/trail_hz30.py      # rewrites tests/fixtures/trail_<kind>.hz30.jsonl

One stream per file, one corner (or none) per stream, cut into chunks of at most 30 s like the page does. Sample: [t_ms_offset, lon_g, lat_g, lean_deg, pitch_dps, yaw_dps];
lon_g negative = deceleration. Kinds:
  good      light set-up (0.1 G for 0.3 s), main rise to 0.5 G, trail 0.5 -> 0.05 G while the lean rises to 30 deg,
            a gradual tail 0.05 -> 0, maintenance throttle +0.04 G at the apex, then the drive out as the lean falls
  hard      the same shape at 1.0 G peak with a 0.1 s main rise (peak G and rise speed are never faults)
  grab      no set-up: 0 -> 0.5 G in one sample
  pogo      the release goes from 0.25 G (50 % of peak) to 0 in one sample at 20 deg of lean
  coast     the release ends at lean, then 1 s with neither brake nor throttle before the drive
  leaned    hard braking held at the peak while the lean rises to 25 deg, then a gradual release at lean (no fault:
            hard braking leaned in is fine; it just is not the "easing as the lean builds" pattern)
  straight_good     R5: an upright stop, no corner: the same set-up, then a gradual release to 0 while upright
  straight_release  R5: an upright stop whose release goes from 50 % of peak to 0 in one sample (abrupt, upright)
  leaned_grab       R5: braking that starts already leaned (20 deg, mid-corner) with no set-up: 0 -> 0.3 G at once
  noisy     20 s upright with +-0.06 G vibration: no braking event, no corner
  good_noisy  good with +-0.03 G vibration on top
"""
import json
import math
import os
import random

HZ = 30
DT = 1.0 / HZ
T0 = 1794000100000           # a synthetic epoch ms (no real ride)
V_MS = 20.0                  # speed for the yaw rate of a coordinated turn


def _yaw(lean):
    return math.degrees(9.81 * math.tan(math.radians(abs(lean))) / V_MS) * (1 if lean >= 0 else -1)


def _segments(kind):
    """[(seconds, lon_start, lon_end, lean_start, lean_end)], linear in each segment (lon in G, + = accelerating)."""
    peak = 1.0 if kind == 'hard' else 0.5
    rise = 0.1 if kind == 'hard' else 0.3
    pre = [(1.0, 0.0, 0.0, 0, 0)]
    if kind in ('straight_good', 'straight_release'):
        setup = 0.2 * peak
        brake = [(0.1, 0.0, -setup, 0, 0), (0.3, -setup, -setup, 0, 0), (rise, -setup, -peak, 0, 0),
                 (1.0, -peak, -peak, 0, 0)]
        if kind == 'straight_good':
            end = [(1.2, -peak, -0.1 * peak, 0, 0), (0.4, -0.1 * peak, 0.0, 0, 0)]
        else:
            end = [(0.8, -peak, -0.5 * peak, 0, 0), (DT, 0.0, 0.0, 0, 0)]
        return pre + brake + end + [(1.5, 0.0, 0.0, 0, 0)]
    if kind == 'leaned_grab':
        g = 0.3
        return [(1.0, 0.0, 0.0, 0, 20), (1.0, 0.0, 0.0, 20, 20), (DT, -g, -g, 20, 20), (0.6, -g, -g, 20, 20),
                (0.8, -g, 0.0, 20, 20), (0.5, 0.0, 0.04, 20, 20), (1.5, 0.04, 0.25, 20, 0), (1.5, 0.25, 0.0, 0, 0)]
    if kind == 'grab':
        brake = [(DT, -peak, -peak, 0, 0), (1.3 - DT, -peak, -peak, 0, 0)]
    else:
        setup = 0.2 * peak
        brake = [(0.1, 0.0, -setup, 0, 0), (0.3, -setup, -setup, 0, 0), (rise, -setup, -peak, 0, 0),
                 (1.0, -peak, -peak, 0, 0)]
    if kind == 'leaned':
        trail = [(1.0, -peak, -peak, 0, 25), (0.8, -peak, 0.0, 25, 25), (DT, 0.04, 0.04, 25, 25),
                 (1.0, 0.04, 0.04, 25, 25)]
    elif kind == 'pogo':
        trail = [(0.8, -peak, -0.5 * peak, 0, 20), (DT, 0.0, 0.0, 20, 20), (0.5, 0.0, 0.04, 20, 25),
                 (1.0, 0.04, 0.04, 25, 25)]
    elif kind == 'coast':
        trail = [(1.2, -peak, -0.1 * peak, 0, 25), (0.4, -0.1 * peak, 0.0, 25, 25), (1.0, 0.0, 0.0, 25, 25)]
    else:
        trail = [(1.2, -peak, -0.1 * peak, 0, 30), (0.4, -0.1 * peak, 0.0, 30, 30), (DT, 0.04, 0.04, 30, 30),
                 (1.0, 0.04, 0.04, 30, 30)]
    lean_apex = trail[-1][4]
    drive = [(1.5, 0.04, 0.25, lean_apex, 0), (1.5, 0.25, 0.0, 0, 0)]
    return pre + brake + trail + drive


def chunks(s, t0=T0, chunk_ms=30000):
    """A stream [[t_ms_offset, ...]] -> the page's chunks (each under chunk_ms, offsets from its own t0)."""
    out, cur = [], None
    for x in s:
        t = t0 + x[0]
        if cur is None or t - cur['t0'] >= chunk_ms:
            cur = {'kind': 'hz30', 't0': t, 'hz': HZ, 'motion_ms': 16.7, 'uncal': 0, 's': []}
            out.append(cur)
        cur['s'].append([t - cur['t0']] + x[1:])
    for c in out:
        c['t'] = c['t0'] + c['s'][-1][0]
    return [{k: c[k] for k in ('kind', 't0', 't', 'hz', 'motion_ms', 'uncal', 's')} for c in out]


def stream(kind, seed=7):
    rnd = random.Random(seed)
    s, t = [], 0.0
    if kind == 'noisy':
        for i in range(int(20 * HZ)):
            lon = rnd.uniform(-0.06, 0.06)
            lean = rnd.uniform(-1.0, 1.0)
            s.append([round(i * 1000 / HZ), round(lon, 3), 0.0, round(lean, 1), 0.0, round(rnd.uniform(-1, 1), 1)])
        return s
    noise = 0.03 if kind == 'good_noisy' else 0.0
    base = 'good' if kind == 'good_noisy' else kind
    i = 0
    for dur, l0, l1, a0, a1 in _segments(base):
        n = max(1, int(round(dur * HZ)))
        for k in range(n):
            f = (k + 1) / n if n > 1 else 1.0
            lon = l0 + (l1 - l0) * f
            lean = a0 + (a1 - a0) * f
            if noise:
                lon += rnd.uniform(-noise, noise)
            s.append([round(i * 1000 / HZ), round(lon, 3), 0.0, round(lean, 1), 0.0, round(_yaw(lean), 1)])
            i += 1
    return s


def make(kind, seed=7):
    """The fixture: the stream of one kind as the page's chunks."""
    return chunks(stream(kind, seed))


KINDS = ('good', 'hard', 'grab', 'pogo', 'coast', 'leaned', 'noisy', 'good_noisy',
         'straight_good', 'straight_release', 'leaned_grab')


def path(kind):
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), f'trail_{kind}.hz30.jsonl')


if __name__ == '__main__':
    for k in KINDS:
        with open(path(k), 'w', encoding='utf-8') as f:
            f.write(''.join(json.dumps(c, separators=(',', ':')) + '\n' for c in make(k)))
        print(path(k))
