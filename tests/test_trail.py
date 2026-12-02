"""Round 4, package 2 (R4-2b: the whole ride at 30 Hz, no bursts): trail braking from the page's continuous 30 Hz
stream. The capture (static/telemetry.js RideHz30) is tested in tests/hz30_test.js; here the server side (chunks
accepted next to the 1 Hz log as <ride>.hz30.jsonl, malformed ones dropped) and the analysis in ride_character.py
(pure stdlib) on synthetic streams (tests/fixtures/trail_hz30.py). Feedback only in the Ride Summary or when the
rider asks (mid-ride, on the chunks received so far); the faults are an abrupt application and an abrupt release."""
import time
import asyncio
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'fixtures'))
import ride_character as rc  # noqa: E402
import ride_telemetry as rt  # noqa: E402
import trail_hz30 as tb  # noqa: E402
from harness import FakeAgent, Phone, read_jsonl, start_core, stop_core, tmpdir  # noqa: E402


def load(kind):
    with open(tb.path(kind), encoding='utf-8') as f:
        return [json.loads(line) for line in f if line.strip()]


def analyse(*kinds, rows=None):
    return rc.trail_braking([c for k in kinds for c in load(k)], rows or [])


class Fixtures(unittest.TestCase):
    def test_the_committed_fixtures_are_what_the_generator_makes(self):
        for k in tb.KINDS:
            self.assertEqual(load(k), json.loads(json.dumps(tb.make(k))), k)

    def test_chunks_are_the_pages_format(self):
        for c in load('noisy'):
            self.assertEqual((c['kind'], c['hz']), ('hz30', 30))
            self.assertLess(c['s'][-1][0], 30000)


class WholeRide(unittest.TestCase):
    """R5 (the rider, 28 Nov): "good braking without abrupt initial application and release is for ALL riding not just
    cornering." The squeeze-on and the release are judged on every braking event, leaned or not; lean is context, and
    an abrupt release while leaned (a pogo) ranks worse than one upright."""

    def test_a_grab_that_starts_already_leaned_is_judged(self):
        out = analyse('leaned_grab')
        (ev,) = out['events']
        self.assertIs(ev['setup'], False)
        self.assertGreaterEqual(ev['setup_lean'], 15)
        self.assertEqual(out['setup_present_pct'], 0)
        self.assertIn('grab', [w['kind'] for w in out['worst']])

    def test_an_abrupt_release_on_the_straight_is_named_in_the_notes(self):
        out = analyse('straight_release')
        self.assertEqual((out['corners'], out['abrupt_release_count'], out['pogo_count']), (0, 1, 0))
        self.assertEqual([w['kind'] for w in out['worst']], ['abrupt release'])
        self.assertTrue(any('abruptly' in n for n in out['notes_braking']), out['notes_braking'])

    def test_lean_makes_an_abrupt_release_rank_worse(self):
        out = rc.trail_braking(tb.chunks(tb.stream('straight_release') + [
            [x[0] + 20000] + x[1:] for x in tb.stream('pogo')]), [])
        self.assertEqual((out['abrupt_release_count'], out['pogo_count']), (2, 1))
        self.assertEqual([w['kind'] for w in out['worst']][:2], ['pogo', 'abrupt release'])
        self.assertTrue(any('1 of them while leaned' in n for n in out['notes_braking']), out['notes_braking'])

    def test_a_smooth_upright_stop_has_braking_notes_and_no_corner_notes(self):
        out = analyse('straight_good')
        self.assertEqual((out['braking_events'], out['corners'], out['worst']), (1, 0, []))
        self.assertTrue(out['notes_braking'])
        self.assertEqual(out['notes_corners'], [])
        self.assertEqual(out['notes'], out['notes_braking'] + out['notes_corners'])

    def test_corner_notes_stay_in_the_corner_list(self):
        out = analyse('good')
        self.assertTrue(any('corner' in n for n in out['notes_corners']), out['notes_corners'])
        self.assertFalse(any('corner' in n for n in out['notes_braking']), out['notes_braking'])


class Phases(unittest.TestCase):
    def test_a_good_trail(self):
        out = analyse('good')
        self.assertEqual((out['corners'], out['braking_events'], out['pogo_count'], out['coast_gaps']), (1, 1, 0, 0))
        self.assertEqual((out['setup_present_pct'], out['smooth_tail_pct'], out['trail_present_pct'],
                          out['smooth_drive_pct']), (100, 100, 100, 100))
        self.assertEqual(out['worst'], [])
        (ev,) = out['events']
        self.assertTrue(ev['setup'])
        self.assertGreaterEqual(ev['setup_s'], 0.1)
        self.assertGreaterEqual(ev['tail_s'], 0.15)
        self.assertLessEqual(ev['max_drop_share'], 0.15)
        self.assertTrue(ev['trail'])
        self.assertGreater(ev['trail_into_lean'], 0.5)          # braking still on well into the lean
        self.assertIsInstance(out['notes'], list)
        self.assertTrue(out['notes'])

    def test_peak_g_and_a_fast_main_rise_are_never_faults(self):
        out = analyse('hard')
        self.assertEqual(out['worst'], [])
        self.assertEqual((out['setup_present_pct'], out['smooth_tail_pct'], out['pogo_count']), (100, 100, 0))
        self.assertAlmostEqual(out['events'][0]['peak_g'], 1.0, places=2)

    def test_a_grab_has_no_set_up(self):
        out = analyse('grab')
        self.assertEqual(out['braking_events'], 1)
        self.assertEqual(out['setup_present_pct'], 0)
        self.assertFalse(out['events'][0]['setup'])
        self.assertEqual(out['worst'][0]['kind'], 'grab')

    def test_a_pogo_release_50_percent_to_0_at_lean(self):
        out = analyse('pogo')
        self.assertEqual(out['pogo_count'], 1)
        self.assertEqual(out['smooth_tail_pct'], 0)
        w = out['worst'][0]
        self.assertEqual(w['kind'], 'pogo')
        self.assertGreaterEqual(w['lean_deg'], 15)
        self.assertGreaterEqual(out['events'][0]['max_drop_share'], 0.4)
        self.assertTrue(any('abrupt' in n or 'all at once' in n for n in out['notes']), out['notes'])

    def test_a_coast_gap_between_release_and_drive(self):
        out = analyse('coast')
        self.assertEqual(out['coast_gaps'], 1)
        c = out['corner_list'][0]
        self.assertAlmostEqual(c['coast_s'], 1.15, delta=0.15)     # 1 s of nothing plus the tail's last bit under 0.02 G
        self.assertEqual(out['pogo_count'], 0)

    def test_noisy_vibration_is_no_event(self):
        out = analyse('noisy')
        self.assertEqual((out['braking_events'], out['corners'], out['pogo_count']), (0, 0, 0))

    def test_vibration_on_a_good_trail_does_not_make_it_bad(self):
        out = analyse('good_noisy')
        self.assertEqual((out['braking_events'], out['corners'], out['pogo_count']), (1, 1, 0))
        self.assertEqual(out['setup_present_pct'], 100)

    def test_hard_braking_while_leaned_is_no_fault_and_easing_is_noted_as_safer(self):
        out = analyse('leaned')
        self.assertEqual((out['braking_events'], out['corners'], out['pogo_count']), (1, 1, 0))
        self.assertEqual(out['worst'], [])                        # hard braking leaned in is not a fault
        self.assertEqual(out['eased_into_lean_pct'], 0)
        self.assertFalse(out['events'][0]['eased'])
        good = analyse('good')
        self.assertEqual(good['eased_into_lean_pct'], 100)
        self.assertTrue(any('eas' in n and 'safer' in n for n in good['notes']), good['notes'])
        self.assertFalse(any('fault' in n or 'too hard' in n for n in out['notes']), out['notes'])

    def test_no_absolute_scale_in_the_notes(self):
        for k in ('good', 'hard', 'grab', 'pogo', 'leaned'):
            for n in analyse(k)['notes']:
                self.assertNotRegex(n, r'\d+(\.\d+)? ?(G|g\b|m/s)', (k, n))

    def test_an_event_across_a_chunk_boundary_is_judged_once(self):
        whole = analyse('pogo')
        s = tb.stream('pogo')
        cut = next(i for i, x in enumerate(s) if x[1] <= -0.45)           # inside the main braking
        split = tb.chunks(s, chunk_ms=s[cut][0])
        self.assertGreater(len(split), 1)
        out = rc.trail_braking(split, [])
        for k in ('braking_events', 'corners', 'pogo_count', 'setup_present_pct', 'smooth_tail_pct'):
            self.assertEqual(out[k], whole[k], k)

    def test_a_gap_in_the_stream_splits_it(self):
        s = tb.stream('good')
        a, b = tb.chunks(s[:60]), tb.chunks([[x[0] + 5000] + x[1:] for x in s[60:]], t0=tb.T0)
        out = rc.trail_braking(a + b, [])
        self.assertEqual(out['runs'], 2)
        self.assertEqual(out['chunks'], 2)

    def test_several_streams_are_counted_together_and_the_worst_first(self):
        chunks = []
        for i, k in enumerate(('good', 'grab', 'pogo', 'coast')):
            chunks += tb.chunks(tb.stream(k), t0=tb.T0 + i * 60000)
        out = rc.trail_braking(chunks, [])
        self.assertEqual((out['braking_events'], out['corners'], out['pogo_count']), (4, 4, 1))
        self.assertEqual(out['setup_present_pct'], 75)
        self.assertEqual([w['kind'] for w in out['worst']][:2], ['pogo', 'grab'])
        self.assertLessEqual(len(out['worst']), 5)

    def test_uncalibrated_samples_are_skipped(self):
        (b,) = load('good')
        b = dict(b, s=[[s[0], None, None, None, None, s[5]] if i < 60 else s for i, s in enumerate(b['s'])], uncal=60)
        out = rc.trail_braking([b], [])
        self.assertEqual(out['skipped_uncal'], 60)
        self.assertEqual(out['braking_events'], 1)

    def test_worst_events_carry_the_time_and_a_rough_location(self):
        (b,) = load('pogo')
        rows = [{'t': b['t0'] + i * 1000, 'lat': -36.712345, 'lon': 146.912345} for i in range(10)]
        w = rc.trail_braking([b], rows)['worst'][0]
        self.assertTrue(b['t0'] <= w['t'] <= b['t'])
        self.assertEqual(w['where'], {'lat': -36.712, 'lon': 146.912})

    def test_the_open_points_are_marked_as_defaults_to_tune(self):
        out = analyse('good')
        d = out['defaults']
        for k in ('trail_may_end', 'maintenance_throttle_g', 'deceleration', 'feedback'):
            self.assertIn(k, d)
        self.assertIn('default, to tune', open(os.path.join(ROOT, 'ride_character.py'), encoding='utf-8').read())

    def test_no_stream_is_none(self):
        self.assertIsNone(rc.trail_braking([], []))

    def test_mid_ride_says_how_old_the_newest_chunk_is(self):
        (c,) = load('good')
        out = rc.trail_braking([c], [], now_ms=c['t'] + 45000)
        self.assertEqual(out['newest_age_s'], 45)
        self.assertTrue(any('45 s old' in x for x in out['caveats']), out['caveats'])
        self.assertIsNone(rc.trail_braking([c], [])['newest_age_s'])


def at_60hz(chunks):
    """The same ride as the page records it since 1 Dec: 60 Hz (a sample between each pair, linearly in between)."""
    out = []
    for c in chunks:
        s, xs = [], c['s']
        for k, x in enumerate(xs):
            s.append(list(x))
            if k + 1 < len(xs):
                y = xs[k + 1]
                s.append([(x[0] + y[0]) / 2.0] + [(p + q) / 2.0 if isinstance(p, (int, float)) and isinstance(q, (int, float))
                                                 else None for p, q in zip(x[1:], y[1:])])
        out.append(dict(c, hz=60, s=s))
    return out


def verdicts(tb):
    keys = ('braking_events', 'corners', 'pogo_count', 'abrupt_release_count', 'coast_gaps', 'setup_present_pct',
            'trail_present_pct', 'smooth_tail_pct', 'smooth_drive_pct', 'eased_into_lean_pct', 'notes')
    return {k: tb.get(k) for k in keys}


class SixtyHz(unittest.TestCase):
    """1 Dec: the page records at 60 Hz and the analysis runs at the rate it gets. The thresholds count time (1/30 s
    steps), so the same riding gets the same verdicts at 60 Hz as at 30 Hz."""
    def test_every_fixture_gets_the_same_verdicts_at_60hz(self):
        for kind in tb.KINDS if hasattr(tb, 'KINDS') else ('good', 'grab', 'pogo'):
            with self.subTest(kind=kind):
                c30 = load(kind)
                a, b = rc.trail_braking(c30, []), rc.trail_braking(at_60hz(c30), [])
                self.assertIsNotNone(a)
                self.assertEqual(verdicts(b), verdicts(a))

    def test_a_60hz_label_is_nominal_the_measured_rate_counts(self):
        # review: raw capture delivers what the phone gives (Low Power: ~30 Hz). A '60' chunk at a real 30 Hz is judged
        # like the 30 Hz ride it is, not with windows half as long
        c30 = load('pogo')
        self.assertEqual(verdicts(rc.trail_braking([dict(c, hz=60) for c in c30], [])), verdicts(rc.trail_braking(c30, [])))

    def test_samples_per_thirtieth(self):
        self.assertEqual([rc._per30(h) for h in (30, 60, 100, 1)], [1, 2, 3, 1])


class RideCharacter(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.d = self._tmp.name
        self.log = os.path.join(self.d, 'ride-20261127-101010.jsonl')
        with open(self.log, 'w') as f:
            for i in range(400):
                f.write(json.dumps({'t': tb.T0 - 100000 + i * 1000, 'spd': 50.0, 'lon_g': 0.0, 'lean': 2.0,
                                    'cal': {'fwd': True, 'sign': 1}, 'lat': -36.7, 'lon': 146.9}) + '\n')

    def tearDown(self):
        self._tmp.cleanup()

    def test_the_stream_next_to_the_log_is_in_the_output(self):
        shutil.copy(tb.path('pogo'), self.log[:-6] + '.hz30.jsonl')
        out = rc.ride_character([self.log], self.d)
        self.assertEqual(out['braking']['pogo_count'], 1)
        self.assertEqual(out['baseline_rides'], 0)           # the hz30 file is not a ride of the baseline

    def test_no_stream_is_null_with_a_caveat(self):
        out = rc.ride_character([self.log], self.d)
        self.assertIsNone(out['braking'])
        self.assertTrue(any('30 Hz' in c for c in out['caveats']), out['caveats'])

    def test_the_baseline_never_reads_a_hz30_file_as_a_ride(self):
        shutil.copy(tb.path('good'), os.path.join(self.d, 'ride-20261126-090000.hz30.jsonl'))
        self.assertEqual(rc.ride_logs(self.d), [self.log])

    def _other_ride(self, name, kind):
        log = os.path.join(self.d, name + '.jsonl')
        shutil.copy(self.log, log)
        shutil.copy(tb.path(kind), log[:-6] + '.hz30.jsonl')

    def test_against_the_riders_own_rides(self):
        for i in range(3):
            self._other_ride(f'ride-2026112{i}-080000', 'good')
        shutil.copy(tb.path('grab'), self.log[:-6] + '.hz30.jsonl')
        tbo = rc.ride_character([self.log], self.d)['braking']
        self.assertEqual(tbo['vs_usual']['rides'], 3)
        self.assertEqual(tbo['vs_usual']['setup_present_pct'], 'less often than usual')
        self.assertTrue(any('than usual' in n for n in tbo['notes']), tbo['notes'])

    def test_too_few_own_rides_to_compare_is_a_caveat(self):
        self._other_ride('ride-20261120-080000', 'good')
        shutil.copy(tb.path('good'), self.log[:-6] + '.hz30.jsonl')
        tbo = rc.ride_character([self.log], self.d)['braking']
        self.assertIsNone(tbo['vs_usual'])
        self.assertTrue(any('own rides' in c for c in tbo['caveats']), tbo['caveats'])

    def test_mid_ride_on_the_chunks_received_so_far(self):
        shutil.copy(tb.path('good'), self.log[:-6] + '.hz30.jsonl')
        out = rc.ride_character([self.log], self.d)
        age = out['braking']['newest_age_s']
        self.assertAlmostEqual(age, time.time() - load('good')[-1]['t'] / 1000.0, delta=5)

    def test_the_cli_runs_mid_ride(self):
        import subprocess
        shutil.copy(tb.path('good'), self.log[:-6] + '.hz30.jsonl')
        r = subprocess.run([sys.executable, os.path.join(ROOT, 'tools', 'ride_character.py'), self.log,
                            '--rides-dir', self.d, '--json'], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)['braking']['braking_events'], 1)


class Server(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._tmp = tmpdir()
        self.tmp = self._tmp.name
        self.srv, self.core, _ = await start_core(self.tmp, None, FakeAgent(), ride_dir=os.path.join(self.tmp, 'rides'))
        self.phone = await Phone(str(self.srv.make_url('')).rstrip('/')).connect()

    async def asyncTearDown(self):
        await self.phone.close()
        await stop_core(self.srv, self.core)
        self._tmp.cleanup()

    def log(self, event):
        return [r for r in read_jsonl(os.path.join(self.tmp, 'logs', 'turns.jsonl')) if r.get('event') == event]

    async def test_chunks_go_to_a_sibling_file_and_the_ack_covers_them(self):
        good = dict(load('good')[0], ride='ride-x1')
        recs = [{'t': tb.T0 - 2000, 'spd': 40}, {'t': tb.T0 - 1000, 'spd': 41}]
        await self.phone.send({'t': 'telemetry', 'ride': 'ride-x1', 'batch': recs + [good]})
        ack = await self.phone.wait({'t': 'telemetry_ack'})
        self.assertEqual(ack['upto'], good['t'])
        rows = read_jsonl(os.path.join(self.tmp, 'rides', 'ride-x1.jsonl'))
        self.assertEqual([r['t'] for r in rows], [r['t'] for r in recs])     # the 1 Hz log unchanged
        (b,) = read_jsonl(os.path.join(self.tmp, 'rides', 'ride-x1.hz30.jsonl'))
        self.assertEqual((b['t0'], b['hz'], len(b['s'])), (good['t0'], 30, len(good['s'])))
        self.assertEqual(b['s'][5], good['s'][5])
        await self.phone.send({'t': 'telemetry', 'ride': 'ride-x1', 'batch': [good]})       # re-sent after a reconnect
        await self.phone.wait(lambda m: m.get('t') == 'telemetry_ack' and m is not ack, start=1)
        self.assertEqual(len(read_jsonl(os.path.join(self.tmp, 'rides', 'ride-x1.hz30.jsonl'))), 1)

    async def test_a_60hz_chunk_is_stored_with_its_rate(self):
        (c60,) = at_60hz(load('good'))
        c60 = dict(c60, ride='ride-x3', s=[[int(x[0])] + x[1:] for x in c60['s']])
        await self.phone.send({'t': 'telemetry', 'ride': 'ride-x3', 'batch': [c60]})
        await self.phone.wait({'t': 'telemetry_ack'})
        (b,) = read_jsonl(os.path.join(self.tmp, 'rides', 'ride-x3.hz30.jsonl'))
        self.assertEqual((b['hz'], len(b['s'])), (60, len(c60['s'])))
        self.assertEqual(self.log('dropped'), [])

    async def test_malformed_and_oversize_chunks_are_dropped_and_logged(self):
        (good,) = load('good')
        bad = [dict(good, hz=31), dict(good, s=[[0, 'x', 0, 0, 0, 0]]), dict(good, s=[[0, 0, 0]] * 3),
               dict(good, s=[[i * 9, 0, 0, 0, 0, 0] for i in range(3201)]),           # more samples than 30 s can hold
               dict(good, s=[[0, 0, 0, 0, 0, 0], [31000, 0, 0, 0, 0, 0]]),           # spans more than a chunk
               dict(good, s=[[0, 99.0, 0, 0, 0, 0]]), dict(good, t0='soon'),
               dict(good, s=[[5, 0, 0, 0, 0, 0], [1, 0, 0, 0, 0, 0]]), dict(good, kind='burst')]
        await self.phone.send({'t': 'telemetry', 'ride': 'ride-x2', 'batch': bad + [{'t': tb.T0, 'spd': 3}]})
        ack = await self.phone.wait({'t': 'telemetry_ack'})
        self.assertGreaterEqual(ack['upto'], tb.T0)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'rides', 'ride-x2.hz30.jsonl')))
        (d,) = self.log('dropped')
        self.assertEqual((d['reason'], d['n']), ('bad_hz30', 9))
        rows = read_jsonl(os.path.join(self.tmp, 'rides', 'ride-x2.jsonl'))
        self.assertEqual([r['t'] for r in rows], [tb.T0])          # nothing with a kind lands in the 1 Hz log


class Docs(unittest.TestCase):
    def test_readme_says_what_is_stored_and_the_open_points(self):
        readme = open(os.path.join(ROOT, 'README.md'), encoding='utf-8').read()
        self.assertIn('.hz30.jsonl', readme)
        self.assertIn('30 Hz', readme)
        self.assertIn('MB per riding hour', readme)
        self.assertIn('default, to tune', readme)
        self.assertNotIn('burst', readme.lower())

    def test_the_summary_prompt_mentions_trail_braking(self):
        src = open(os.path.join(ROOT, 'adapter.py'), encoding='utf-8').read()
        body = src[src.index('def summary_yes_prompt'):src.index('def summary_widget_html')]
        self.assertIn('"braking"', body)                          # R5: the JSON key (was trail_braking)
        self.assertIn('notes_braking', body)
        self.assertIn('notes_corners', body)
        self.assertIn('trail braking', body)
        self.assertIn('.hz30.jsonl', body)
        self.assertNotIn('burst', body)

    def test_the_turn_context_says_braking_feedback_only_when_asked(self):
        import ride_logic as rl
        text = rl.build_turn('how was my braking?', {}, {}, 30, rider_name='the rider', ride_log='/r/ride-x.jsonl',
                               trail_tool='/p/tools/ride_character.py')
        self.assertIn('/p/tools/ride_character.py /r/ride-x.jsonl', text)
        self.assertIn('only when', text)
        self.assertNotIn('burst', text)

    def test_no_burst_left_in_shipped_code(self):
        for name in ('ride_core.py', 'ride_telemetry.py', 'ride_character.py', 'adapter.py', 'static/telemetry.js',
                     'static/index.html', 'tools/ride_character.py'):
            with open(os.path.join(ROOT, name), encoding='utf-8') as f:
                self.assertNotIn('burst', f.read().lower(), name)


if __name__ == '__main__':
    unittest.main()
