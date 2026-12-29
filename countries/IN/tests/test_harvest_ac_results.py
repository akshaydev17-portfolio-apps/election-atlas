#!/usr/bin/env python3
"""Assembly files must carry the party codes the rest of the atlas uses.

    python3 countries/IN/tests/test_harvest_ac_results.py
"""
import importlib.util
import io
import json
import unittest
from pathlib import Path
from unittest import mock

import openpyxl

HERE = Path(__file__).resolve().parent
HARVEST = HERE.parent / "harvest"
REPO = HERE.parents[2]
spec = importlib.util.spec_from_file_location("harvest_ac_results", HARVEST / "harvest-ac-results.py")
ac = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ac)

code_for = ac.party_code_map(json.loads((REPO / "data" / "parties.json").read_text()))
TABLE_3 = {"AAAP": "Aam Aadmi Party", "CPIM": "Communist Party of India  (Marxist)",
           "CPI(ML)(L)": "Communist Party of India  (Marxist-Leninist)  (Liberation)"}


class PartyCodes(unittest.TestCase):
    def test_eci_only_abbreviation_maps_through_its_table_3_name(self):
        self.assertEqual(code_for("AAAP", TABLE_3), "AAP")
        self.assertEqual(code_for("CPIM", TABLE_3), "CPM")

    def test_abbreviation_parties_json_knows_maps_directly(self):
        self.assertEqual(code_for("BJP", {}), "BJP")

    def test_unknown_party_keeps_its_abbreviation_letters_and_digits(self):
        self.assertEqual(code_for("CPI(ML)(L)", TABLE_3), "CPIMLL")
        self.assertEqual(code_for("﻿AIFB", {}), "AIFB")

    def test_an_entry_without_aliases_resolves_no_spelling(self):
        # the list names and colours every code that has won a seat; such an entry
        # must not pull another report's spelling of that name onto its code
        listed = {p["code"]: p for p in json.loads((REPO / "data" / "parties.json").read_text())["parties"]}
        self.assertEqual(listed["JKD"]["name"], "Jharkhand Party")
        self.assertNotIn("aliases", listed["JKD"])
        self.assertEqual(code_for("JKP", {"JKP": "Jharkhand Party"}), "JKP")
        self.assertEqual(code_for("LJPRV", {"LJPRV": "Lok Janshakti Party (Ram Vilas)"}), "LJSP")
        doc = {"parties": [{"code": "ONE", "name": "Party One", "aliases": ["P One"]}, {"code": "TWO", "name": "Party Two"}]}
        made = ac.party_code_map(doc)
        self.assertEqual(made("P1", {"P1": "Party One"}), "ONE")
        self.assertEqual(made("P2", {"P2": "Party Two"}), "P2")

    def test_abbreviation_never_overrides_its_table_3_name(self):
        self.assertEqual(code_for("TMC", {"TMC": "Thamizhaga Munnetra Congress"}), "TMC")
        self.assertEqual(code_for("TMC", {}), "AITC")

    def test_independent_and_nota_are_kept(self):
        self.assertEqual(code_for("IND", {}), "IND")
        self.assertEqual(code_for("NOTA", {}), "NOTA")


class ColourEntry(unittest.TestCase):
    def test_other_parties_votes_are_kept_by_party(self):
        cands = [{"n": "A", "p": "SP", "v": 100}, {"n": "B", "p": "BJP", "v": 80},
                 {"n": "N", "p": "NOTA", "v": 5}, {"n": "C", "p": "IND", "v": 3},
                 {"n": "D", "p": "IND", "v": 2}, {"n": "E", "p": "XYZ", "v": 0}]
        entry = ac.colour_entry(cands, cands[0], lambda abbr: code_for(abbr, {}))
        self.assertEqual(entry, {"p": "SP", "v": 100, "o": {"BJP": 80, "NOTA": 5, "IND": 5}})

    def test_winner_shares_a_code_with_another_candidate(self):
        cands = [{"n": "A", "p": "IND", "v": 50}, {"n": "B", "p": "IND", "v": 50 - 1}]
        entry = ac.colour_entry(cands, cands[0], lambda abbr: code_for(abbr, {}))
        self.assertEqual(entry, {"p": "IND", "v": 50, "o": {"IND": 49}})


# ── a whole report, from stand-in tables ─────────────────────────────────────
def book(sheets_):
    """An .xlsx body with these sheets: {name: rows}."""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets_.items():
        ws = wb.create_sheet(name)
        for row in rows:
            ws.append(row)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


DETAIL_HEAD = ["STATE/UT NAME", "AC NO.", "AC NAME", "CANDIDATE NAME", "PARTY", "GENERAL", "POSTAL", "TOTAL"]


def detail_table(seats, grand_total=None):
    """Table 10: {no: (name, [(candidate, party, votes)])}, with each seat's TURN OUT row
    and the GRAND TOTAL (the true sum unless one is given)."""
    rows, total = [["10 - Detailed Results"], DETAIL_HEAD], 0
    for no, (name, cands) in seats.items():
        for cand, party, votes in cands:
            rows.append(["Goa", no, name, cand, party, votes, 0 if votes is not None else None, votes])
        seat_total = sum(v or 0 for _, _, v in cands)
        total += seat_total
        rows.append(["TURN OUT", None, None, None, None, None, None, seat_total])
    rows.append(["GRAND TOTAL", None, None, None, None, None, None, total if grand_total is None else grand_total])
    return book({"Worksheet": rows})


def summary_table(seats):
    """Table 8: {no: dict(name=, nota=, winner=(party, candidate, votes), runner_up=bool, uncontested=bool)}."""
    out = {}
    for no, s_ in seats.items():
        rows = [["State/UT", "S05-Goa", "Constituency Name", f"{no}-{s_['name']}"],
                ["9. VOTES POLLED FOR 'NOTA' (INCLUDING POSTAL)", s_.get("nota", 0)],
                ["VII. Result"], [None, "Party", "Candidate", "Votes"],
                ["Winner", *s_["winner"]],
                ["Runner-Up", "Some Party", "SOMEBODY", 1] if s_.get("runner_up", True) else ["Runner-Up"]]
        if s_.get("uncontested"):
            rows.append([f"* The Election In This AC-{no}: {s_['name']} Was Uncontested."])
        out[f"S05-{no}-{s_['name']}"] = rows
    return book(out)


PARTIES = book({"Worksheet": [["3 - List"], ["ABBREVIATION", "PARTY"], ["BJP", "Bharatiya Janata Party"],
                              ["INC", "Indian National Congress"], ["NPEP", "National People's Party"]]})


def perf_table(won):
    return book({"Worksheet": [["5 - Performance"], ["Party Type", "ABBREVIATION", "Contested", "WON"]]
                 + [[i + 1, p, 3, w] for i, (p, w) in enumerate(won.items())]})


def cand_table(total):
    return book({"Worksheet": [["9 - Candidate Data Summary"], ["", "GEN", "SC", "ST", "TOTAL"],
                               ["5. CONTESTING CANDIDATES"], ["d. Total", total, 0, 0, total]]})


POLLED = {
    1: ("Mandrem", [("ASHA", "BJP", 500), ("BINA", "INC", 300), ("NOTA", "NOTA", 10)]),
    2: ("Pernem", [("CHAND", "INC", 400), ("DEV", "BJP", 350), ("NOTA", "NOTA", 20)]),
}


class WholeReport(unittest.TestCase):
    """harvest() over one report: three seats on a three-seat map."""

    CYCLE = {"region": "IN-GA", "year": 2022, "direct": {}}

    def run_harvest(self, detail, won, candidates, summary=None, delimitation=2008):
        files = {"u:detail": detail, "u:perf": perf_table(won), "u:cand": cand_table(candidates), "u:parties": PARTIES}
        found = {k: {"xlsx": f"u:{k}"} for k in ("detail", "perf", "cand", "parties")}
        if summary is not None:
            files["u:summary"], found["summary"] = summary, {"xlsx": "u:summary"}

        def fetch(url, cache, **kw):
            return {"url": "https://www.eci.gov.in/" + url, "sha256": "b" * 64, "fetched_at": "2026-12-29T00:00:00Z",
                    "bytes": files[url]}

        geo = {1: "Mandrem", 2: "Pernem", 3: "Bicholim"}
        with mock.patch.object(ac, "locate", return_value=found), mock.patch.object(ac, "fetch", fetch), \
                mock.patch.object(ac, "map_of", return_value=(delimitation, geo)):
            return ac.harvest(self.CYCLE, "unused", code_for)

    def test_a_report_of_polled_seats_is_written_with_the_map_it_was_held_on(self):
        seats = {**POLLED, **{3: ("Bicholim", [("ELA", "BJP", 600), ("FARID", "INC", 100), ("NOTA", "NOTA", 5)])}}
        colour, detail, check = self.run_harvest(detail_table(seats), {"BJP": 2, "INC": 1}, 6, delimitation=1976)
        self.assertEqual((colour["delimitation"], detail["delimitation"]), (1976, 1976))
        self.assertEqual(list(detail["constituencies"]), ["1", "2", "3"])
        self.assertEqual(colour["constituencies"]["1"], {"p": "BJP", "v": 500, "o": {"INC": 300, "NOTA": 10}})
        for doc in (colour, detail):
            self.assertNotIn("uncontested", doc)
            self.assertNotIn("nota_from_table_8", doc)
            self.assertNotIn("no_result", doc)
        self.assertEqual(check["acs"], 3)

    def test_a_seat_table_10_leaves_out_as_unopposed_is_carried_with_its_member_and_no_votes(self):
        summary = summary_table({
            1: dict(name="Mandrem", nota=10, winner=("Bharatiya Janata Party", "ASHA", 500)),
            2: dict(name="Pernem", nota=20, winner=("Indian National Congress", "CHAND", 400)),
            3: dict(name="Bicholim-(ST)", winner=("National People's Party", "GITA", 0), runner_up=False, uncontested=True)})
        # tables 5 and 9 cover the two polled seats only, as the report says of itself
        colour, detail, check = self.run_harvest(detail_table(POLLED), {"BJP": 1, "INC": 1}, 4, summary)
        self.assertEqual(detail["constituencies"]["3"], {"ac": "Bicholim (ST)", "c": [{"n": "GITA", "p": "NPEP", "v": 0}]})
        self.assertEqual(colour["constituencies"]["3"], {"p": "NPEP", "v": 0, "o": {}})
        self.assertEqual(colour["uncontested"], {"3": "Bicholim (ST)"})
        self.assertEqual(detail["uncontested"], {"3": "Bicholim (ST)"})
        self.assertNotIn("no_result", colour)
        self.assertEqual(list(detail["constituencies"]), ["1", "2", "3"])
        self.assertIn("u:summary", detail["source"]["verified_against"])
        self.assertEqual(check["acs"], 3)

    def test_a_seat_table_10_leaves_out_and_table_8_does_not_call_unopposed_has_no_result(self):
        summary = summary_table({3: dict(name="Bicholim", winner=("Bharatiya Janata Party", "GITA", 600))})
        colour, detail, _check = self.run_harvest(detail_table(POLLED), {"BJP": 1, "INC": 1}, 4, summary)
        self.assertEqual(colour["no_result"], {"3": "Bicholim"})
        self.assertNotIn("3", detail["constituencies"])
        self.assertNotIn("uncontested", colour)

    def test_one_candidate_with_no_votes_is_unopposed_only_on_table_8s_word(self):
        seats = {**POLLED, **{3: ("Bicholim", [("GITA", "BJP", 0)])}}
        unopposed = summary_table({3: dict(name="Bicholim", winner=("Bharatiya Janata Party", "Gita", "-"), runner_up=False)})
        colour, detail, _check = self.run_harvest(detail_table(seats), {"BJP": 2, "INC": 1}, 5, unopposed)
        self.assertEqual(colour["uncontested"], {"3": "Bicholim"})
        self.assertEqual(detail["constituencies"]["3"]["c"], [{"n": "GITA", "p": "BJP", "v": 0}])
        contested = summary_table({3: dict(name="Bicholim", winner=("Bharatiya Janata Party", "Gita", 600))})
        with self.assertRaisesRegex(ac.SourceShapeError, "table 8 does not show an unopposed return"):
            self.run_harvest(detail_table(seats), {"BJP": 2, "INC": 1}, 5, contested)
        with self.assertRaisesRegex(ac.SourceShapeError, "no table 8"):
            self.run_harvest(detail_table(seats), {"BJP": 2, "INC": 1}, 5)

    def test_nota_rows_table_10_leaves_out_come_from_table_8_only_when_they_close_its_total(self):
        seats = {1: POLLED[1], 2: ("Pernem", [("CHAND", "INC", 400), ("DEV", "BJP", 350)]),
                 3: ("Bicholim", [("ELA", "BJP", 600), ("FARID", "INC", 100)])}
        rows_sum = 810 + 750 + 700
        summary = summary_table({1: dict(name="Mandrem", nota=10, winner=("Bharatiya Janata Party", "ASHA", 500)),
                                 2: dict(name="Pernem", nota=20, winner=("Indian National Congress", "CHAND", 400)),
                                 3: dict(name="Bicholim", nota=5, winner=("Bharatiya Janata Party", "ELA", 600))})
        colour, detail, check = self.run_harvest(detail_table(seats, rows_sum + 25), {"BJP": 2, "INC": 1}, 6, summary)
        self.assertEqual(detail["nota_from_table_8"], ["2", "3"])
        self.assertEqual(detail["constituencies"]["2"]["c"][-1], {"n": "NOTA", "p": "NOTA", "v": 20})
        self.assertEqual(colour["constituencies"]["3"]["o"], {"INC": 100, "NOTA": 5})
        self.assertEqual(sum(c["v"] for a in detail["constituencies"].values() for c in a["c"]), rows_sum + 25)
        # a gap table 8's figures do not account for is not papered over
        with self.assertRaises(ac.GrandTotalMismatch):
            self.run_harvest(detail_table(seats, rows_sum + 26), {"BJP": 2, "INC": 1}, 6, summary)
        with self.assertRaises(ac.SourceShapeError):
            self.run_harvest(detail_table(seats, rows_sum + 25), {"BJP": 2, "INC": 1}, 6)

    def test_seats_the_map_does_not_have_stop_the_harvest(self):
        seats = {**POLLED, **{4: ("Elsewhere", [("ELA", "BJP", 600), ("FARID", "INC", 100)])}}
        with self.assertRaisesRegex(ac.SourceShapeError, r"do not match the boundary set .*extra \[4\]"):
            self.run_harvest(detail_table(seats), {"BJP": 2, "INC": 1}, 6)


class Tables(unittest.TestCase):
    def test_a_file_name_with_a_copy_mark_is_still_its_table(self):
        self.assertEqual(ac.report_kind("10-Detailed Results (9).xlsx"), "detail")
        self.assertEqual(ac.report_kind("10.Detailed Results.pdf"), "detail")
        self.assertEqual(ac.report_kind("6-Electors Data Summary Annxure (1).xlsx"), None)

    def test_table_8_is_recognised_under_both_of_its_spellings(self):
        for title in ("8-Constituency Data Summery Report.xlsx", "8.Constituency Data Summary.xlsx",
                      "8-Constituency Data Summary Report"):
            self.assertEqual(ac.report_kind(title), "summary", title)
        self.assertEqual(ac.report_kind("9.Candidate Data Summary.xlsx"), "cand")

    def test_table_8_is_read_one_sheet_a_seat(self):
        body = summary_table({
            3: dict(name="Mukto-(ST)", winner=("Bharatiya Janata Party", "PEMA KHANDU", 0), runner_up=False, uncontested=True),
            4: dict(name="Dirang-(ST)", nota=77, winner=("Bharatiya Janata Party", "PHURPA TSERING", 7430))})
        got = ac.parse_summary(body, "test")
        self.assertEqual(got[3], {"ac": "Mukto (ST)", "nota": 0, "winner": ("Bharatiya Janata Party", "PEMA KHANDU", 0),
                                  "runner_up": False, "uncontested": True})
        self.assertEqual((got[4]["nota"], got[4]["runner_up"], got[4]["uncontested"]), (77, True, False))

    def test_a_table_8_sheet_headed_for_another_seat_is_refused(self):
        body = book({"S05-3-Mukto": [["State/UT", "S05-Goa", "Constituency Name", "4-Dirang"]]})
        with self.assertRaisesRegex(ac.SourceShapeError, "is headed '4-Dirang'"):
            ac.parse_summary(body, "test")


class CyclesAndMaps(unittest.TestCase):
    def test_every_one_of_the_23_legislatures_has_its_latest_general_election_listed(self):
        coverage = json.loads((REPO / "data" / "geo" / "ac" / "coverage.json").read_text())["checked"]
        listed = {}
        for c in ac.CYCLES:
            listed.setdefault(c["region"], []).append(c["year"])
        for region, state in coverage.items():
            self.assertIn(region, ac.STATE_NAMES)
            latest = max(int(y) for y in state["cycles"])
            self.assertIn(latest, listed[region], region)

    def test_each_election_is_checked_against_the_map_it_was_held_on(self):
        self.assertEqual(ac.map_of("IN-AS", 2021)[0], 1976)
        self.assertEqual(ac.map_of("IN-AS", 2026)[0], 2023)
        self.assertEqual(ac.map_of("IN-JK", 2024)[0], 2022)
        self.assertEqual(len(ac.map_of("IN-JK", 2014)[1]), 87)
        self.assertEqual(ac.map_of("IN-UP", 2022)[0], 2008)
        self.assertEqual(ac.map_of("IN-SK", 2024)[1][32], "Sangha", "a seat with no territory is still a seat of the map")

    def test_the_committed_results_of_the_23_carry_their_map_and_their_source(self):
        inputs = REPO / "countries" / "IN" / "inputs" / "results" / "ac"
        files = sorted(inputs.glob("*/*.json"))
        self.assertEqual(len(files), 48)
        for path in files:
            doc = json.loads(path.read_text())
            year = int(path.name[:4])
            self.assertEqual(doc["delimitation"], ac.map_of(path.parent.name, year)[0], path)
            self.assertEqual(doc["provenance"], "published")
            self.assertEqual(doc["source"]["publisher"], "eci")
            self.assertRegex(doc["source"]["url"], r"^https://(www|old)\.eci\.gov\.in/")
            self.assertRegex(doc["source"]["sha256"], r"^[0-9a-f]{64}$")

    def test_the_unopposed_seats_and_the_table_8_nota_rows_are_the_ones_the_reports_show(self):
        inputs = REPO / "countries" / "IN" / "inputs" / "results" / "ac"
        ar = json.loads((inputs / "IN-AR" / "2024-detail.json").read_text())
        self.assertEqual(sorted(ar["uncontested"], key=int), ["3", "7", "13", "15", "17", "20", "23", "43", "45", "46"])
        self.assertEqual(len(ar["constituencies"]), 60)
        self.assertEqual(ar["constituencies"]["3"]["c"], [{"n": "PEMA KHANDU", "p": "BJP", "v": 0}])
        nl = json.loads((inputs / "IN-NL" / "2023-detail.json").read_text())
        self.assertEqual(nl["uncontested"], {"31": "Akuluto (ST)"})
        ml = json.loads((inputs / "IN-ML" / "2023-detail.json").read_text())
        self.assertEqual(len(ml["nota_from_table_8"]), 59)
        self.assertNotIn("23", ml["nota_from_table_8"])
        self.assertTrue(all(any(c["p"] == "NOTA" for c in a["c"]) for a in ml["constituencies"].values()))


if __name__ == "__main__":
    unittest.main()
