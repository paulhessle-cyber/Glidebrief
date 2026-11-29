"""Tests for launchlog.py. Run with:  python3 -m unittest test_launchlog.py"""
import json
import os
import random
import tempfile
import unittest
from datetime import datetime, timezone

import launchlog as ll

ELEV = ll.ELEV_M


def winch_profile(top=450, climb_s=45, after=None, step=2.0, noise=3.0, seed=1):
    """(t, height) points: 5 s ground run, steep climb to `top`, then `after(t_since_release)` height change."""
    rnd = random.Random(seed)
    pts, t = [], 0.0
    while t <= 180:
        if t < 5:
            h = 0.0
        elif t < 5 + climb_s:
            x = (t - 5) / climb_s
            h = top * (1 - (1 - x) ** 1.6)          # fast early climb, rounding off at the top
        else:
            dt = t - 5 - climb_s
            h = top + (after(dt) if after else -1.0 * dt)
        pts.append((round(t, 1), max(0.0, h + rnd.uniform(-noise, noise))))
        t += step + rnd.uniform(0, 2.0)               # OGN beacons arrive every 2-4 s
    return pts


class LaunchTop(unittest.TestCase):
    def test_clean_winch_launch(self):
        r = ll.launch_top(winch_profile(top=450))
        self.assertEqual(r['kind'], 'winch')
        self.assertAlmostEqual(r['top_m'], 450, delta=10)
        self.assertLess(r['top_s'], 60)

    def test_thermal_after_release_is_not_counted(self):
        # pushes over after release, then climbs at 2 m/s in a thermal for the rest of the window
        r = ll.launch_top(winch_profile(top=420, after=lambda dt: -8 + 2.0 * max(0, dt - 6)))
        self.assertEqual(r['kind'], 'winch')
        self.assertAlmostEqual(r['top_m'], 420, delta=10)

    def test_cable_break(self):
        pts = [(t, h) for t, h in winch_profile(top=450, climb_s=45, step=1.5) if t <= 15]
        last_h = pts[-1][1]
        pts += [(15 + i * 2, max(0, last_h - 4 * i)) for i in range(1, 25)]   # lowers the nose and lands ahead
        r = ll.launch_top(pts)
        self.assertAlmostEqual(r['top_m'], last_h, delta=8)
        self.assertLess(r['top_m'], 200)

    def test_aerotow_is_slow(self):
        pts = [(t, 0 if t < 15 else 2.5 * (t - 15)) for t in range(0, 181, 3)]
        r = ll.launch_top(pts)
        self.assertEqual(r['kind'], 'slow')

    def test_duplicate_beacons(self):
        pts = winch_profile(top=400, noise=0)
        dup = sorted(pts + [(t, h) for t, h in pts])                     # every beacon heard twice
        self.assertEqual(ll.launch_top(dup)['top_m'], ll.launch_top(pts)['top_m'])

    def test_gps_glitches_ignored(self):
        pts = winch_profile(top=430, after=lambda dt: -6 + 2.0 * max(0, dt - 6), seed=5)
        bad = [(t, h + (60 if i in (8, 40, 55) else 0)) for i, (t, h) in enumerate(pts)]   # three single-point spikes
        r = ll.launch_top(bad)
        self.assertAlmostEqual(r['top_m'], 430, delta=12)

    def test_no_climb(self):
        self.assertIsNone(ll.launch_top([(t, 0) for t in range(0, 60, 3)]))
        self.assertIsNone(ll.launch_top([(0, 0), (2, 10)]))


def epoch(h, m, s=0):
    return datetime(2026, 11, 29, h, m, s, tzinfo=timezone.utc).timestamp()


def feed_flight(tr, addr, t0, profile, gs_air=95):
    """Feed a whole flight: ground run from rest, the profile, then a landing and roll-out."""
    lat, lon = ll.LAT, ll.LON
    tr.feed(addr, t0 - 20, lat, lon, ELEV, 0)                              # sitting at the launch point
    for t, h in profile:
        gs = 10 + t * 20 if t < 5 else gs_air                             # accelerating along the ground
        tr.feed(addr, t0 + t, lat + 0.0005, lon, ELEV + h, gs)
    end = t0 + profile[-1][0]
    for i in range(1, 60):                                                # glide down, land, sit still
        h = max(0, profile[-1][1] - 6 * i)
        tr.feed(addr, end + 4 * i, lat, lon, ELEV + h, 90 if h > 0 else 0)


class TrackerTests(unittest.TestCase):
    def test_launches_measured_and_no_ids_saved(self):
        tr = ll.Tracker()
        feed_flight(tr, 'DF2430', epoch(10, 15), winch_profile(top=445))
        feed_flight(tr, '4013B3', epoch(11, 59), winch_profile(top=512, seed=2))
        snap = tr.snapshot()
        self.assertEqual(snap['date'], '2026-11-29')
        tops = [x['top_m'] for x in snap['launches']]
        self.assertEqual(len(tops), 2)
        self.assertAlmostEqual(tops[0], 445, delta=10)
        self.assertAlmostEqual(tops[1], 512, delta=10)
        # take-off is logged at 50 km/h, a few seconds into the ground run
        self.assertLess(abs(snap['launches'][0]['t'] - epoch(10, 15)), 10)
        text = json.dumps(snap)
        self.assertNotIn('DF2430', text)
        self.assertNotIn('4013B3', text)

    def test_short_flight_finished_on_landing(self):
        tr = ll.Tracker()
        prof = [(t, h) for t, h in winch_profile(top=450, step=1.5) if t <= 15]
        prof += [(15 + i * 2, max(0, prof[-1][1] - 4 * i)) for i in range(1, 30)]
        feed_flight(tr, 'DF2430', epoch(10, 47), prof)
        self.assertEqual(len(tr.launches), 1)
        self.assertLess(tr.launches[0]['top_m'], 200)

    def test_already_airborne_when_first_seen(self):
        tr = ll.Tracker()
        for i in range(30):
            tr.feed('ABC123', epoch(12, 0, i * 2), ll.LAT, ll.LON, ELEV + 600 - i, 90)
        self.assertEqual(tr.launches, [])

    def test_take_off_away_from_field_ignored(self):
        tr = ll.Tracker()
        for t, h in winch_profile(top=400):
            tr.feed('X1', epoch(13, 0) + t, ll.LAT + 0.2, ll.LON, ELEV + h, 95)   # ~22 km north
        self.assertEqual(tr.launches, [])

    def test_new_day_resets(self):
        tr = ll.Tracker()
        feed_flight(tr, 'DF2430', epoch(10, 15), winch_profile(top=445))
        tr.feed('DF2430', datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc).timestamp(), ll.LAT, ll.LON, ELEV, 0)
        self.assertEqual(tr.snapshot()['date'], '2026-11-30')
        self.assertEqual(tr.launches, [])

    def test_handle_beacon_filters_and_writes(self):
        tr = ll.Tracker()
        base = {'aprs_type': 'position', 'address': 'DF2430', 'aircraft_type': 1,
                'latitude': ll.LAT, 'longitude': ll.LON}
        tug = dict(base, address='401536', aircraft_type=2, altitude=ELEV, ground_speed=80,
                   timestamp=datetime(2026, 11, 29, 10, 46))
        self.assertFalse(ll.handle_beacon(tr, tug))                               # tugs ignored
        self.assertFalse(ll.handle_beacon(tr, dict(base, **{'no-tracking': True}, altitude=ELEV,
                                                         ground_speed=0, timestamp=datetime(2026, 11, 29, 10))))
        self.assertEqual(tr.ac, {})
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, 'sub', 'launches.json')
            ll.write_json(p, tr.snapshot())
            self.assertEqual(json.load(open(p))['launches'], [])


if __name__ == '__main__':
    unittest.main()
