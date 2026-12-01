#!/usr/bin/env python3
"""Store the METAR stations around the UK, so the app can pick the ones nearest each airfield
and fetch their latest METARs directly.

Asks aviationweather.gov for every METAR issued in and around the UK over the last 3 days
(long enough to include military airfields that only report on weekdays) and prints
stations.json:

  {"fetched": "...", "source": "...",
   "stations": [{"id": "EGNJ", "name": "Humberside Intl, EN, GB", "lat": 53.5744, "lon": -0.3508}, ...]}

Run by .github/workflows/runways.yml (Actions > Store airfield data > Run workflow).
"""
import datetime
import json
import sys
import time
import urllib.request

URL = "https://aviationweather.gov/api/data/metar?bbox=49,-8.7,61,2.1&format=json&hours=72"
UA = "GlideBrief-stations/1.0 (+https://github.com/paulhessle-cyber/Glidebrief)"


def fetch():
    for attempt in range(4):
        try:
            req = urllib.request.Request(URL, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=120) as r:
                data = json.load(r)
            if isinstance(data, list) and data:
                return data
            raise ValueError("empty reply")
        except Exception as e:  # busy server or a blip: wait and retry
            print(f"attempt {attempt + 1}: {e}", file=sys.stderr)
            time.sleep(20 * (attempt + 1))
    sys.exit("aviationweather.gov unavailable")


def main():
    seen = {}
    for o in fetch():
        sid, lat, lon = o.get("icaoId"), o.get("lat"), o.get("lon")
        if not sid or lat is None or lon is None:
            continue
        seen[sid] = {"id": sid, "name": (o.get("name") or "").strip(),
                     "lat": round(float(lat), 4), "lon": round(float(lon), 4)}
    stations = sorted(seen.values(), key=lambda s: s["id"])
    if len(stations) < 30:
        sys.exit(f"Only {len(stations)} stations: not saving")
    print(f"{len(stations)} METAR stations", file=sys.stderr)
    json.dump({"fetched": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "source": "aviationweather.gov (stations that issued a METAR in the last 3 days)",
               "stations": stations}, sys.stdout, indent=1, ensure_ascii=False)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
