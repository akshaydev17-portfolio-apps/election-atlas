#!/usr/bin/env python3
"""The assembly-boundary harvester: what it asks for, what it refuses, and that the
committed maps are the ones it writes.

    python3 countries/IN/tests/test_harvest_ac_boundaries.py

No test here touches the network: the layer's answers, the Commission's table and
the Lok Sabha map are small stand-ins built in the test.
"""
import importlib.util
import json
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent
HARVEST = HERE.parent / "harvest"
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))
from harvest.common import SourceShapeError  # noqa: E402
from standin import StandIn  # noqa: E402

spec = importlib.util.spec_from_file_location("harvest_ac_boundaries", HARVEST / "harvest-ac-boundaries.py")
hb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hb)

COVERAGE = json.loads((REPO / "data" / "geo" / "ac" / "coverage.json").read_text())


def box(x, y, side=1.0):
    return [[(x, y), (x + side, y), (x + side, y + side), (x, y + side), (x, y)]]


def feature(no, name, x, y, state="Testland"):
    return {"type": "Feature", "properties": {"uid": no, "state_ut": state, "cons_code": no, "cons_name": name},
            "geometry": {"type": "Polygon", "coordinates": [[list(p) for p in box(x, y)[0]]]}}


def answer(features, **extra):
    body = json.dumps({"type": "FeatureCollection", "features": features, **extra}).encode()
    return {"url": "https://livingatlas.esri.in/x", "sha256": "a" * 64, "fetched_at": "2026-12-29T00:00:00Z", "bytes": body}


class Asking(unittest.TestCase):
    def test_one_request_a_state_for_the_four_fields_in_degrees_as_geojson(self):
        u = urlsplit(hb.esri_url("Goa"))
        self.assertEqual(u.scheme + "://" + u.netloc + u.path, hb.ESRI_LAYER + "/query")
        self.assertEqual(u.hostname, "livingatlas.esri.in")
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        self.assertEqual(q, {"where": "state_ut='Goa'", "outFields": "uid,state_ut,cons_code,cons_name",
                             "returnGeometry": "true", "outSR": "4326", "geometryPrecision": "5",
                             "orderByFields": "cons_code", "f": "geojson"})

    def test_a_state_too_large_for_one_answer_is_asked_for_in_ranges_of_seat_numbers(self):
        q = parse_qs(urlsplit(hb.esri_url("Madhya Pradesh", (116, 230))).query)
        self.assertEqual(q["where"], ["state_ut='Madhya Pradesh' AND cons_code>=116 AND cons_code<=230"])

    def test_the_layer_is_asked_through_the_polite_fetcher_under_the_atlas_name(self):
        with StandIn(lambda request: (200, {}, b'{"features": []}')) as host, \
                tempfile.TemporaryDirectory() as cache, mock.patch.object(hb, "_fetcher", None):
            first = hb.polite_fetch(host.url("/query?f=geojson"), cache)
            again = hb.polite_fetch(host.url("/query?f=geojson"), cache)
        self.assertEqual([r.path for r in host.requests], ["/query?f=geojson"], "a cached answer is not asked for twice")
        self.assertEqual(host.requests[0].headers["user-agent"], "Election Atlas (+https://akshayprabhakant.com/elections/)")
        self.assertEqual(first["sha256"], again["sha256"])
        self.assertEqual(first["fetched_at"], again["fetched_at"])
        self.assertRegex(first["fetched_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")


class TheLayersAnswer(unittest.TestCase):
    M = {"region": "IN-XX", "version": 2008, "source": "esri-india", "name": "Testland", "seats": 2, "cycles": [2024]}

    def seats(self, features, **extra):
        with mock.patch.object(hb, "polite_fetch", return_value=answer(features, **extra)):
            return hb.esri_seats(self.M, "unused")[1]

    def test_rows_that_are_not_seats_are_left_out(self):
        got = self.seats([feature(0, "Data Not Available", 9, 9), feature(1, " Alpha  East ", 0, 0),
                          feature(2, "Beta", 1, 0), feature(998, "No Assembly", 5, 5), feature(999, "x", 6, 6)])
        self.assertEqual({no: name for no, (name, _polys) in got.items()}, {1: "Alpha East", 2: "Beta"})

    def test_a_hyphen_the_layer_lost_is_put_back(self):
        got = self.seats([feature(1, "Hajo\x02 Sualkuchi", 0, 0)])
        self.assertEqual(got[1][0], "Hajo-Sualkuchi")

    def test_an_answer_cut_short_is_refused(self):
        with self.assertRaisesRegex(SourceShapeError, "cut its answer short"):
            self.seats([feature(1, "Alpha", 0, 0)], exceededTransferLimit=True)

    def test_a_seat_listed_twice_is_refused(self):
        with self.assertRaisesRegex(SourceShapeError, "seat 1 is in the layer twice"):
            self.seats([feature(1, "Alpha", 0, 0), feature(1, "Alpha", 1, 0)])

    def test_another_states_row_is_refused(self):
        with self.assertRaisesRegex(SourceShapeError, "a row of 'Elsewhere'"):
            self.seats([feature(1, "Alpha", 0, 0, state="Elsewhere")])

    def test_an_error_answer_is_refused(self):
        with mock.patch.object(hb, "polite_fetch", return_value=dict(answer([]), bytes=b'{"error": {"code": 500}}')):
            with self.assertRaisesRegex(SourceShapeError, "answered without features"):
                hb.esri_seats(self.M, "unused")


class Names(unittest.TestCase):
    def test_one_seat_spelt_two_ways_is_one_seat(self):
        for a, b in (("Doomadooma", "Doomdooma"), ("Aalo West", "Along (West)"), ("Mariyang Geku", "Mariyang"),
                     ("Yoksam Tashiding", "YUKSOM TASHIDING"), ("Kamraj Nagar", "KAMARAJ NAGAR"),
                     ("Pamgarh (SC)", "PAMGARH")):
            self.assertTrue(hb.same_seat(a, b), (a, b))

    def test_two_different_seats_are_not(self):
        for a, b in (("Panaji", "Margao"), ("Sewda", "SEONDHA"), ("Byndoor", "Baindur"), ("Jabalpur Uttar", "JABALPUR NORTH")):
            self.assertFalse(hb.same_seat(a, b), (a, b))

    def test_the_pairs_read_and_accepted_by_hand_are_exactly_the_ones_the_rule_refuses(self):
        for (region, no), (layer, table) in hb.ONE_SEAT.items():
            around = [name for (r, _no), (_layer, name) in hb.ONE_SEAT.items() if r == region]
            self.assertFalse(hb.same_seat(layer, table, around), (region, no))

    def test_a_name_that_is_or_is_closer_to_a_neighbours_is_another_seat(self):
        self.assertFalse(hb.same_seat("South Tura", "NORTH TURA", ["NORTH TURA", "SOUTH TURA"]))
        self.assertFalse(hb.same_seat("Jaipur", "JAIPUR RURAL", ["JAIPUR RURAL", "JAIPUR"]))
        self.assertFalse(hb.same_seat("Goa Norht", "GOA SOUTH", ["GOA SOUTH", "GOA NORTH"]))
        self.assertTrue(hb.same_seat("Kopri Pachpakhadi", "KOPRI", ["KOPRI", "OVALA MAJIWADA"]))

    def test_edits_counts_letters(self):
        self.assertEqual(hb.edits("kitten", "sitting"), 3)
        self.assertEqual(hb.edits("", "abc"), 3)
        self.assertEqual(hb.edits("same", "same"), 0)


class Shapefile(unittest.TestCase):
    """The reader of DataMeet's file: a polygon shapefile and its table."""

    @staticmethod
    def files(rows):
        fields = [("ST_NAME", 12), ("AC_NO", 4), ("AC_NAME", 12)]
        header_len, record_len = 32 + 32 * len(fields) + 1, 1 + sum(w for _, w in fields)
        dbf = bytearray(32)
        dbf[4:12] = struct.pack("<IHH", len(rows), header_len, record_len)
        for name, width in fields:
            d = bytearray(32)
            d[:len(name)] = name.encode()
            d[11:12], d[16] = b"C", width
            dbf += d
        dbf += b"\x0d"
        shp = bytearray(100)
        for i, (state, no, name, rings) in enumerate(rows, 1):
            dbf += b" " + b"".join(str(v).ljust(w).encode() for v, (_, w) in zip((state, no, name), fields))
            points = [p for ring in rings for p in ring]
            starts, at = [], 0
            for ring in rings:
                starts.append(at)
                at += len(ring)
            body = struct.pack("<i", 5) + struct.pack("<4d", 0, 0, 0, 0) + struct.pack("<ii", len(rings), len(points))
            body += struct.pack(f"<{len(rings)}i", *starts) + b"".join(struct.pack("<dd", *p) for p in points)
            shp += struct.pack(">ii", i, len(body) // 2) + body
        return bytes(shp), bytes(dbf)

    def test_rows_and_rings_are_read_with_holes_under_their_polygon(self):
        outer = [(0, 0), (0, 4), (4, 4), (4, 0), (0, 0)]            # clockwise: an outline
        hole = [(1, 1), (2, 1), (2, 2), (1, 2), (1, 1)]             # anticlockwise: its hole
        island = [(9, 9), (9, 10), (10, 10), (10, 9), (9, 9)]
        shp, dbf = self.files([("ASSAM", 7, "Dhubri", [outer, hole, island]), ("ASSAM", 8, "Gauripur", [island])])
        rows = hb.read_shapefile(shp, dbf)
        self.assertEqual([r for r, _ in rows], [{"ST_NAME": "ASSAM", "AC_NO": "7", "AC_NAME": "Dhubri"},
                                                {"ST_NAME": "ASSAM", "AC_NO": "8", "AC_NAME": "Gauripur"}])
        self.assertEqual([[len(p) for p in polys] for _, polys in rows], [[2, 1], [1]])

    def test_a_seat_in_several_rows_is_one_seat_and_row_0_is_none(self):
        a = [(0, 0), (0, 1), (1, 1), (1, 0), (0, 0)]
        b = [(1, 0), (1, 1), (2, 1), (2, 0), (1, 0)]
        shp, dbf = self.files([("ASSAM", 1, "Ratabari", [a]), ("ASSAM", 1, "Ratabari", [b]), ("ASSAM", 0, "", [a]),
                               ("BIHAR", 1, "Valmiki", [a])])
        fetched = [dict(answer([]), bytes=shp), dict(answer([]), bytes=dbf)]
        m = {"region": "IN-AS", "version": 1976, "name": "Assam"}
        with mock.patch.object(hb, "fetch", side_effect=fetched):
            _shp, _dbf, seats = hb.datameet_seats(m, "unused")
        self.assertEqual(list(seats), [1])
        self.assertEqual(seats[1][0], "Ratabari")
        self.assertEqual(len(seats[1][1]), 2)


class Deriving(unittest.TestCase):
    """One map from stand-in sources: four unit squares in a row, two Lok Sabha seats."""

    M = {"region": "IN-XX", "version": 2008, "source": "esri-india", "name": "Testland", "seats": 4, "cycles": [2024]}
    NAMES = {1: "Alpha", 2: "Beta", 3: "Gamma", 4: "Delta"}

    def derive(self, m=None, seats=None, table=None, layer=None):
        m = m or self.M
        seats = seats if seats is not None else {no: (name, [box(no - 1, 0)]) for no, name in self.NAMES.items()}
        table = table if table is not None else {no: (1 if no < 3 else 2, "West" if no < 3 else "East", name.upper())
                                                 for no, name in self.NAMES.items()}
        layer = layer or {1: ("West", [box(0, 0, 2)]), 2: ("East", [[[(2, 0), (4, 0), (4, 1), (2, 1), (2, 0)]]])}
        got = answer([])
        with mock.patch.object(hb, "MAPS", [m]), mock.patch.object(hb, "esri_seats", return_value=([got], seats)), \
                mock.patch.object(hb, "nesting_table", return_value=(got, {"testland": table})), \
                mock.patch.object(hb, "ls_layer", return_value=layer):
            return hb.derive(m, "unused")

    def test_each_seat_carries_its_name_number_and_lok_sabha_seat(self):
        topo, entry, notes = self.derive()
        props = [g["properties"] for g in topo["objects"]["acs"]["geometries"]]
        self.assertEqual(props, [{"ac": "Alpha", "no": 1, "pc": "West", "pcno": 1}, {"ac": "Beta", "no": 2, "pc": "West", "pcno": 1},
                                 {"ac": "Gamma", "no": 3, "pc": "East", "pcno": 2}, {"ac": "Delta", "no": 4, "pc": "East", "pcno": 2}])
        self.assertEqual((entry["file"], entry["acs"], entry["pcs"], entry["source"]), ("geo/ac/IN-XX.json", 4, 2, "esri-india"))
        self.assertEqual((entry["request"], entry["sha256"], entry["fetched_at"]),
                         ("https://livingatlas.esri.in/x", "a" * 64, "2026-12-29T00:00:00Z"))
        self.assertEqual(entry["nesting"], "eci-ge2024-table34")
        self.assertEqual(notes, [])

    def test_a_name_with_a_control_character_stops_the_harvest(self):
        seats = {no: (name, [box(no - 1, 0)]) for no, name in self.NAMES.items()}
        seats[2] = ("Be\x02ta", seats[2][1])
        with self.assertRaisesRegex(SourceShapeError, "seat 2 has a control character"):
            self.derive(seats=seats)
        table = {no: (1 if no < 3 else 2, "West" if no < 3 else "Ea\x02st", name) for no, name in self.NAMES.items()}
        with self.assertRaisesRegex(SourceShapeError, "seat 3 has a control character"):
            self.derive(table=table)
        old = dict(self.M, version=1976, source="datameet")
        got = answer([])
        with mock.patch.object(hb, "MAPS", [old, self.M]), mock.patch.object(hb, "datameet_seats", return_value=(got, got, seats)):
            with self.assertRaisesRegex(SourceShapeError, "seat 2 has a control character"):
                hb.derive(old, "unused")

    def test_a_missing_seat_stops_the_harvest(self):
        seats = {no: (name, [box(no - 1, 0)]) for no, name in self.NAMES.items() if no != 3}
        with self.assertRaisesRegex(SourceShapeError, r"seats are not 1\.\.4 \(missing \[3\]"):
            self.derive(seats=seats)

    def test_a_seat_beyond_the_house_stops_the_harvest(self):
        seats = {no: (f"S{no}", [box(no - 1, 0)]) for no in range(1, 6)}
        with self.assertRaisesRegex(SourceShapeError, r"extra \[5\]"):
            self.derive(seats=seats)

    def test_a_name_the_commission_does_not_give_that_seat_stops_the_harvest(self):
        table = {1: (1, "West", "ALPHA"), 2: (1, "West", "OMEGA"), 3: (2, "East", "GAMMA"), 4: (2, "East", "DELTA")}
        with self.assertRaisesRegex(SourceShapeError, "seat 2 is 'Beta' in the layer and 'OMEGA' in the Commission's table"):
            self.derive(table=table)

    def test_two_seats_with_each_others_name_stop_the_harvest(self):
        seats = {no: (name, [box(no - 1, 0)]) for no, name in {1: "South Tura", 2: "North Tura", 3: "Gamma", 4: "Delta"}.items()}
        table = {1: (1, "West", "NORTH TURA"), 2: (1, "West", "SOUTH TURA"), 3: (2, "East", "GAMMA"), 4: (2, "East", "DELTA")}
        with self.assertRaisesRegex(SourceShapeError, "seat 1 is 'South Tura' in the layer and 'NORTH TURA'"):
            self.derive(seats=seats, table=table)

    def test_two_lok_sabha_seats_with_each_others_name_stop_the_harvest(self):
        table = {no: (1 if no < 3 else 2, "Goa North" if no < 3 else "Goa South", name) for no, name in self.NAMES.items()}
        layer = {1: ("Goa South", [box(0, 0, 2)]), 2: ("Goa North", [box(2, 0, 2)])}
        with self.assertRaisesRegex(SourceShapeError, "Lok Sabha seat 1 is 'Goa North'"):
            self.derive(table=table, layer=layer)

    def test_the_two_names_the_layer_exchanges_are_corrected_and_their_shapes_kept(self):
        names = {no: f"Seat{no}" for no in range(1, 61)}
        seats = {no: (name, [box(no - 1, 0)]) for no, name in {**names, 50: "South Tura", 51: "North Tura"}.items()}
        table = {no: (1, "Tura", name) for no, name in {**names, 50: "NORTH TURA (ST)", 51: "SOUTH TURA (ST)"}.items()}
        m = dict(self.M, region="IN-ML", seats=60)
        topo, _entry, notes = self.derive(m=m, seats=seats, table=table, layer={1: ("Tura", [box(0, 0, 60)])})
        drawn = {g["properties"]["no"]: (g["properties"]["ac"], polys)
                 for g, polys in zip(topo["objects"]["acs"]["geometries"], hb.decode(topo, "acs"))}
        for no, name in ((50, "North Tura"), (51, "South Tura")):
            self.assertEqual(drawn[no][0], name)
            self.assertTrue(hb.covers(drawn[no][1], (no - 0.5, 0.5)))
        self.assertIn("seat 50: 'South Tura' in the layer, corrected to 'North Tura'", notes)

    def test_a_spelling_difference_is_noted_and_kept_as_the_layer_has_it(self):
        table = {1: (1, "West", "ALPHAA"), 2: (1, "West", "BETA"), 3: (2, "East", "GAMMA"), 4: (2, "East", "DELTA")}
        topo, _entry, notes = self.derive(table=table)
        self.assertEqual(topo["objects"]["acs"]["geometries"][0]["properties"]["ac"], "Alpha")
        self.assertEqual(notes, ["seat 1: 'Alpha' in the layer, 'ALPHAA' in the Commission's table"])

    def test_segments_of_the_one_seat_the_table_leaves_out_are_placed_by_position(self):
        table = {1: (1, "West", "ALPHA"), 2: (1, "West", "BETA")}
        topo, entry, notes = self.derive(table=table)
        props = [g["properties"] for g in topo["objects"]["acs"]["geometries"]]
        self.assertEqual([(p["no"], p["pcno"], p["pc"]) for p in props], [(1, 1, "West"), (2, 1, "West"), (3, 2, "East"), (4, 2, "East")])
        self.assertEqual(entry["nesting_by_position"]["seats"], [3, 4])
        self.assertEqual(entry["nesting_by_position"]["pcno"], 2)
        self.assertIn("placed by position in East (2): seats [3, 4]", notes)

    def test_they_are_not_placed_when_one_lies_outside_that_seat(self):
        table = {1: (1, "West", "ALPHA"), 2: (1, "West", "BETA")}
        layer = {1: ("West", [box(0, 0, 2)]), 2: ("East", [box(2, 0)])}       # East covers seat 3 only
        with self.assertRaisesRegex(SourceShapeError, r"seats \[4\] are not in the Commission's table and do not lie inside East"):
            self.derive(table=table, layer=layer)

    def test_they_are_not_placed_when_the_table_leaves_out_two_seats(self):
        table = {1: (1, "West", "ALPHA"), 2: (1, "West", "BETA")}
        layer = {1: ("West", [box(0, 0, 2)]), 2: ("East", [box(2, 0)]), 3: ("Far East", [box(3, 0)])}
        with self.assertRaisesRegex(SourceShapeError, "2 Lok Sabha seats it lists no segment for"):
            self.derive(table=table, layer=layer)

    def test_a_lok_sabha_seat_the_atlas_does_not_draw_stops_the_harvest(self):
        table = {no: (7, "Nowhere", name.upper()) for no, name in self.NAMES.items()}
        with self.assertRaisesRegex(SourceShapeError, r"names Lok Sabha seats \[7\]"):
            self.derive(table=table)

    def test_a_seat_with_no_territory_is_carried_without_a_shape(self):
        m = dict(self.M, seats=5, no_territory={5: "Sangha"})
        topo, entry, notes = self.derive(m=m)
        last = topo["objects"]["acs"]["geometries"][-1]
        self.assertEqual(last, {"type": None, "properties": {"ac": "Sangha", "no": 5}})
        self.assertEqual((entry["acs"], entry["no_territory"]), (5, {"5": "Sangha"}))
        self.assertIn("seat 5 Sangha: no territory, carried without a shape", notes)

    def test_a_map_since_redrawn_carries_no_lok_sabha_seat_and_takes_its_year_in_its_name(self):
        old = dict(self.M, version=1976, source="datameet")
        got = answer([])
        seats = {no: (name, [box(no - 1, 0)]) for no, name in self.NAMES.items()}
        with mock.patch.object(hb, "MAPS", [old, self.M]), mock.patch.object(hb, "datameet_seats", return_value=(got, got, seats)):
            topo, entry, _notes = hb.derive(old, "unused")
        self.assertEqual(entry["file"], "geo/ac/IN-XX-1976.json")
        self.assertNotIn("pcs", entry)
        self.assertEqual(topo["objects"]["acs"]["geometries"][0]["properties"], {"ac": "Alpha", "no": 1})


class TheCommittedMaps(unittest.TestCase):
    def test_the_harvester_lists_the_23_legislatures_and_the_two_earlier_maps(self):
        current = sorted(m["region"] for m in hb.MAPS if hb.is_current(m))
        self.assertEqual(len(current), 23)
        self.assertEqual(sorted((m["region"], m["version"], m["source"]) for m in hb.MAPS if not hb.is_current(m)),
                         [("IN-AS", 1976, "datameet"), ("IN-JK", 1995, "datameet")])
        self.assertTrue(all(m["source"] == "esri-india" for m in hb.MAPS if hb.is_current(m)))
        self.assertEqual(sorted(set(COVERAGE["checked"]) - set(current)),
                         ["IN-BR", "IN-CT", "IN-HR", "IN-OD", "IN-PB", "IN-TN", "IN-UP", "IN-WB"])

    def test_each_committed_entry_is_what_the_harvester_asks_for_and_writes(self):
        for m in hb.MAPS:
            entry = COVERAGE["checked"][m["region"]]["maps"][str(m["version"])]
            self.assertEqual(entry["file"], hb.map_file(m, hb.is_current(m)))
            self.assertEqual(entry["acs"], m["seats"])
            self.assertEqual(entry["source"], m["source"])
            self.assertEqual(entry.get("nesting"), hb.NESTING_ID if hb.is_current(m) else None)
            if m["source"] == "esri-india":
                asked = [entry["request"]] + [b["request"] for b in entry.get("also", [])]
                self.assertEqual(asked, [hb.esri_url(m["name"], span) for span in m.get("spans") or [None]])
            else:
                self.assertEqual(entry["request"], hb.DATAMEET_RAW + "India_AC.shp")
            for year in m["cycles"]:
                self.assertEqual(COVERAGE["checked"][m["region"]]["cycles"][str(year)], str(m["version"]))
            raw = (REPO / "data" / entry["file"]).read_bytes()
            self.assertEqual(len(raw), entry["bytes"])
            self.assertEqual(raw, hb.serialize(json.loads(raw)), "written compact, with a final newline")

    def test_no_seat_of_a_committed_map_has_a_name_closer_to_another_seats_in_the_result(self):
        for path in sorted((REPO / "countries" / "IN" / "inputs" / "results" / "ac").glob("*/*-detail.json")):
            state, year = COVERAGE["checked"][path.parent.name], path.name[:4]
            topo = json.loads((REPO / "data" / state["maps"][state["cycles"][year]]["file"]).read_bytes())
            result = {int(no): c["ac"] for no, c in json.loads(path.read_bytes())["constituencies"].items()}
            for p in (g["properties"] for g in topo["objects"]["acs"]["geometries"]):
                if p["no"] in result and hb.ONE_SEAT.get((path.parent.name, p["no"]), ("",))[0] != p["ac"]:
                    self.assertTrue(hb.same_seat(p["ac"], result[p["no"]], result.values()),
                                    (path.parent.name, year, p["no"], p["ac"], result[p["no"]]))

    def test_the_tura_seats_carry_the_names_the_commission_gives_their_numbers(self):
        topo = json.loads((REPO / "data" / "geo" / "ac" / "IN-ML.json").read_bytes())
        names = {g["properties"]["no"]: g["properties"]["ac"] for g in topo["objects"]["acs"]["geometries"]}
        self.assertEqual((names[50], names[51]), ("North Tura", "South Tura"))

    def test_no_name_on_a_committed_map_holds_a_control_character(self):
        for state in COVERAGE["checked"].values():
            for m in state["maps"].values():
                for g in json.loads((REPO / "data" / m["file"]).read_bytes())["objects"]["acs"]["geometries"]:
                    for name in (g["properties"]["ac"], g["properties"].get("pc", "")):
                        self.assertTrue(name.isprintable(), (m["file"], name))

    def test_the_record_carries_the_publishers_words_from_the_registry(self):
        sources = hb.boundary_publishers()
        self.assertEqual(COVERAGE["sources"], hb.page_sources(sources, COVERAGE["checked"]))
        esri = COVERAGE["sources"]["esri-india"]
        self.assertEqual(esri["basis"], "Reused under a licence held by the owner (owner statements 2026-12-28).")
        self.assertIn("Users are not permitted to export data for offline use.", esri["published_terms"])
        self.assertEqual(COVERAGE["no_assembly"], hb.NO_ASSEMBLY)

    def test_surat_is_the_only_seat_placed_by_position(self):
        placed = {region: m["nesting_by_position"] for region, state in COVERAGE["checked"].items()
                  for m in state["maps"].values() if "nesting_by_position" in m}
        self.assertEqual(list(placed), ["IN-GJ"])
        self.assertEqual((placed["IN-GJ"]["pc"], placed["IN-GJ"]["seats"]), ("Surat", [155, 159, 160, 161, 162, 166, 167]))

    def test_a_fetch_off_the_publishers_hosts_is_never_written(self):
        sources = hb.boundary_publishers()
        good = COVERAGE["checked"]["IN-GA"]["maps"]["2008"]
        hb.check_source(good, sources)
        for bad in ("https://example.org/query", good["request"].replace("https://", "http://")):
            with self.assertRaises(SystemExit):
                hb.check_source(dict(good, request=bad), sources)


if __name__ == "__main__":
    unittest.main()
