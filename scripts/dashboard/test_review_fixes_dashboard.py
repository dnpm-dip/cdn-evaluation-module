"""Tests of the fixes after the reviews of 02.12.2026 (dashboard), synthetic data only:
python3 -m unittest discover -s scripts/dashboard"""
import contextlib
import io
import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_dashboard as bd  # noqa: E402
from test_build_dashboard import Base, matrix, onko_matrix, page_values, quality, submissions  # noqa: E402

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "dnpm_evaluation_matrix"))
import make_synthetic  # noqa: E402

# the identifiers make_synthetic.py writes: recommendations, variants, biomarkers, therapies, studies, patients, episodes, TANs
SYNTHETIC_IDS = re.compile(r"\b(?:rec|snv|cnv|bm|own|rdv|rdt|rds|study)-\d+|SYN\d{5}|\bp\d{5}\b|\be\d{5}-1\b"
                           r"|-(?:rd)?\d{5}-(?:initial|followup|correction|addition)")


def database_text(db):
    return " ".join(str(x) for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
                    for row in db.execute(f"SELECT * FROM {t}") for x in row)


class PrivacyTests(Base):

    def test_datenkranz_mode_publishes_no_identifier(self):
        export = self.dir / "synthetic.json"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            make_synthetic.main(["--output", str(export), "--cases", "25", "--rd-cases", "25", "--les", "3", "--months", "6"])
            html, db = self.build("--mode", "datenkranz", export)
        self.assertEqual(SYNTHETIC_IDS.findall(database_text(db)), [])
        self.assertEqual(SYNTHETIC_IDS.findall(html), [])
        kats = {k for (k,) in db.execute("SELECT kategorie FROM kennzahl")}
        self.assertIn("followUp.followUpOds[].therapies[].reference", kats)           # its fill rate only
        self.assertIn("case.diagnosisOd.libraryType: wgs", kats)                       # a value of the schema

    def test_a_key_or_a_display_text_is_no_label(self):
        subs = submissions(n_a=6, n_b=6)
        for s in subs[:-1]:
            s["content"]["extra"] = {"P-0042": "x"}
            s["content"]["case"]["diagnosisRd"]["diagnoses"][0]["display"] = "Marfan"
        html, db = self.build("--mode", "datenkranz", self.write("export.json", subs))
        for secret in ("P-0042", "Marfan"):
            self.assertNotIn(secret, database_text(db))
            self.assertNotIn(secret, html)
        self.assertIn("(Feld nicht im Schema)", {k for (k,) in db.execute("SELECT kategorie FROM kennzahl")})

    def test_the_episode_key_has_the_resolved_le(self):
        subs = [s for s in submissions(n_a=3, n_b=3) if s["content"]["metaData"]["submission"]["type"] == "initial"]
        for s in subs:
            del s["site"]
            s["case"] = s["case"][-1]          # the same local case ids at both submitters
        _, db = self.build("--mode", "datenkranz", self.write("export.json", subs))
        total = db.execute("SELECT wert FROM wert_stand_alle_le w JOIN kennzahl k USING (zeile) WHERE w.zeitraum = 'gesamt' "
                           "AND k.kategorie LIKE 'Fallzahl%'").fetchone()[0]
        self.assertEqual(total, 6)

    def test_refuses_unsuppressed_diagnosis_code_cells_of_an_rd_result(self):
        section = quality(suppressed=True)
        code = next(r for r in section["rows"] if r["by_diagnosis_code"])
        code["values"]["LE-B"] = {"value": 2, "base": 3, "percent": 66.7}       # as data_quality_mvh.py writes it standalone
        with self.assertRaises(SystemExit):
            self.build("--mode", "rd", self.write("rd.json", matrix() | {"data_quality": section}))
        self.build("--mode", "rd", self.write("rd.json", matrix() | {"data_quality": quality(suppressed=True)}))

    def test_no_abbreviated_options(self):
        with self.assertRaises(SystemExit) as caught, contextlib.redirect_stderr(io.StringIO()):
            bd.main(["missing.json", "--output", str(self.dir / "x.html"), "--off"])
        self.assertEqual(caught.exception.code, 2)


class CountingTests(Base):

    def test_a_table_twice_is_refused(self):
        rows = [{"site": s["site"], "useCase": "RD", "patient": s["case"], "episodeOfCare": "e1", "submittedAt": s["submittedAt"],
                 "content": s["content"]} for s in submissions(n_a=3, n_b=3)]
        data = {"tables": [{"name": "datenkranz", "rows": rows[:3]}, {"name": "datenkranz", "rows": rows[3:]}]}
        with self.assertRaises(SystemExit):
            self.build("--mode", "datenkranz", self.write("dup.json", data))

    def test_the_name_of_the_total_is_no_le(self):
        subs = submissions(n_a=3, n_b=3)
        for s in subs:
            s["site"] = "Gesamt" if s["site"] == "LE-B" else s["site"]
        with self.assertRaises(SystemExit):
            self.build("--mode", "datenkranz", self.write("export.json", subs))


class DashboardTests(Base):

    def test_a_matrix_has_numbers_and_declared_columns_only(self):
        for spoil in (lambda d: d["rows"][0]["values"].update({"P-0042": {"value": 1, "base": None, "percent": None}}),
                      lambda d: d["rows"][0]["values"]["LE-A"].update(value="TAN-0042"),
                      lambda d: d["rows"][1]["values"]["LE-A"].update(base="TAN-0042"),
                      lambda d: d["rows"][1]["values"]["LE-A"].update(percent="x"),
                      lambda d: d.update(notes=[{"case": "TAN-0042"}]),
                      lambda d: d.update(entities=["Gesamt", "LE-A", "gesamt"])):
            d = matrix()
            spoil(d)
            with self.assertRaises(SystemExit):
                self.build("--mode", "rd", self.write("rd.json", d))
        series = self.dir / "ts.csv"
        series.write_text("LE;Zeitraum;Block;Kennzahl;Wert\nLE-A;2026-01;Fälle;Fallzahl gesamt;TAN-0042\n", encoding="utf-8")
        with self.assertRaises(SystemExit):
            self.build("--mode", "rd", self.write("rd.json", matrix()), "--time-series", series)

    def test_each_source_is_checked_for_its_own_kind(self):
        onko = onko_matrix() | {"period": "01.01.2026 - 31.01.2026"}
        onko["rows"][1]["values"]["LE-B"] = {"value": "<5", "base": 3, "percent": None}
        with self.assertRaises(SystemExit):        # detected as rd from the first source: the oncology "<5" slipped through
            self.build(self.write("rd.json", matrix()), self.write("onko.json", onko))
        with self.assertRaises(SystemExit):
            self.build("--mode", "rd", self.write("onko.json", onko_matrix()))

    def test_no_extra_masking_without_complementary_suppression(self):
        series = onko_matrix()["time_series"]
        html, _ = self.build("--mode", "rd", self.write("rd.json", matrix(complementary=0) | {"time_series": series}))
        self.assertEqual(page_values(html)["unterdrueckung"]["ergaenzend"], [])
        html, _ = self.build("--mode", "rd", self.write("rd.json", matrix(complementary=3) | {"time_series": series}))
        self.assertEqual(page_values(html)["unterdrueckung"]["ergaenzend"], ["rd"])        # masking by each series' own metadata
        self.assertIn("unt && UNT && (UNT.ergaenzend || []).includes(b.lauf) ? mrMaske(", bd.TEMPLATE.read_text(encoding="utf-8"))

    def test_bounds_of_primary_suppression_and_the_marker_of_a_base(self):
        d = matrix(complementary=0)
        d["rows"][1]["values"]["LE-B"] = {"value": "<5", "base": 2, "percent": None}
        d["rows"][2]["values"]["LE-B"] = {"value": 0, "base": "<5", "percent": None}
        _, db = self.build("--mode", "rd", self.write("rd.json", d))
        cells = db.execute("SELECT k.kategorie, w.wert_min, w.wert_max, w.nenner, w.nenner_text FROM wert_stand w JOIN kennzahl k USING (zeile) "
                           "WHERE w.le = 'LE-B' AND k.abschnitt LIKE 'Diagnosestatus%' ORDER BY k.zeile").fetchall()
        self.assertEqual(cells, [("Diagnose", 1, 2, 2, None), ("Unklar", 0, 0, None, "<5")])

    def test_two_les_never_share_an_address(self):
        # unique, never empty route ids, whatever the names (02.12.2026, round 2: no refusal of "Site A" and "Site-A")
        d = matrix()
        for r in d["rows"]:
            r["values"]["LE A"] = r["values"].pop("LE-B")
            r["values"]["?"] = dict(r["values"]["LE A"])
        d["entities"], d["labels"] = ["Gesamt", "LE-A", "LE A", "?"], {"Gesamt": "Gesamt", "LE-A": "LE-A", "LE A": "LE A", "?": "?"}
        _, db = self.build("--mode", "rd", self.write("rd.json", d))
        routes = dict(db.execute("SELECT kuerzel, route FROM le").fetchall())
        self.assertEqual(len(set(routes.values())), 3)
        self.assertTrue(all(routes.values()))
        self.assertIn("D.leSlug = new Map(D.le.map((l) => [l.route || slug(l.kuerzel), l.kuerzel]));", bd.TEMPLATE.read_text(encoding="utf-8"))

    def test_only_exclusive_categories_are_stacked(self):
        d = matrix()
        v = lambda value, base: {"value": value, "base": base, "percent": round(100 * value / base, 1)}
        for item, a, b in (("Broad Consent gültig zum Datum der letzten Einreichung", 1, 0), ("Broad Consent gültig zum Stichtag", 0, 1)):
            d["rows"].append({"key": f"Einwilligung | {item}", "section": "Einwilligung", "item": item, "unit": "Anzahl", "base_label": "Fälle",
                              "values": {"Gesamt": v(a + b, 2), "LE-A": v(a, 1), "LE-B": v(b, 1)}})
        _, db = self.build("--mode", "rd", self.write("rd.json", d))
        self.assertEqual({a for (a,) in db.execute("SELECT art FROM facette WHERE abschnitt = 'Einwilligung'")}, {"binaer"})
        self.assertEqual({a for (a,) in db.execute("SELECT art FROM facette WHERE abschnitt LIKE 'Diagnosestatus%'")}, {"teilung"})

    def test_the_n_of_a_duration_is_its_support(self):
        template = bd.TEMPLATE.read_text(encoding="utf-8")
        self.assertIn("zS = zeile(/^davon GFK2 am Tag der GFK1/)", template)
        self.assertIn('h("small", null, " · n = " + zahlText(nVon(e)))', template)

    def test_datenkranz_mode_dates_and_orders_as_the_matrices(self):
        subs = submissions(n_a=1, n_b=0)[:1]
        first = subs[0]
        first["content"]["metaData"]["submission"]["date"] = "2026-03-31"
        first["submittedAt"] = "2026-04-01T00:30:00+02:00"      # received in April (local time), dated March
        first["content"]["case"]["diagnosisRd"]["libraryType"] = "wgs"
        correction = json.loads(json.dumps(first))
        correction["content"]["metaData"]["submission"].update(type="correction", date="2026-04-01")
        correction["content"]["case"]["diagnosisRd"]["libraryType"] = "panel"
        correction["submittedAt"] = "2026-03-31T23:00:00Z"      # one hour after the initial (22:30Z): the later state
        _, db = self.build("--mode", "datenkranz", self.write("export.json", subs + [correction]))
        months = db.execute("SELECT z.periode FROM zeitreihe_alle_le z WHERE z.kennzahl LIKE 'Fallzahl%' AND z.wert > 0 AND z.periode <> 'gesamt'").fetchall()
        self.assertEqual(months, [("2026-03",)])
        kats = {k for (k,) in db.execute("SELECT k.kategorie FROM wert_stand_alle_le w JOIN kennzahl k USING (zeile) WHERE w.wert > 0")}
        self.assertIn("case.diagnosisRd.libraryType: panel", kats)
        self.assertNotIn("case.diagnosisRd.libraryType: wgs", kats)


class Round2PrivacyTests(Base):
    """The second review of 02.12.2026"""

    def test_submission_types_and_codes_are_checked(self):
        subs = submissions(n_a=4, n_b=4)
        subs[0]["content"]["metaData"]["submission"]["type"] = "P-0042"
        subs[1]["content"]["case"]["diagnosisRd"]["diagnoses"].append({"code": "P-0042", "system": "https://www.orpha.net"})
        subs[2]["content"]["case"]["diagnosisRd"]["diagnoses"].append({"code": "P-0043"})            # no system
        html, db = self.build("--mode", "datenkranz", self.write("export.json", subs))
        self.assertNotIn("P-004", database_text(db))
        self.assertNotIn("P-004", html)
        kats = {k for (k,) in db.execute("SELECT kategorie FROM kennzahl")}
        self.assertIn("Typ: " + bd.OTHER_TYPE, kats)
        self.assertIn("case.diagnosisRd.diagnoses[].code: " + bd.OTHER_CODE, kats)

    def test_an_older_section_is_pooled_on_insert(self):
        section = quality()
        extent = next(r for r in section["rows"] if r["item"] == "trioGenome")
        leak = dict(extent, item="P-0042", key=extent["key"].replace("trioGenome", "P-0042"), in_schema=False,
                    values={e: {"value": 3, "base": v["base"], "percent": None} for e, v in extent["values"].items()})
        section["rows"].insert(section["rows"].index(extent) + 1, leak)
        changed = next(r for r in section["rows"] if r["kind"] == "changes" and r["special"] is None)
        changed["item"] = "case.extra.patientAlpha"
        _, db = self.build("--mode", "rd", self.write("rd.json", matrix() | {"data_quality": section}))
        text = database_text(db)
        self.assertNotIn("P-0042", text)
        self.assertNotIn("patientAlpha", text)
        pooled = db.execute("SELECT w.wert FROM dq_wert w JOIN dq_zeile z USING (datenstand, zeitraum, nr) JOIN dq_le l USING "
                            "(datenstand, zeitraum, spalte) WHERE z.auspraegung = '(Wert nicht im Schema)' AND l.le = 'LE-A' "
                            "AND z.schluessel LIKE '19.%'").fetchone()[0]
        self.assertEqual(pooled, 2 + 3)          # the pooled line of the section plus the value it named
        self.assertIn("(Feld nicht im Schema)", {k for (k,) in db.execute("SELECT auspraegung FROM dq_zeile")})

    def test_an_episode_is_one_of_its_use_case(self):
        rare, onco = submissions(n_a=1, n_b=0)[:1], submissions(n_a=1, n_b=0, disease="oncological")[:1]
        onco[0]["case"] = rare[0]["case"]          # the same LE and local case id in both use cases
        _, db = self.build("--mode", "datenkranz", self.write("export.json", rare + onco))
        cases = dict(db.execute("SELECT z.kurz, w.wert FROM wert_stand_alle_le w JOIN kennzahl k USING (zeile) JOIN zeitraum z "
                                "USING (zeitraum) WHERE k.kategorie LIKE 'Fallzahl%'").fetchall())
        self.assertEqual(cases, {"Alle": 2, "RD": 1, "MTB": 1})
        # an object as case key: the order of its fields doesn't make two episodes
        first, again = submissions(n_a=1, n_b=0)[:1], submissions(n_a=1, n_b=0)[:1]
        first[0]["case"], again[0]["case"] = {"p": 1, "e": 2}, {"e": 2, "p": 1}
        again[0]["content"]["metaData"]["submission"]["type"] = "correction"
        again[0]["submittedAt"] = "2026-03-01T10:00:00"
        _, db = self.build("--mode", "datenkranz", self.write("export.json", first + again))
        self.assertEqual(db.execute("SELECT w.wert FROM wert_stand_alle_le w JOIN kennzahl k USING (zeile) WHERE w.zeitraum = 'gesamt' "
                                    "AND k.kategorie LIKE 'Fallzahl%'").fetchone()[0], 1)

    def test_case_rows_have_the_composed_state(self):
        first = submissions(n_a=1, n_b=0)[0]
        first["content"]["molecular"] = {"smallVariants": [{"zygosity": "heterozygous"}]}
        first["content"]["followUp"] = {"followUpRds": [{"followUpDate": "2026-02-01", "vitalStatus": "living"}]}
        later = json.loads(json.dumps(first))
        later["content"]["metaData"]["submission"].update(type="followup", date="2026-03-01")
        later["submittedAt"] = "2026-03-01T10:00:00"
        del later["content"]["molecular"]
        later["content"]["followUp"] = {"followUpRds": [{"followUpDate": "2026-03-01", "vitalStatus": "deceased"}]}
        _, db = self.build("--mode", "datenkranz", self.write("export.json", [first, later]))
        kats = {k for (k,) in db.execute("SELECT k.kategorie FROM wert_stand_alle_le w JOIN kennzahl k USING (zeile) WHERE w.wert > 0")}
        self.assertIn("molecular.smallVariants[].zygosity: heterozygous", kats)
        self.assertIn("followUp.followUpRds[].vitalStatus: living", kats)
        self.assertIn("followUp.followUpRds[].vitalStatus: deceased", kats)


def series_rows(entity, cells):
    """Lines as rd_time_series.py writes them (JSON rows): {(block, item, base label): {period: (value, base)}}"""
    return [{"le": entity, "period": period, "block": block, "item": item, "base_label": base_label, "value": value, "base": base,
             "percent": None, "median": None, "q1": None, "q3": None, "n": None}
            for (block, item, base_label), per in cells.items() for period, (value, base) in per.items()]


class Round2DatingTests(Base):
    """The second review of 02.12.2026: the raw dashboard dates as the matrices"""

    def test_submissions_without_date_and_failures_are_dated_as_the_matrices(self):
        onco = submissions(n_a=1, n_b=0, disease="oncological")[:1]
        del onco[0]["content"]["metaData"]["submission"]["date"]
        onco[0]["submittedAt"] = "2026-04-01T00:30:00+02:00"       # 31 March in UTC, as the oncology matrix dates it
        failure = {"site": "LE-A", "useCase": "MTB", "patient": "x", "episodeOfCare": "e", "submittedAt": "2026-02-10T10:00:00Z"}
        rows = [{"site": s["site"], "useCase": "MTB", "patient": s["case"], "episodeOfCare": "e1", "submittedAt": s["submittedAt"],
                 "content": s["content"]} for s in onco]
        data = {"tables": [{"name": "datenkranz", "rows": rows}, {"name": "failures", "rows": [failure]}]}
        subs, failed = bd.load_submissions(self.write("export.json", data))
        (_, result), = bd.datenkranz_results(subs, failed, 0, [("MTB", {"MTB"}, False)])[0]
        months = lambda item: [p for r in result["time_series"]["rows"] if r["item"] == item
                               for p, v in r["values"]["Gesamt"].items() if v["value"]]
        self.assertEqual(months("Fallzahl (Episoden mit Erstmeldung)"), ["2026-03"])
        self.assertEqual(months("Einreichungen nicht konvertierbar"), ["2026-02"])


class Round2DashboardTests(Base):
    """The second review of 02.12.2026"""

    def test_a_supplementary_series_is_checked_for_its_own_domain(self):
        onko = onko_matrix()
        onko["time_series"]["rows"][0]["values"]["LE-B"]["2026-01"] = {"value": "<5", "base": None, "percent": None}
        with self.assertRaises(SystemExit):
            self.build("--mode", "rd", self.write("rd.json", matrix()), "--time-series", self.write("onko.json", onko))

    def test_several_use_cases_never_share_one_monthly_series(self):
        _, db = self.build("--mode", "datenkranz", self.write("export.json", submissions() + submissions(disease="oncological")))
        self.assertIn("Alle", [k for (k,) in db.execute("SELECT kurz FROM zeitraum")])
        self.assertEqual(db.execute("SELECT COUNT(*) FROM zeitreihe_alle_le").fetchone()[0], 0)

    def test_the_dip_reasons_of_an_older_series_are_a_partition(self):
        reason = "nicht übermittelt, Grund laut DIP: "
        cells = {("Forschungseinwilligung", reason + "Patient lehnt ab", "Fälle ohne übermittelten Broad Consent"): {"gesamt": (3, 5), "2026-01": (3, 5)},
                 ("Forschungseinwilligung", reason + "technische Gründe", "Fälle ohne übermittelten Broad Consent"): {"gesamt": (2, 5), "2026-01": (2, 5)}}
        series = {"resolution": "month", "periods": ["2026-01", "gesamt"], "rows": series_rows("Gesamt", cells) + series_rows("LE-A", cells)}
        _, db = self.build("--mode", "rd", self.write("rd.json", matrix()), "--time-series", self.write("ts.json", series))
        blocks = {b for (b,) in db.execute("SELECT DISTINCT block FROM zeitreihe_alle_le")}
        self.assertTrue(any(b.startswith("Forschungseinwilligung") for b in blocks), blocks)

    def test_an_escaped_label_of_a_csv_is_its_entity(self):
        d = matrix()
        for r in d["rows"]:
            r["values"]["=LE"] = r["values"].pop("LE-B")
        d["entities"], d["labels"] = ["Gesamt", "LE-A", "=LE"], {"Gesamt": "Gesamt", "LE-A": "LE-A", "=LE": "=LE"}
        csv_path = self.dir / "ts.csv"
        csv_path.write_text("LE;Zeitraum;Block;Kennzahl;Wert\n'=LE;2026-01;Fälle;Fallzahl gesamt;3\nGesamt;2026-01;Fälle;Fallzahl gesamt;9\n",
                            encoding="utf-8")
        _, db = self.build("--mode", "rd", self.write("rd.json", d), "--time-series", csv_path)
        self.assertEqual(db.execute("SELECT wert FROM zeitreihe WHERE le = '=LE' AND periode = '2026-01'").fetchone()[0], 3)

    def test_the_marker_of_a_base_reaches_the_views_and_the_page(self):
        d = matrix(complementary=0)
        d["rows"][2]["values"]["LE-B"] = {"value": 0, "base": "<5", "percent": None}
        _, db = self.build("--mode", "rd", self.write("rd.json", d))
        self.assertEqual(db.execute("SELECT v.nenner_text FROM v_wert v WHERE v.le = 'LE-B' AND v.zeile = 3").fetchone()[0], "<5")
        self.assertIn('" · Basis " + w.nenner_text', bd.TEMPLATE.read_text(encoding="utf-8"))

    def test_raw_rd_with_min_cell_has_bounds(self):
        _, db = self.build("--mode", "datenkranz", "--min-cell", "5", self.write("export.json", submissions(n_a=23, n_b=9)))
        self.assertEqual(db.execute("SELECT MIN(wert_min) FROM wert_stand WHERE unterdrueckt = 1").fetchone()[0], 1)
        self.assertEqual(db.execute("SELECT MAX(ergaenzende_unterdrueckung) FROM datenstand").fetchone()[0], 0)


class DecisionTests(Base):
    """--min-cell 0 by default (decision of the data holders, 02.12.2026)"""

    def test_by_default_nothing_is_suppressed(self):
        html, db = self.build("--mode", "datenkranz", self.write("export.json", submissions(n_a=40, n_b=3)))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM wert_stand WHERE unterdrueckt = 1 OR wert_text LIKE '<%'").fetchone()[0], 0)
        self.assertFalse(bd_page(html)["aktiv"])
        exact = matrix(complementary=0)
        for r in exact["rows"]:
            for v in r["values"].values():
                if isinstance(v["value"], str):
                    v["value"] = 2
        exact.update(min_cell=0, suppressed={"cells": 0, "complementary": 0})
        html, db = self.build("--mode", "rd", self.write("rd.json", exact))
        self.assertFalse(bd_page(html)["aktiv"])
        self.assertEqual(db.execute("SELECT COUNT(*) FROM wert_stand WHERE unterdrueckt = 1").fetchone()[0], 0)
        # a file that says it is not suppressed but has "<5" is refused; an older one with "<5" is read as before
        broken = dict(exact, rows=matrix()["rows"])
        with self.assertRaises(SystemExit):
            self.build("--mode", "rd", self.write("broken.json", broken))
        html, _ = self.build("--mode", "rd", self.write("old.json", matrix()))
        self.assertTrue(bd_page(html)["aktiv"])


def bd_page(html):
    from test_build_dashboard import page_values
    return page_values(html)["unterdrueckung"]


if __name__ == "__main__":
    unittest.main()
