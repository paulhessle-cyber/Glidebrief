#!/usr/bin/env python3
"""Store the METAR stations around the UK, so the app can pick the ones nearest each airfield
and fetch their latest METARs directly.

Reads aviationweather.gov's full station catalogue (falling back to its station search, then
to the stations that issued a METAR in the last 3 days), keeps the METAR stations in and around
the UK that have issued a METAR in the last 4 days (the catalogue still lists closed airfields
such as Church Fenton), and prints stations.json:

  {"fetched": "...", "source": "...",
   "stations": [{"id": "EGNJ", "name": "Humberside Intl", "lat": 53.5744, "lon": -0.3508}, ...]}

(The area search for METARs on its own leaves out a lot of stations, such as Gatwick and
Leeming, so it's only a last resort.)

Run by .github/workflows/runways.yml (Actions > Store airfield data > Run workflow).
"""
import datetime
import gzip
import json
import sys
import time
import urllib.request

BBOX = (49.0, -8.7, 61.0, 2.1)  # south, west, north, east
B = ",".join(str(v) for v in BBOX)
SOURCES = [
    ("station catalogue", "https://aviationweather.gov/data/cache/stations.cache.json.gz"),
    ("station search", f"https://aviationweather.gov/api/data/stationinfo?bbox={B}&format=json"),
    ("recent METARs", f"https://aviationweather.gov/api/data/metar?bbox={B}&format=json&hours=72"),
]
UA = "GlideBrief-stations/1.0 (+https://github.com/paulhessle-cyber/Glidebrief)"
MUST_HAVE = ["EGLL", "EGKK", "EGCC", "EGXE", "EGNT", "EGPH"]


def note(msg):
    print(msg, file=sys.stderr)
    print(f"::notice::{msg}", file=sys.stderr)


def get(url):
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=120) as r:
                body = r.read()
            if body[:2] == b"\x1f\x8b":
                body = gzip.decompress(body)
            data = json.loads(body)
            if isinstance(data, dict):  # some services wrap the list
                data = data.get("features") or data.get("stations") or data.get("data") or []
            if isinstance(data, list) and data:
                return data
            raise ValueError("empty reply")
        except Exception as e:
            print(f"{url} attempt {attempt + 1}: {e}", file=sys.stderr)
            time.sleep(15 * (attempt + 1))
    return None


def pick(rec, *names):
    for n in names:
        if rec.get(n) not in (None, ""):
            return rec[n]
    return None


def norm(rec):
    """(id, name, lat, lon, site types or None if not given) from one record, whatever its field names."""
    if "properties" in rec and isinstance(rec["properties"], dict):  # GeoJSON feature
        props = dict(rec["properties"])
        coords = (rec.get("geometry") or {}).get("coordinates") or [None, None]
        props.setdefault("lon", coords[0])
        props.setdefault("lat", coords[1])
        rec = props
    sid = pick(rec, "icaoId", "icao", "id", "station_id", "stationId")
    lat = pick(rec, "lat", "latitude")
    lon = pick(rec, "lon", "longitude", "lng")
    if not sid or lat is None or lon is None:
        return None
    try:
        lat, lon = float(lat), float(lon)
    except ValueError:
        return None
    name = str(pick(rec, "site", "name", "site_name", "stationName") or "").strip()
    types = pick(rec, "siteType", "site_type", "siteTypes")
    if isinstance(types, str):
        types = [t.strip() for t in types.replace(";", ",").split(",")]
    return str(sid).strip().upper(), name, lat, lon, types


def reporting(ids):
    """The stations among ids that issued a METAR in the last 4 days, or None if that can't be checked."""
    seen = set()
    for k in range(0, len(ids), 25):
        batch = ",".join(ids[k:k + 25])
        data = get(f"https://aviationweather.gov/api/data/metar?ids={batch}&format=json&hours=96")
        if data is None:
            return None
        seen.update(str(o.get("icaoId", "")).upper() for o in data if isinstance(o, dict))
    return seen


def main():
    stations, used = {}, []
    for label, url in SOURCES:
        data = get(url)
        if not data:
            note(f"{label}: no data")
            continue
        first = data[0] if isinstance(data[0], dict) else {}
        note(f"{label}: {len(data)} records; fields: {', '.join(sorted(first.keys()))[:300]}")
        added = 0
        for rec in data:
            if not isinstance(rec, dict):
                continue
            n = norm(rec)
            if not n:
                continue
            sid, name, lat, lon, types = n
            if not (BBOX[0] <= lat <= BBOX[2] and BBOX[1] <= lon <= BBOX[3]) or len(sid) != 4:
                continue
            if label != "recent METARs":
                if types is None or not any("METAR" in str(t).upper() for t in types):
                    continue
            if sid not in stations:
                stations[sid] = {"id": sid, "name": name, "lat": round(lat, 4), "lon": round(lon, 4)}
                added += 1
        note(f"{label}: {added} new METAR stations")
        if added:
            used.append(label)
        missing = [s for s in MUST_HAVE if s not in stations]
        if len(stations) >= 60 and not missing:
            break  # complete enough
    live = reporting(sorted(stations))
    if live is not None and len(live) >= 30:
        gone = sorted(set(stations) - live)
        note(f"left out {len(gone)} stations with no METAR in 4 days: {' '.join(gone)}"[:900])
        stations = {k: v for k, v in stations.items() if k in live}
    else:
        note("couldn't check which stations are reporting; keeping them all")
    out = sorted(stations.values(), key=lambda s: s["id"])
    missing = [s for s in MUST_HAVE if s not in stations]
    if missing:
        note(f"still missing: {', '.join(missing)}")
    if len(out) < 30:
        sys.exit(f"Only {len(out)} stations: not saving")
    note(f"{len(out)} METAR stations from {', '.join(used)}")
    json.dump({"fetched": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "source": "aviationweather.gov (" + ", ".join(used) + ")",
               "stations": out}, sys.stdout, indent=1, ensure_ascii=False)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
