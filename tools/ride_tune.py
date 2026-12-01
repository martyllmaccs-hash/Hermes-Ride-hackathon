#!/usr/bin/env python3
"""Live tuning for Ride (round 6): the mic gate's loud threshold (VAD) and the wake word's threshold, in small steps,
mid-ride, with no code change and no gateway restart.

    ride_tune.py vad up|down|set <dB>     up = stricter (+3 dB: needs a louder voice, ignores more wind)
    ride_tune.py wake up|down|set <0..1>  up = more sensitive (-0.05: wakes more easily, more false wakes)
    ride_tune.py floor up|down|set <dB>|off  R8: adaptive VAD, loud = noise floor + this margin (off = the speed rule);
                                          up = stricter (+1 dB); the first up switches it on at 6 dB, under 3 is off
    ride_tune.py show                     config values, live overrides, values in use
    ride_tune.py reset                    drop every override (back to the config values)

It writes ``tune.json`` in the plugin's data folder (beside ``logs/``); the running Ride server picks it up within a
second, pushes it to the phone and logs a ``tune`` event (the phone answers with a ``tuned`` event). Overrides
survive a restart until ``reset``. To make a value the default, set it in config.yaml
(``platforms.ride.extra.mic_base_db`` / ``wake_threshold`` / ``vad_floor_db``) and run ``reset``."""
import argparse
import json
import os
import sys

KEYS = {'vad': ('mic_base_db', 3.0, -70.0, -5.0, +1),       # name -> (tune key, step, low, high, sign of "up")
        'wake': ('wake_threshold', 0.05, 0.05, 0.9, -1),
        'floor': ('vad_floor_db', 1.0, 0.0, 20.0, +1)}
DEFAULTS = {'mic_base_db': -38.0, 'wake_threshold': 0.25, 'vad_floor_db': 0.0}
FLOOR_START, FLOOR_MIN = 6.0, 3.0      # R8: the margin the first 'floor up' switches on at; a smaller margin means off


def default_dir():
    home = os.environ.get('HERMES_HOME') or os.path.expanduser('~/.hermes')   # Hermes's own default home
    return os.path.join(home, 'plugin-data', 'hermes-ride')


def read(path):
    try:
        with open(path) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def write(path, d):
    tmp = path + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(d, f)
    os.replace(tmp, path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=(__doc__ or '').split('\n\n')[0])
    ap.add_argument('--dir', default=default_dir(), help='the plugin data folder (default: %(default)s)')
    ap.add_argument('what', choices=['vad', 'wake', 'floor', 'show', 'reset'])
    ap.add_argument('how', nargs='?', choices=['up', 'down', 'set', 'off'])
    ap.add_argument('value', nargs='?', type=float)
    a = ap.parse_args(argv)
    tune_path = os.path.join(a.dir, 'tune.json')
    state = read(os.path.join(a.dir, 'tune_state.json'))
    config = {**DEFAULTS, **(state.get('config') or {})}
    effective = {**config, **(state.get('effective') or {})}
    over = read(tune_path)
    if a.what == 'show':
        print(json.dumps({'config': config, 'overrides': over, 'in_use': effective}))
        return 0
    if a.what == 'reset':
        try:
            os.remove(tune_path)
        except FileNotFoundError:
            pass
        print('overrides removed: back to ' + json.dumps(config))
        return 0
    if a.how == 'off' and a.what == 'floor':
        a.how, a.value = 'set', 0.0
    if a.how is None or a.how == 'off' or (a.how == 'set') != (a.value is not None):
        ap.error('say up, down, or set <value>' + (' (or off)' if a.what == 'floor' else ''))
    key, step, lo, hi, up = KEYS[a.what]
    # the last written override wins over tune_state.json, which the server rewrites only once it has read the file
    now = float(over[key]) if isinstance(over.get(key), (int, float)) else float(effective[key])
    new = a.value if a.how == 'set' else now + (step * up if a.how == 'up' else -step * up)
    if key == 'vad_floor_db':
        if a.how == 'up' and now < FLOOR_MIN:
            new = FLOOR_START                     # off -> on at the starting margin
        elif new < FLOOR_MIN:
            new = 0.0                             # under 3 dB is off
    new = round(max(lo, min(hi, new)), 3)
    over[key] = new
    os.makedirs(a.dir, exist_ok=True)
    write(tune_path, over)
    off = key == 'vad_floor_db' and new == 0
    print(f'{key}: {now:g} -> {new:g}' + (' (off: the speed rule)' if off else ' (at the limit)' if new in (lo, hi) else ''))
    return 0


if __name__ == '__main__':
    sys.exit(main())
