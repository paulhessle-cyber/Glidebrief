#!/usr/bin/env python3
"""Turn the NATS full UK PIB (every UK NOTAM valid now and for the next 7 days, XML) into a
compact notams.json for Glide Brief, keeping what matters to a glider pilot near our airfields.

Usage: python3 tools/notams.py PIB.xml > notams.json

Kept: navigation warnings (drones, model flying, displays, parachuting, gliding, balloons,
lasers, exercises...), airspace restrictions and danger areas, airspace changes, obstacles,
GNSS notices and plain-language notices, from the surface up to FL200, that are not IFR-only,
cover less than 100 nm, and come within 30 nm of one of the airfields in index.html.
Dropped: runway, lighting, navaid, frequency and procedure NOTAMs, FIR-wide notices.

Source: https://pibs.nats.co.uk/operational/pibs/PIB.xml, from NATS's contingency briefing
page (updated hourly; "no declared xml schema" and may change with little notice).
"""
import datetime
import json
import math
import re
import sys
import xml.etree.ElementTree as ET

NEAR_NM = 30       # keep NOTAMs whose area comes this close to one of our airfields
MAX_RADIUS = 100   # wider than this is an FIR-wide or admin notice
MAX_LOWER = 200    # base at or above FL200: above any glider flight in the UK
KEEP_SUBJECT = ("W", "R", "X", "A", "G")   # warnings, restrictions, plain text, airspace, GNSS
KEEP_CODE = ("OB",)                        # obstacles (not obstacle lights)


def fields(path="index.html"):
    """(lat, lon) of every airfield in the app."""
    html = open(path, encoding="utf-8").read()
    start = html.index("const FIELDS=[")
    block = html[start:html.index("];", start)]
    out = [(float(m.group(1)), float(m.group(2)))
           for m in re.finditer(r'\["[^"]+",\s*(-?\d+(?:\.\d+)?),\s*(-?\d+(?:\.\d+)?)', block)]
    if not out:
        sys.exit("No airfields found in index.html")
    return out


def nm_between(a, b):
    dl, dn = math.radians(b[0] - a[0]), math.radians(b[1] - a[1])
    x = math.sin(dl / 2) ** 2 + math.cos(math.radians(a[0])) * math.cos(math.radians(b[0])) * math.sin(dn / 2) ** 2
    return 3440.065 * 2 * math.asin(min(1.0, math.sqrt(x)))


def position(s):
    """'5355N00059W' -> (53.9167, -0.9833)"""
    m = re.match(r"^(\d{2})(\d{2})([NS])(\d{3})(\d{2})([EW])$", s.strip())
    if not m:
        return None
    lat = int(m[1]) + int(m[2]) / 60
    lon = int(m[4]) + int(m[5]) / 60
    return (lat if m[3] == "N" else -lat, lon if m[6] == "E" else -lon)


def when(s):
    """'2612041500' (UTC) -> ('2026-12-04T15:00Z', estimated?); 'PERM' -> (None, False)"""
    s = (s or "").strip().upper()
    est = s.endswith("EST")
    s = s.replace("EST", "").strip()
    m = re.match(r"^(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})$", s)
    if not m:
        return None, est
    return f"20{m[1]}-{m[2]}-{m[3]}T{m[4]}:{m[5]}Z", est


def text(e, tag):
    return re.sub(r"[ \t]+", " ", (e.findtext(tag) or "")).strip()


def main():
    src = sys.argv[1] if len(sys.argv) > 1 else "PIB.xml"
    root = ET.parse(src).getroot()
    ours = fields()
    issued = text(root.find("AreaPIBHeader"), "Issued") if root.find("AreaPIBHeader") is not None else ""
    seen, out, counts = set(), [], {"all": 0, "kept": 0}
    for sec in root.iter("FIRSection"):
        for part in sec:
            kind = {"ADSection": "AD", "En-route": "ER", "Warnings": "W"}.get(part.tag)
            if not kind:
                continue
            for n in part.iter("Notam"):
                nid = f"{text(n, 'Series')}{text(n, 'Number')}/{text(n, 'Year')}"
                if nid in seen:
                    continue  # the same NOTAM is listed under several FIRs and aerodromes
                seen.add(nid)
                counts["all"] += 1
                q = n.find("QLine")
                if q is None:
                    continue
                code = text(q, "Code23") + text(q, "Code45")
                try:
                    lower, upper = int(text(q, "Lower") or 0), int(text(q, "Upper") or 999)
                    radius = int(text(n, "Radius") or 999)
                except ValueError:
                    continue
                pos = position(text(n, "Coordinates"))
                if (not pos or radius >= MAX_RADIUS or lower >= MAX_LOWER or text(q, "Traffic") == "I"
                        or not (code[:1] in KEEP_SUBJECT or code[:2] in KEEP_CODE)):
                    continue
                if min(nm_between(pos, f) for f in ours) - radius > NEAR_NM:
                    continue
                start, _ = when(text(n, "StartValidity"))
                end, est = when(text(n, "EndValidity"))
                item = {"id": nid, "q": code, "lo": lower, "hi": upper,
                        "lat": round(pos[0], 4), "lon": round(pos[1], 4), "r": radius,
                        "a": " ".join(t.text.strip() for t in n.findall("ItemA") if t.text),
                        "from": start, "to": end, "e": (n.findtext("ItemE") or "").strip(), "sec": kind}
                if text(n, "EndValidity").upper() == "PERM":
                    item["perm"] = True
                if est:
                    item["est"] = True
                for tag, key in (("ItemD", "d"), ("ItemF", "f"), ("ItemG", "g")):
                    if text(n, tag):
                        item[key] = text(n, tag)
                out.append(item)
                counts["kept"] += 1
    if counts["all"] == 0:
        sys.exit("No NOTAMs found: the PIB's layout may have changed")
    out.sort(key=lambda x: (x["from"] or "", x["id"]))
    print(f"{counts['kept']} of {counts['all']} NOTAMs kept", file=sys.stderr)
    json.dump({"fetched": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "issued": issued, "source": "NATS full UK PIB (contingency briefing, XML)",
               "near_nm": NEAR_NM, "notams": out}, sys.stdout, ensure_ascii=False, separators=(",", ":"))
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
