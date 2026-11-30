#!/usr/bin/env python3
"""Store the runways for every airfield in the app, so its runway numbers don't depend on a
live OpenStreetMap lookup each time the page opens.

Reads the FIELDS list from index.html, asks the Overpass API (OpenStreetMap) in one query for
every aeroway=runway within 2.5 km of each airfield, and prints runways.json:

  {"fetched": "...", "source": "...", "radius_m": 2500,
   "fields": {"Pocklington (Wolds GC)": [{"ref": "18/36", "surface": "grass",
                                          "a": [lat, lon], "b": [lat, lon], "osm": 123}, ...],
              ...}}

a and b are the two ends of the runway centreline. A runway drawn as an outline (a closed way)
is reduced to the line along its long axis. An airfield with no runways mapped gets [].

Run by .github/workflows/runways.yml (Actions > Store runways > Run workflow).
"""
import datetime
import json
import math
import re
import sys
import time
import urllib.parse
import urllib.request

RADIUS_M = 2500
ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]
UA = "GlideBrief-runways/1.0 (+https://github.com/paulhessle-cyber/Glidebrief)"


def read_fields(path="index.html"):
    html = open(path, encoding="utf-8").read()
    start = html.index("const FIELDS=[")
    block = html[start:html.index("];", start)]
    fields = [(m.group(1), float(m.group(2)), float(m.group(3)))
              for m in re.finditer(r'\["([^"]+)",\s*(-?\d+(?:\.\d+)?),\s*(-?\d+(?:\.\d+)?)', block)]
    if not fields:
        sys.exit("No airfields found in index.html")
    return fields


def overpass(query):
    body = urllib.parse.urlencode({"data": query}).encode()
    for url in ENDPOINTS:
        for attempt in range(3):
            try:
                req = urllib.request.Request(url, data=body, headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=180) as r:
                    data = json.load(r)
                if "elements" not in data:
                    raise ValueError("no elements in the reply")
                return data, url
            except Exception as e:  # busy server, timeout or bad reply: wait, retry, then try the next mirror
                print(f"{url} attempt {attempt + 1}: {e}", file=sys.stderr)
                time.sleep(15 * (attempt + 1))
    sys.exit("Overpass unavailable on every endpoint")


def scale(lat):
    """Metres per degree of latitude and of longitude, near this latitude."""
    return 111_320.0, 111_320.0 * math.cos(math.radians(lat))


def dist_m(a, b):
    ky, kx = scale((a[0] + b[0]) / 2)
    return math.hypot((a[0] - b[0]) * ky, (a[1] - b[1]) * kx)


def centreline(pts):
    """The two ends of a runway: a line's first and last nodes, or for a closed outline the
    ends of its long axis (principal axis through the centre of its corners)."""
    if len(pts) < 2:
        return None
    if not (len(pts) > 3 and dist_m(pts[0], pts[-1]) < 1):
        return pts[0], pts[-1]
    p = pts[:-1]
    lat0 = sum(q[0] for q in p) / len(p)
    lon0 = sum(q[1] for q in p) / len(p)
    ky, kx = scale(lat0)
    xy = [((q[1] - lon0) * kx, (q[0] - lat0) * ky) for q in p]
    sxx = sum(x * x for x, _ in xy)
    syy = sum(y * y for _, y in xy)
    sxy = sum(x * y for x, y in xy)
    ang = 0.5 * math.atan2(2 * sxy, sxx - syy)
    ux, uy = math.cos(ang), math.sin(ang)
    proj = [x * ux + y * uy for x, y in xy]

    def to_ll(t):
        return lat0 + t * uy / ky, lon0 + t * ux / kx

    return to_ll(min(proj)), to_ll(max(proj))


def assign(fields, elements):
    out = {name: [] for name, _, _ in fields}
    for w in elements:
        pts = [(g["lat"], g["lon"]) for g in (w.get("geometry") or []) if g]
        ends = centreline(pts)
        if not ends:
            continue
        # each runway belongs to the nearest airfield
        name, la, lo = min(fields, key=lambda f: min(dist_m((f[1], f[2]), q) for q in pts))
        if min(dist_m((la, lo), q) for q in pts) > RADIUS_M + 100:
            continue
        t = w.get("tags") or {}
        out[name].append({"ref": t.get("ref", ""), "surface": t.get("surface", ""),
                          "a": [round(ends[0][0], 6), round(ends[0][1], 6)],
                          "b": [round(ends[1][0], 6), round(ends[1][1], 6)],
                          "osm": w.get("id")})
    for v in out.values():
        v.sort(key=lambda r: (r["ref"], r["surface"], r["osm"] or 0))
    return out


def main():
    fields = read_fields()
    query = "[out:json][timeout:120];(" + "".join(
        f'way["aeroway"="runway"](around:{RADIUS_M},{la},{lo});' for _, la, lo in fields) + ");out tags geom;"
    data, used = overpass(query)
    out = assign(fields, data["elements"])
    n = sum(len(v) for v in out.values())
    print(f"{n} runways at {sum(1 for v in out.values() if v)} of {len(fields)} airfields, from {used}", file=sys.stderr)
    json.dump({"fetched": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "source": "OpenStreetMap contributors (ODbL), via the Overpass API",
               "radius_m": RADIUS_M, "fields": out}, sys.stdout, indent=1, ensure_ascii=False)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
