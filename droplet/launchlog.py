#!/usr/bin/env python3
"""Glide Brief launch logger.

Listens to the Open Glider Network (OGN) feed around one airfield and measures
every glider launch: the top of the steep climb in the first couple of minutes
after take-off, the point that's obvious on a barograph. A thermal climb after
release isn't counted. The day's launches go to a JSON file that the Glide
Brief relay picks up. No aircraft IDs are saved.

Settings (environment variables, all optional):
  GB_LAT, GB_LON   airfield position         (default Pocklington: 53.92598, -0.79478)
  GB_ELEV_M        airfield elevation, m     (default 27)
  GB_OUT           output file               (default /var/www/glidebrief/launches.json)
  GB_APRS_USER     APRS login name           (default GBRIEF; read-only, no passcode)

Needs: pip install ogn-client
"""
import json
import logging
import math
import os
import tempfile
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

LAT = float(os.environ.get('GB_LAT', '53.92598'))
LON = float(os.environ.get('GB_LON', '-0.79478'))
ELEV_M = float(os.environ.get('GB_ELEV_M', '27'))
OUT = os.environ.get('GB_OUT', '/var/www/glidebrief/launches.json')
APRS_USER = os.environ.get('GB_APRS_USER', 'GBRIEF')
TZ = ZoneInfo('Europe/London')

FIELD_KM = 2.5       # a take-off must start within this distance of the airfield
WINDOW_S = 180       # how much of each flight to look at for the launch
TAKEOFF_KMH = 50     # ground speed that counts as taking off
GROUND_KMH = 25      # slower than this, and low, counts as on the ground
LANDED_S = 30        # on the ground this long counts as landed

log = logging.getLogger('launchlog')


def dist_km(lat1, lon1, lat2, lon2):
    p = math.pi / 180
    a = (math.sin((lat2 - lat1) * p / 2) ** 2
         + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lon2 - lon1) * p / 2) ** 2)
    return 12742 * math.asin(min(1.0, math.sqrt(a)))


def drop_spikes(pts, limit=40.0, gap=15.0):
    """Remove single-point GPS height glitches.

    A point is a glitch if it sits more than `limit` metres off the straight line between
    its neighbours. The worst one goes first, then the line is re-checked, so a real
    launch top next to a glitch isn't thrown away with it.
    """
    pts = list(pts)
    while len(pts) >= 3:
        worst, worst_i = limit, None
        for i in range(1, len(pts) - 1):
            (t0, h0), (t1, h1), (t2, h2) = pts[i - 1], pts[i], pts[i + 1]
            if t2 - t0 > gap or t2 <= t0:
                continue
            off = abs(h1 - (h0 + (h2 - h0) * (t1 - t0) / (t2 - t0)))
            if off > worst:
                worst, worst_i = off, i
        if worst_i is None:
            break
        del pts[worst_i]
    return pts


def launch_top(samples):
    """Find the top of the launch from (seconds since take-off, height above field in m).

    The launch is the steep climb right after take-off. It ends when the climb rate
    drops well below its peak (release, or a cable break), and the top is the highest
    point up to there. Returns None if there's no real climb to measure.
    """
    # several OGN receivers often pass on the same beacon: keep one point per timestamp
    by_t = {}
    for t, h in samples:
        if h is not None and 0 <= t <= WINDOW_S:
            by_t[round(t, 1)] = h
    pts = sorted(by_t.items())
    if len(pts) < 4:
        return None
    pts = drop_spikes(pts)
    if len(pts) < 4:
        return None

    def rate(i, span=6.0):
        # climb rate over roughly the last `span` seconds up to point i
        j = i
        while j > 0 and pts[i][0] - pts[j - 1][0] <= span:
            j -= 1
        if j == i:
            j = i - 1
        if j < 0:
            return 0.0
        dt = pts[i][0] - pts[j][0]
        return (pts[i][1] - pts[j][1]) / dt if dt > 0 else 0.0

    rates = [rate(i) for i in range(len(pts))]
    # The launch is the continuous climb from take-off. It starts once the glider is
    # off the ground (two points in a row above 15 m, so one glitch can't start it).
    i0 = next((i for i in range(len(pts) - 1)
               if pts[i][1] > 15 and pts[i + 1][1] > 15 and pts[i][0] <= 60), None)
    if i0 is None:
        return None
    # The steep part ends when the climb rate falls below about a third of its peak so far.
    # The climb then rounds off over a few seconds before release, so follow it until it
    # stops (or for 12 s at most). A push-over or a cable break stops it at once, which
    # keeps a thermal climb after release out of the launch height. A brief dip that
    # recovers within 6 s is just noise, so the launch carries on.
    def climbs_on(i, hmax, t_hmax, thr):
        # Was that only a glitch? Only if, within the next 8 s, the glider gets well above
        # its top so far while climbing from it at least half as steeply as the launch did.
        # A thermal after release is far slower than that, so it doesn't count.
        return any(pts[k][1] > hmax + 15 and (pts[k][1] - hmax) / max(1.0, pts[k][0] - t_hmax) >= 0.5 * vmax
                   for k in range(i + 1, len(pts)) if pts[k][0] - pts[i][0] <= 8)

    vmax, hmax, t_hmax, i_slow, i_end = 0.0, 0.0, 0.0, None, len(pts) - 1
    for i in range(i0, len(pts)):
        r = rates[i]
        if pts[i][1] > hmax:
            hmax, t_hmax = pts[i][1], pts[i][0]
        if i_slow is None:
            vmax = max(vmax, r)
        thr = max(1.0, 0.35 * vmax)
        if i_slow is None:
            if vmax >= 1.0 and r < thr:
                if climbs_on(i, hmax, t_hmax, thr):
                    continue            # a glitch, not the end of the climb
                i_slow = i
        elif r >= 0.5 * vmax and pts[i][0] - pts[i_slow][0] <= 6:
            i_slow = None               # back to a launch-like climb: that dip was noise
            continue
        if i_slow is not None and pts[i][0] - pts[i_slow][0] > 12:
            i_end = i
            break
        if i_slow is not None and r <= 0.5:
            if climbs_on(i, hmax, t_hmax, thr):
                i_slow = None           # a glitch, not the end of the climb
                continue
            i_end = i
            break
    if vmax < 1.0:
        return None
    top_i = max(range(i_end + 1), key=lambda k: pts[k][1])
    top_m, top_s = pts[top_i][1], pts[top_i][0]
    # winch launches climb steeply and finish within two minutes; aerotows don't
    kind = 'winch' if vmax >= 4.0 and top_s <= 120 else 'slow'
    return {'top_m': round(top_m), 'top_s': round(top_s), 'climb_ms': round(vmax, 1), 'kind': kind}


class Tracker:
    """Follows each glider near the field and measures its launch."""

    def __init__(self):
        self.ac = {}          # aircraft address -> state (in memory only, never written out)
        self.launches = []    # today's launches, no IDs
        self.day = None

    def _new_day(self, t):
        day = datetime.fromtimestamp(t, TZ).date().isoformat()
        if day != self.day:
            self.day, self.launches, self.ac = day, [], {}
            return True
        return False

    def _finish(self, st):
        res = launch_top(st['samples'])
        st['samples'] = None
        if res:
            res['t'] = int(st['t0'])
            self.launches.append(res)
            log.info('launch at %s: top %d m (%s, peak climb %.1f m/s)',
                     datetime.fromtimestamp(st['t0'], TZ).strftime('%H:%M:%S'),
                     res['top_m'], res['kind'], res['climb_ms'])
            return res
        return None

    def feed(self, addr, t, lat, lon, alt_m, gs_kmh):
        """Process one position. Returns a finished launch dict, or None."""
        self._new_day(t)
        h = alt_m - ELEV_M
        st = self.ac.setdefault(addr, {'air': None, 'samples': None, 't0': None, 'ground_since': None})
        on_ground = gs_kmh < GROUND_KMH and h < 25
        done = None

        if st['air']:
            if st['samples'] is not None:
                if t - st['t0'] > WINDOW_S:
                    done = self._finish(st)
                else:
                    st['samples'].append((t - st['t0'], h))
            if on_ground:
                st['ground_since'] = st['ground_since'] or t
                if t - st['ground_since'] >= LANDED_S:
                    if st['samples'] is not None:   # short flight, e.g. a launch failure
                        done = self._finish(st)
                    st['air'], st['ground_since'] = False, None
            else:
                st['ground_since'] = None
        else:
            if gs_kmh >= TAKEOFF_KMH and h < 150 and dist_km(LAT, LON, lat, lon) <= FIELD_KM:
                st.update(air=True, t0=t, samples=[(0.0, h)], ground_since=None)
            elif st['air'] is None and not on_ground:
                st['air'] = True              # already flying when we first saw it: no launch to measure
            elif on_ground:
                st['air'] = False
        return done

    def snapshot(self):
        return {'airfield': {'lat': LAT, 'lon': LON, 'elev_m': ELEV_M},
                'date': self.day,
                'updated': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                'launches': sorted(self.launches, key=lambda x: x['t'])}


def write_json(path, data):
    d = os.path.dirname(path) or '.'
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix='.launches.')
    with os.fdopen(fd, 'w') as f:
        json.dump(data, f, separators=(',', ':'))
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)   # atomic, so the relay never reads half a file


def handle_beacon(tracker, b):
    """Feed one parsed OGN beacon to the tracker. Returns True if the output changed."""
    if b.get('aprs_type') != 'position' or not b.get('address'):
        return False
    if b.get('aircraft_type') != 1 or b.get('no-tracking'):   # gliders only; respect no-tracking
        return False
    if b.get('altitude') is None or b.get('ground_speed') is None or b.get('timestamp') is None:
        return False
    ts = b['timestamp']
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    before = (tracker.day, len(tracker.launches))
    tracker.feed(b['address'], ts.timestamp(), b['latitude'], b['longitude'], b['altitude'], b['ground_speed'])
    return (tracker.day, len(tracker.launches)) != before


def main():
    from ogn.client import AprsClient
    from ogn.parser import parse

    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    tracker = Tracker()
    tracker._new_day(datetime.now(timezone.utc).timestamp())
    write_json(OUT, tracker.snapshot())

    def on_message(raw):
        try:
            b = parse(raw)
        except Exception:
            return    # status lines and anything the parser doesn't understand
        try:
            if handle_beacon(tracker, b):
                write_json(OUT, tracker.snapshot())
        except Exception:
            log.exception('could not process a beacon')

    client = AprsClient(aprs_user=APRS_USER, aprs_filter=f'r/{LAT:.4f}/{LON:.4f}/15')
    client.connect()
    log.info('listening around %.4f, %.4f; writing %s', LAT, LON, OUT)
    try:
        client.run(callback=on_message, autoreconnect=True)
    finally:
        client.disconnect()


if __name__ == '__main__':
    main()
