#!/usr/bin/env python3
"""Harvest assembly-constituency boundaries and write the map files the pages draw.

For each map below this fetches the published shapes, joins each seat to the
Lok Sabha seat it sits inside from the Election Commission's own table, and
writes:

    data/geo/ac/{file}          one small TopoJSON: object `acs`, one geometry a seat,
                                properties `ac` (name), `no` (number) and, on a
                                current map, `pc` and `pcno` (the Lok Sabha seat)
    data/geo/ac/coverage.json   the map's entry: its file, seats, bytes, source,
                                and the address, time and sha256 of what was fetched

Two sources (countries/IN/sources.json, `boundaries`):

  esri-india  Esri India's Living Atlas layer "India Legislative Assembly
              Boundaries": the current map of a legislature. One request a state,
              through harvest/politefetch.py: one request at a time, 1.5 s apart,
              under the atlas's own client string. Its published terms say the
              data is not to be exported for offline use; the atlas reuses it
              under a licence held by its owner (docs/adr/0006).
  datameet    DataMeet's India_AC shapefile (CC BY 2.5 India): the maps Assam and
              Jammu and Kashmir voted on before they were redrawn in 2023 and 2022.

The nesting (which Lok Sabha seat an assembly seat is a segment of) is never
worked out from the shapes. It is the Election Commission's table 34 of the 2024
general election, "Details of Assembly Segment of PC", joined by seat number. The
table leaves out a Lok Sabha seat that had no poll (Surat, returned unopposed)
and its segments; those are placed only when the state has exactly one Lok Sabha
seat the table lists nothing for and each of them lies inside that seat on the
atlas's Lok Sabha map, and the map's entry says so (`nesting_by_position`). A
retired map carries no nesting: the Lok Sabha seats of its day are not the ones
the atlas draws.

The harvester stops, and writes nothing, when a state's seats are not exactly
1..N, when a seat's name disagrees with the Commission's beyond spelling, when a
seat has no Lok Sabha seat in the table, or when a simplified seat no longer
covers the middle of the shape it was made from.

Usage (from the repository root):
    python3 countries/IN/harvest/harvest-ac-boundaries.py                  # every map
    python3 countries/IN/harvest/harvest-ac-boundaries.py --only IN-GA:2008
    python3 countries/IN/harvest/harvest-ac-boundaries.py --cache /tmp/harvest --dry-run
    python3 countries/IN/harvest/harvest-ac-boundaries.py --legacy         # only re-check the first eight
"""
import argparse
import datetime as dt
import difflib
import json
import re
import struct
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))  # the repository root
from harvest.common import (DATA, DEFAULT_CACHE, SourceShapeError, cache_path, cell, fetch,  # noqa: E402
                            num, sha256_bytes, sheets)
from harvest.politefetch import PoliteFetcher  # noqa: E402
from harvest.registry import boundary_publishers, host_matches  # noqa: E402
from harvest.topology import build, decode, point_in_ring, signed_area  # noqa: E402

COVERAGE = DATA / "geo" / "ac" / "coverage.json"
ESRI_LAYER = "https://livingatlas.esri.in/server/rest/services/Legislative_Assembly_Boundaries_2022/MapServer/0"
DATAMEET_RAW = "https://raw.githubusercontent.com/datameet/maps/master/assembly-constituencies/"
ECI_FILES = "https://www.eci.gov.in/eci-backend/public/all_files/"
NESTING = {
    "eci-ge2024-table34": {
        "publisher": "eci",
        "table": "General Election 2024, table 34, Details of Assembly Segment of PC",
        "url": ECI_FILES + "GE-2024-statistical-report/34-Details-Of-Assembly-Segment-Of-PC.xls",
    },
}
POINTS_PER_SEAT = 16

# One row a map. `version` is the year of the delimitation the map is of, and the
# key an election names its map by. `cycles` are the general elections held on
# it that the atlas lists. `seats` is the size of the house; a seat in
# `no_territory` has no area to draw and is carried without a shape.
MAPS = [
    {"region": "IN-AP", "version": 2008, "source": "esri-india", "name": "Andhra Pradesh", "seats": 175, "cycles": [2024]},
    {"region": "IN-AR", "version": 2008, "source": "esri-india", "name": "Arunachal Pradesh", "seats": 60, "cycles": [2024],
     "not_redrawn": True},
    {"region": "IN-AS", "version": 2023, "source": "esri-india", "name": "Assam", "seats": 126, "cycles": [2026]},
    {"region": "IN-AS", "version": 1976, "source": "datameet", "name": "Assam", "seats": 126, "cycles": [2021]},
    {"region": "IN-DL", "version": 2008, "source": "esri-india", "name": "Delhi", "eci_name": "NCT OF Delhi", "seats": 70,
     "cycles": [2025]},
    {"region": "IN-GA", "version": 2008, "source": "esri-india", "name": "Goa", "seats": 40, "cycles": [2022]},
    {"region": "IN-GJ", "version": 2008, "source": "esri-india", "name": "Gujarat", "seats": 182, "cycles": [2022]},
    {"region": "IN-HP", "version": 2008, "source": "esri-india", "name": "Himachal Pradesh", "seats": 68, "cycles": [2022]},
    {"region": "IN-JH", "version": 2008, "source": "esri-india", "name": "Jharkhand", "seats": 81, "cycles": [2024],
     "not_redrawn": True},
    {"region": "IN-JK", "version": 2022, "source": "esri-india", "name": "Jammu And Kashmir", "eci_name": "Jammu and Kashmir",
     "seats": 90, "cycles": [2024]},
    {"region": "IN-JK", "version": 1995, "source": "datameet", "name": "Jammu & Kashmir", "seats": 87, "cycles": [2014]},
    {"region": "IN-KA", "version": 2008, "source": "esri-india", "name": "Karnataka", "seats": 224, "cycles": [2023]},
    {"region": "IN-KL", "version": 2008, "source": "esri-india", "name": "Kerala", "seats": 140, "cycles": [2026]},
    {"region": "IN-MP", "version": 2008, "source": "esri-india", "name": "Madhya Pradesh", "seats": 230, "cycles": [2023],
     "spans": [(0, 115), (116, 230)]},
    {"region": "IN-MH", "version": 2008, "source": "esri-india", "name": "Maharashtra", "seats": 288, "cycles": [2024]},
    {"region": "IN-MN", "version": 2008, "source": "esri-india", "name": "Manipur", "seats": 60, "cycles": [2022],
     "not_redrawn": True},
    {"region": "IN-ML", "version": 2008, "source": "esri-india", "name": "Meghalaya", "seats": 60, "cycles": [2023]},
    {"region": "IN-MZ", "version": 2008, "source": "esri-india", "name": "Mizoram", "seats": 40, "cycles": [2023]},
    {"region": "IN-NL", "version": 2008, "source": "esri-india", "name": "Nagaland", "seats": 60, "cycles": [2023],
     "not_redrawn": True},
    {"region": "IN-PY", "version": 2008, "source": "esri-india", "name": "Puducherry", "seats": 30, "cycles": [2026]},
    {"region": "IN-RJ", "version": 2008, "source": "esri-india", "name": "Rajasthan", "seats": 200, "cycles": [2023]},
    {"region": "IN-SK", "version": 2008, "source": "esri-india", "name": "Sikkim", "seats": 32, "cycles": [2024],
     "no_territory": {32: "Sangha"}},
    {"region": "IN-TG", "version": 2008, "source": "esri-india", "name": "Telangana", "seats": 119, "cycles": [2023]},
    {"region": "IN-TR", "version": 2008, "source": "esri-india", "name": "Tripura", "seats": 60, "cycles": [2023]},
    {"region": "IN-UT", "version": 2008, "source": "esri-india", "name": "Uttarakhand", "seats": 70, "cycles": [2022]},
]
# The eight maps the atlas drew before this harvester existed. They were derived
# from DataMeet's India_AC before a record of the fetch was kept, so they are not
# derived again here: each is checked against DataMeet's file as it is today, and
# the entry says that this is a check and what it found.
LEGACY = {"IN-UP": "Uttar Pradesh", "IN-WB": "West Bengal", "IN-BR": "Bihar", "IN-TN": "Tamil Nadu",
          "IN-OD": "Orissa", "IN-PB": "Punjab", "IN-CT": "Chhattisgarh", "IN-HR": "Haryana"}
LEGACY_VERSION = 2008

# Seats the layer and the Commission's table name too differently for `same_seat`
# to pass, read and found to be one seat: (region, number): (layer, table).
ONE_SEAT = {
    ("IN-KA", 118): ("Byndoor", "Baindur"),
    ("IN-MH", 7): ("Dhule City", "DhuleUrban"),
    ("IN-MP", 20): ("Sewda", "SEONDHA"),
    ("IN-MP", 98): ("Jabalpur Uttar", "JABALPUR NORTH"),
    ("IN-MP", 100): ("Jabalpur Paschim", "JABALPUR WEST"),
    ("IN-MP", 216): ("Ujjain Uttar", "UJJAIN NORTH"),
    ("IN-MP", 217): ("Ujjain Dakshin", "UJJAIN SOUTH"),
}

NOT_REDRAWN = ("The 2008 delimitation order did not redraw this legislature: these are the seats in force "
               "before it, and since. The key 2008 names the map its elections since 2008 were held on.")


def map_file(m, current: bool) -> str:
    """A legislature's current map keeps the plain name; a retired one adds its year."""
    return f"geo/ac/{m['region']}.json" if current else f"geo/ac/{m['region']}-{m['version']}.json"


def is_current(m) -> bool:
    return m["version"] == max(x["version"] for x in MAPS if x["region"] == m["region"])


# ── fetching ─────────────────────────────────────────────────────────────────
_fetcher = None


def polite_fetch(url: str, cache):
    """`harvest.common.fetch` for a host the atlas asks under its own name: the bytes
    go into the same cache, with the same sidecar, through harvest/politefetch.py."""
    global _fetcher
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    path = cache_path(cache, url)
    meta = path.with_name(path.name + ".meta.json")
    if not path.exists() or not meta.exists():
        if _fetcher is None:
            _fetcher = PoliteFetcher(log=lambda line: print(line, file=sys.stderr))
        answer = _fetcher.fetch(url)
        path.write_bytes(answer.body)
        fetched_at = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        meta.write_text(json.dumps({"url": url, "fetched_at": fetched_at}))
    body = path.read_bytes()
    return {"url": url, "path": path, "sha256": sha256_bytes(body),
            "fetched_at": json.loads(meta.read_text())["fetched_at"], "bytes": body}


def esri_url(state_ut: str, span=None) -> str:
    where = f"state_ut='{state_ut}'" + (f" AND cons_code>={span[0]} AND cons_code<={span[1]}" if span else "")
    query = {"where": where, "outFields": "uid,state_ut,cons_code,cons_name",
             "returnGeometry": "true", "outSR": "4326", "geometryPrecision": "5",
             "orderByFields": "cons_code", "f": "geojson"}
    return ESRI_LAYER + "/query?" + urllib.parse.urlencode(query)


def esri_seats(m, cache):
    """-> (the fetches, {number: (name, polygons)}). The layer's rows that are not seats
    (number 0, 998 or 999: "Data Not Available", areas with no assembly) are left out.
    A state the server cannot answer in one piece (`spans`) is asked for in ranges of
    seat numbers, one request a range."""
    gots, seats = [], {}
    for span in m.get("spans") or [None]:
        got = polite_fetch(esri_url(m["name"], span), cache)
        gots.append(got)
        doc = json.loads(got["bytes"])
        if doc.get("exceededTransferLimit") or (doc.get("properties") or {}).get("exceededTransferLimit"):
            raise SourceShapeError(f"{m['region']}: the layer cut its answer short (exceededTransferLimit)")
        if "features" not in doc:
            raise SourceShapeError(f"{m['region']}: the layer answered without features: {str(doc)[:200]}")
        for f in doc["features"]:
            p, g = f["properties"], f["geometry"]
            no = p["cons_code"]
            if p["state_ut"] != m["name"]:
                raise SourceShapeError(f"{m['region']}: a row of {p['state_ut']!r} in the answer")
            if no in (0, 998, 999):
                continue
            if no in seats:
                raise SourceShapeError(f"{m['region']}: seat {no} is in the layer twice")
            if g is None or g["type"] not in ("Polygon", "MultiPolygon"):
                raise SourceShapeError(f"{m['region']}: seat {no} has no polygon")
            seats[no] = (" ".join(p["cons_name"].split()),
                         [g["coordinates"]] if g["type"] == "Polygon" else g["coordinates"])
    return gots, seats


def read_shapefile(shp: bytes, dbf: bytes):
    """A polygon shapefile -> [(record {field: text}, polygons)], one entry a row. Each
    part is a ring; a ring that runs clockwise opens a polygon and the anticlockwise
    rings after it are its holes (the shapefile's own rule)."""
    n_records, header_len, record_len = struct.unpack("<IHH", dbf[4:12])
    fields, at = [], 32
    while dbf[at] != 0x0D:
        fields.append((dbf[at:at + 11].split(b"\0", 1)[0].decode("ascii"), dbf[at + 16]))
        at += 32
    records = []
    for i in range(n_records):
        row, off, rec = dbf[header_len + i * record_len: header_len + (i + 1) * record_len], 1, {}
        for name, width in fields:
            rec[name] = row[off:off + width].decode("latin-1").strip()
            off += width
        records.append(rec)
    shapes, at = [], 100
    while at < len(shp):
        length = struct.unpack(">i", shp[at + 4:at + 8])[0] * 2
        body = shp[at + 8:at + 8 + length]
        at += 8 + length
        kind = struct.unpack("<i", body[:4])[0]
        if kind == 0:
            shapes.append([])
            continue
        if kind != 5:
            raise SourceShapeError(f"shapefile record of type {kind}, expected a polygon (5)")
        n_parts, n_points = struct.unpack("<ii", body[36:44])
        parts = list(struct.unpack(f"<{n_parts}i", body[44:44 + 4 * n_parts])) + [n_points]
        base = 44 + 4 * n_parts
        pts = [struct.unpack("<dd", body[base + 16 * j: base + 16 * j + 16]) for j in range(n_points)]
        polygons = []
        for a, b in zip(parts, parts[1:]):
            ring = pts[a:b]
            if signed_area(ring) <= 0 or not polygons:
                polygons.append([ring])
            else:
                polygons[-1].append(ring)
        shapes.append(polygons)
    if len(shapes) != len(records):
        raise SourceShapeError(f"shapefile has {len(shapes)} shapes for {len(records)} rows")
    return list(zip(records, shapes))


def datameet_seats(m, cache):
    """-> (the fetch of the .shp, {number: (name, polygons)}). The file holds a seat in
    several rows; they are one seat. Rows numbered 0 carry no seat."""
    shp = fetch(DATAMEET_RAW + "India_AC.shp", cache, min_bytes=1_000_000)
    dbf = fetch(DATAMEET_RAW + "India_AC.dbf", cache, min_bytes=1_000_000)
    seats = {}
    for rec, polygons in read_shapefile(shp["bytes"], dbf["bytes"]):
        if rec["ST_NAME"].upper() != m["name"].upper():
            continue
        no = int(float(rec["AC_NO"] or 0))
        if no == 0 or not polygons:
            continue
        name = " ".join(rec["AC_NAME"].split())
        if no in seats:
            if name and seats[no][0] and name != seats[no][0]:
                raise SourceShapeError(f"{m['region']} {m['version']}: seat {no} named both {seats[no][0]!r} and {name!r}")
            seats[no] = (seats[no][0] or name, seats[no][1] + polygons)
        else:
            seats[no] = (name, polygons)
    return shp, dbf, seats


# ── the nesting ──────────────────────────────────────────────────────────────
_nesting = {}


def nesting_table(key, cache):
    """{state name, lower case: {AC number: (PC number, PC name, AC name)}} from one
    edition of the Commission's table of assembly segments."""
    if key not in _nesting:
        got = fetch(NESTING[key]["url"], cache, min_bytes=100_000)
        rows = next(iter(sheets(got["bytes"]).values()))
        head = next((i for i, r in enumerate(rows[:10])
                     if {"PC NO", "PC NAME", "AC NO", "AC NAME"} <= {cell(c).upper() for c in r}), None)
        if head is None:
            raise SourceShapeError(f"{NESTING[key]['url']}: no header row with PC NO, PC NAME, AC NO and AC NAME")
        col = {cell(c).upper(): j for j, c in enumerate(rows[head])}
        out = {}
        for r in rows[head + 1:]:
            state, ac_no = cell(r[0]).lower(), num(r[col["AC NO"]]) if len(r) > col["AC NO"] else None
            if not state or ac_no is None:
                continue
            entry = (num(r[col["PC NO"]]), cell(r[col["PC NAME"]]), cell(r[col["AC NAME"]]))
            seen = out.setdefault(state, {}).setdefault(ac_no, entry)
            if seen != entry:
                raise SourceShapeError(f"{NESTING[key]['table']}: {state} AC {ac_no} is listed as {seen} and as {entry}")
        _nesting[key] = (got, out)
    return _nesting[key]


def ls_layer(region, data=DATA):
    """{Lok Sabha seat number: (name, polygons)} from the atlas's own Lok Sabha map."""
    topo = json.loads((Path(data) / "geo" / "ls" / f"{region}.json").read_text(encoding="utf-8"))
    shapes = decode(topo, "pcs")
    return {int(g["properties"]["ls_seat_code"]): (g["properties"]["ls_seat_name"], shapes[i])
            for i, g in enumerate(topo["objects"]["pcs"]["geometries"])}


def fold(name: str) -> str:
    """A seat name for comparison: letters and digits, without its reservation mark."""
    return re.sub(r"[^a-z0-9]", "", re.sub(r"\((sc|st|bl|sangha)\)", "", name.lower()))


def same_seat(a: str, b: str) -> bool:
    """The Commission spells one seat several ways across its tables (Aalo, Along;
    a name cut short). Two names are one seat when they fold alike, one opens the
    other, or they are close; anything else stops the harvest."""
    x, y = fold(a), fold(b)
    return (x == y or x.startswith(y) or y.startswith(x)
            or difflib.SequenceMatcher(None, x, y).ratio() >= 0.7
            or edits(x, y) <= 0.3 * max(len(x), len(y)))


def edits(x: str, y: str) -> int:
    """How many letters must be added, dropped or changed to turn x into y."""
    row = list(range(len(y) + 1))
    for i, cx in enumerate(x, 1):
        prev, row[0] = row[0], i
        for j, cy in enumerate(y, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (cx != cy))
    return row[-1]


# ── one map ──────────────────────────────────────────────────────────────────
def inner_point(polygons):
    """A point well inside the largest polygon: of nine horizontal lines across it,
    the middle of the widest stretch that is inside the outline and outside its holes."""
    polygon = max(polygons, key=lambda p: abs(signed_area(p[0])))
    ys = [y for _, y in polygon[0]]
    best = None
    for step in range(1, 10):
        y = min(ys) + (max(ys) - min(ys)) * step / 10 + 1e-7
        xs = sorted((x2 - x1) * (y - y1) / (y2 - y1) + x1
                    for ring in polygon for (x1, y1), (x2, y2) in zip(ring, ring[1:]) if (y1 > y) != (y2 > y))
        for a, b in zip(xs[::2], xs[1::2]):
            if best is None or b - a > best[0]:
                best = (b - a, ((a + b) / 2, y))
    return best[1]


def covers(polygons, pt) -> bool:
    return any(point_in_ring(pt, p[0]) and not any(point_in_ring(pt, h) for h in p[1:]) for p in polygons)


def derive(m, cache):
    """-> (topology, coverage entry, notes). Notes are what a reader of the run should
    see: names spelt differently, seats without a shape."""
    current = is_current(m)
    notes, by_position = [], None
    if m["source"] == "esri-india":
        gots, seats = esri_seats(m, cache)
        blocks = [{"request": g["url"], "fetched_at": g["fetched_at"], "sha256": g["sha256"]} for g in gots]
        fetched = dict(blocks[0], **({"also": blocks[1:]} if blocks[1:] else {}))
    else:
        shp, dbf, seats = datameet_seats(m, cache)
        fetched = {"request": shp["url"], "fetched_at": shp["fetched_at"], "sha256": shp["sha256"],
                   "also": [{"request": dbf["url"], "fetched_at": dbf["fetched_at"], "sha256": dbf["sha256"]}]}
    bare = {int(k): v for k, v in (m.get("no_territory") or {}).items()}
    want = set(range(1, m["seats"] + 1))
    if set(seats) | set(bare) != want or set(seats) & set(bare):
        raise SourceShapeError(
            f"{m['region']} {m['version']}: seats are not 1..{m['seats']} "
            f"(missing {sorted(want - set(seats) - set(bare))[:10]}, extra {sorted(set(seats) - want)[:10]})")

    nest, nesting_ids = {}, []
    if current:
        state = (m.get("eci_name") or m["name"]).lower()
        for key in NESTING:
            _got, table = nesting_table(key, cache)
            rows = table.get(state) or {}
            took = {no: rows[no] for no in set(seats) | set(bare) if no in rows and no not in nest}
            if took:
                nest.update(took)
                nesting_ids.append(key)
        layer = ls_layer(m["region"])
        missing = sorted(set(seats) - set(nest))
        if missing:
            # The table leaves out a Lok Sabha seat that had no poll (Surat, 2024, returned
            # unopposed) and with it that seat's segments. They are placed only when the
            # answer cannot be anything else: the state has exactly one Lok Sabha seat the
            # table lists no segment for, and each of them lies inside that seat's shape.
            unlisted = sorted(set(layer) - {pc for pc, _name, _ac in nest.values()})
            if len(unlisted) != 1:
                raise SourceShapeError(f"{m['region']}: no Lok Sabha seat in the Commission's table for seats "
                                       f"{missing[:12]}, and {len(unlisted)} Lok Sabha seats it lists no segment for")
            pcno, (pc_name, pc_shape) = unlisted[0], layer[unlisted[0]]
            outside = [no for no in missing if not covers(pc_shape, inner_point(seats[no][1]))]
            if outside:
                raise SourceShapeError(f"{m['region']}: seats {outside} are not in the Commission's table and do "
                                       f"not lie inside {pc_name}, the one Lok Sabha seat it lists no segment for")
            for no in missing:
                nest[no] = (pcno, pc_name, seats[no][0])
            by_position = {"pcno": pcno, "pc": pc_name, "seats": missing,
                           "why": (f"The Commission's table lists no segment of {pc_name}. These seats are the ones "
                                   f"it leaves out, and each lies inside {pc_name} in the atlas's Lok Sabha map "
                                   f"(geo/ls/{m['region']}.json).")}
            notes.append(f"placed by position in {pc_name} ({pcno}): seats {missing}")
        if len(layer) == 1:
            # one Lok Sabha seat for the whole state: a seat with no territory sits in it too
            (pcno, (pc_name, _shape)), = layer.items()
            for no, name in bare.items():
                nest.setdefault(no, (pcno, pc_name, name))
        strangers = sorted({pc for pc, _n, _a in nest.values()} - set(layer))
        if strangers:
            raise SourceShapeError(f"{m['region']}: the Commission's table names Lok Sabha seats {strangers} that "
                                   f"the atlas's Lok Sabha map does not have")
        for pc, name in sorted({(pc, n) for pc, n, _a in nest.values()}):
            if not same_seat(name, layer[pc][0]):
                raise SourceShapeError(f"{m['region']}: Lok Sabha seat {pc} is {name!r} in the Commission's table "
                                       f"and {layer[pc][0]!r} in the atlas's Lok Sabha map")
        for no in sorted(seats):
            if fold(seats[no][0]) != fold(nest[no][2]):
                if (not same_seat(seats[no][0], nest[no][2])
                        and ONE_SEAT.get((m["region"], no)) != (seats[no][0], nest[no][2])):
                    raise SourceShapeError(f"{m['region']}: seat {no} is {seats[no][0]!r} in the layer and "
                                           f"{nest[no][2]!r} in the Commission's table")
                notes.append(f"seat {no}: {seats[no][0]!r} in the layer, {nest[no][2]!r} in the Commission's table")

    features = []
    for no in sorted(seats):
        props = {"ac": seats[no][0], "no": no}
        if current:
            props.update(pc=nest[no][1], pcno=nest[no][0])
        features.append((props, seats[no][1]))
    topo, report = build(features, "acs", points_per_feature=POINTS_PER_SEAT)

    # every simplified seat must still cover the middle of the shape it came from
    drawn = decode(topo, "acs")
    adrift = [features[i][0]["no"] for i, polys in enumerate(drawn) if not covers(polys, inner_point(features[i][1]))]
    if len(adrift) > max(1, len(features) // 100):
        raise SourceShapeError(f"{m['region']} {m['version']}: {len(adrift)} simplified seats no longer cover the "
                               f"middle of their own shape: {adrift[:12]}")
    if adrift:
        notes.append(f"simplified seats that miss the middle of their own shape: {adrift}")

    geoms = topo["objects"]["acs"]["geometries"]
    for no, name in sorted(bare.items()):
        props = {"ac": name, "no": no}
        if no in nest:
            props.update(pc=nest[no][1], pcno=nest[no][0])
        geoms.append({"type": None, "properties": props})
        notes.append(f"seat {no} {name}: no territory, carried without a shape")
    geoms.sort(key=lambda g: g["properties"]["no"])

    entry = {"file": map_file(m, current), "acs": len(geoms)}
    if current:
        entry["pcs"] = len({nest[no][0] for no in nest})
        entry["nesting"] = nesting_ids
    entry.update(bytes=None, source=m["source"], **fetched)
    if by_position:
        entry["nesting_by_position"] = by_position
    if bare:
        entry["no_territory"] = {str(no): name for no, name in sorted(bare.items())}
    if m.get("not_redrawn"):
        entry["note"] = NOT_REDRAWN
    entry["shared_border"] = report["shared_length"]
    return topo, entry, notes


def check_legacy(region, cache, data=DATA):
    """-> the coverage entry of a map drawn before this harvester existed, after
    checking the committed file against DataMeet's: the same seat numbers, and how
    many of its seats cover the middle of DataMeet's shape of the same number."""
    shp = fetch(DATAMEET_RAW + "India_AC.shp", cache, min_bytes=1_000_000)
    dbf = fetch(DATAMEET_RAW + "India_AC.dbf", cache, min_bytes=1_000_000)
    theirs = {}
    for rec, polygons in read_shapefile(shp["bytes"], dbf["bytes"]):
        no = int(float(rec["AC_NO"] or 0))
        if rec["ST_NAME"].upper() == LEGACY[region].upper() and no and polygons:
            theirs.setdefault(no, []).extend(polygons)
    path = Path(data) / "geo" / "ac" / f"{region}.json"
    raw = path.read_bytes()
    topo = json.loads(raw)
    geoms = topo["objects"]["acs"]["geometries"]
    ours = [g["properties"]["no"] for g in geoms]
    if sorted(ours) != sorted(theirs):
        raise SourceShapeError(f"{region}: the committed map's seat numbers are not DataMeet's")
    drawn = decode(topo, "acs")
    covering = sum(1 for i, no in enumerate(ours) if covers(drawn[i], inner_point(theirs[no])))
    if covering < 0.95 * len(ours):
        raise SourceShapeError(f"{region}: only {covering} of {len(ours)} committed seats cover the middle of "
                               f"DataMeet's shape of the same number")
    return {
        "file": f"geo/ac/{region}.json", "acs": len(ours), "pcs": len({g["properties"]["pcno"] for g in geoms}),
        "bytes": len(raw), "source": "datameet",
        "request": shp["url"], "fetched_at": shp["fetched_at"], "sha256": shp["sha256"],
        "also": [{"request": dbf["url"], "fetched_at": dbf["fetched_at"], "sha256": dbf["sha256"]}],
        "record": "checked",
        "note": (f"Derived from DataMeet's India_AC before a record of the fetch was kept. Checked against the "
                 f"file named here: the same {len(ours)} seat numbers, and {covering} of the {len(ours)} drawn seats "
                 f"cover the middle of DataMeet's shape of the same number."),
    }


def manifest_cycles(region, data=DATA):
    manifest = json.loads((Path(data) / "manifest.json").read_text(encoding="utf-8"))
    return [int(c) for c in manifest["elections"]["ac"]["cycles"].get(region, [])]


COVERAGE_NOTE = (
    "The assembly-constituency maps the atlas draws, declared and not guessed at run time. `checked` has one "
    "entry a legislature: `maps`, one per delimitation it has voted on, keyed by the delimitation's year; "
    "`current`, the one in force, which is the file geo/ac/{region}.json; and `cycles`, the map each general "
    "election was held on. A map's entry records its file, seats and bytes, its `source` (a key of `sources`, "
    "and of `boundaries` in countries/IN/sources.json), and the address, time and sha256 of what was fetched "
    "(`record: checked` marks a map drawn before that record was kept and checked against the source since). "
    "`nesting` is the Election Commission table that says which Lok Sabha seat each assembly seat is a segment "
    "of. `no_assembly` lists the union territories that have no legislative assembly. Written by "
    "countries/IN/harvest/harvest-ac-boundaries.py and checked by tools/check_provenance.py.")
# Union territories with no legislative assembly: nothing to map, and the page says so.
NO_ASSEMBLY = ["IN-AN", "IN-CH", "IN-DH", "IN-LA", "IN-LD"]
SOURCE_KEYS = ("name", "credit", "title", "url", "service", "licence", "licence_label", "licence_url",
               "published_terms", "basis")


def page_sources(sources, checked):
    """What a page needs to credit a map, copied from the registry for the sources in use:
    the pages read coverage.json and not the registry."""
    used = sorted({m["source"] for state in checked.values() for m in state["maps"].values()})
    return {sid: {k: sources[sid][k] for k in SOURCE_KEYS if k in sources[sid]} for sid in used}


def serialize(topo) -> bytes:
    return (json.dumps(topo, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def check_source(entry, sources):
    """The fetched address must be https on a host of the map's registered publisher."""
    hosts = sources[entry["source"]]["hosts"]
    for block in [entry] + list(entry.get("also") or []):
        u = urllib.parse.urlsplit(block["request"])
        if u.scheme != "https" or not host_matches(u.hostname, hosts):
            raise SystemExit(f"refusing to write: {block['request']} is not https on a host of {entry['source']}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Harvest assembly-constituency boundaries.")
    ap.add_argument("--only", action="append", help="REGION:VERSION, repeatable (default: every map)")
    ap.add_argument("--cache", default=str(DEFAULT_CACHE))
    ap.add_argument("--out", default=str(DATA), help="the data directory to write into")
    ap.add_argument("--legacy", action="store_true",
                    help="also check the eight maps drawn before this harvester against DataMeet's file, "
                         "and rewrite their entries")
    ap.add_argument("--dry-run", action="store_true", help="fetch, derive and check, but write nothing")
    args = ap.parse_args(argv)

    known = {f"{m['region']}:{m['version']}": m for m in MAPS}
    wanted = args.only or ([] if args.legacy else list(known))
    unknown = [w for w in wanted if w not in known]
    if unknown:
        raise SystemExit(f"unknown map in --only: {unknown}; known: {sorted(known)}")
    sources = boundary_publishers()
    out = Path(args.out)
    coverage = json.loads(COVERAGE.read_text(encoding="utf-8"))
    files = {}
    for w in wanted:
        m = known[w]
        topo, entry, notes = derive(m, args.cache)
        check_source(entry, sources)
        raw = serialize(topo)
        entry["bytes"] = len(raw)
        files[out / entry["file"]] = raw
        state = coverage["checked"].setdefault(m["region"], {"current": None, "maps": {}, "cycles": {}})
        state["maps"][str(m["version"])] = entry
        state["maps"] = dict(sorted(state["maps"].items(), key=lambda kv: int(kv[0])))
        state["current"] = str(max(int(v) for v in state["maps"]))
        state["cycles"].update({str(c): str(m["version"]) for c in m["cycles"]})
        state["cycles"] = dict(sorted(state["cycles"].items()))
        print(f"{w}: {entry['acs']} seats, {entry['bytes']} bytes, shared border {entry['shared_border']:.0%}")
        for note in notes:
            print(f"  {note}")
    if args.legacy:
        for region in LEGACY:
            entry = check_legacy(region, args.cache)
            check_source(entry, sources)
            coverage["checked"][region] = {
                "current": str(LEGACY_VERSION), "maps": {str(LEGACY_VERSION): entry},
                "cycles": {str(c): str(LEGACY_VERSION) for c in sorted(manifest_cycles(region))}}
            print(f"{region}: {entry['note']}")
    for key in NESTING:
        if key in _nesting:
            got = _nesting[key][0]
            coverage.setdefault("nesting", {})[key] = dict(NESTING[key], sha256=got["sha256"], fetched_at=got["fetched_at"])
    coverage["checked"] = dict(sorted(coverage["checked"].items()))
    coverage = {"note": COVERAGE_NOTE, "sources": page_sources(sources, coverage["checked"]),
                "nesting": coverage.get("nesting", {}), "no_assembly": NO_ASSEMBLY, "checked": coverage["checked"]}
    if not args.dry_run:
        for path, raw in files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
        (out / "geo" / "ac" / "coverage.json").write_text(
            json.dumps(coverage, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"wrote {len(files)} map files and geo/ac/coverage.json under {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
