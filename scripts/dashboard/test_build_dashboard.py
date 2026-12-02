"""Tests of build_dashboard.py on synthetic data only (LE-A, LE-B, ...): python3 -m unittest discover -s scripts/dashboard"""
import base64
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_dashboard as bd  # noqa: E402


def matrix(complementary=3, period="gesamter Export (Erstmeldungen 01.01.2026 - 31.03.2026)", reference="2026-04-01", extra_case=0):
    """A small RD-like matrix in the JSON structure of the evaluation scripts"""
    v = lambda value, base=None: {"value": value, "base": base, "percent": round(100 * value / base, 1) if isinstance(value, int) and base else None}
    a, b = 40 + extra_case, 7
    rows = [
        {"key": "Fälle | Fallzahl gesamt", "section": "Fälle", "item": "Fallzahl gesamt", "unit": "Anzahl", "base_label": None,
         "values": {"Gesamt": v(a + b), "LE-A": v(a), "LE-B": v(b)}},
        {"key": "Diagnosestatus (alle Fälle) | Diagnose", "section": "Diagnosestatus (alle Fälle)", "item": "Diagnose", "unit": "Anzahl",
         "base_label": "sequenzierte Fälle", "values": {"Gesamt": v(12, a + b), "LE-A": v(10, a), "LE-B": {"value": "<5", "base": b, "percent": None}}},
        {"key": "Diagnosestatus (alle Fälle) | Unklar", "section": "Diagnosestatus (alle Fälle)", "item": "Unklar", "unit": "Anzahl",
         "base_label": "sequenzierte Fälle", "values": {"Gesamt": v(a + b - 12), "LE-A": v(a - 10, a), "LE-B": {"value": "<5", "base": b, "percent": None}}},
        {"key": "Bearbeitungsdauer medizinisch (GFK1 bis GFK2) | Median (Tage)", "section": "Bearbeitungsdauer medizinisch (GFK1 bis GFK2)",
         "item": "Median (Tage)", "unit": "Tage", "base_label": None, "values": {"Gesamt": v(70.0), "LE-A": v(68.5), "LE-B": {"value": "<5", "base": None, "percent": None}}},
    ]
    rows[2]["values"]["Gesamt"] = v(a + b - 12, a + b)
    return {"title": f"AUSWERTUNG {period}", "period": period, "min_cell": 5, "suppressed": {"primary": 2, "complementary": complementary},
            "reference_date": reference, "entities": ["Gesamt", "LE-A", "LE-B"], "labels": {"Gesamt": "Gesamt", "LE-A": "LE-A (260000001)", "LE-B": "LE-B (260000002)"},
            "rows": rows, "problems": [{"le": "LE-A", "case": "SECRET-CASE-1", "tan": "SECRET-TAN-1", "problem": "x", "detail": ""}], "notes": ["synthetisch"]}


def onko_matrix():
    """A small oncology matrix (dnpm_evaluation_matrix.py: no suppression, every value exact) with a time series"""
    v = lambda value, base=None: {"value": value, "base": base, "percent": round(100 * value / base, 1) if base else None}
    rows = [
        {"key": "Fälle | Fallzahl gesamt", "section": "Fälle", "item": "Fallzahl gesamt", "unit": "Anzahl", "base_label": None,
         "values": {"Gesamt": v(33), "LE-A": v(30), "LE-B": v(3)}},
        {"key": "MTB-Ergebnis (sequenzierte Fälle) | GFK2 dokumentiert", "section": "MTB-Ergebnis (sequenzierte Fälle)", "item": "GFK2 dokumentiert",
         "unit": "Anzahl", "base_label": "sequenzierte Fälle", "values": {"Gesamt": v(21, 33), "LE-A": v(19, 30), "LE-B": v(2, 3)}},
    ]
    ts = {"resolution": "month", "periods": ["2026-01", "2026-02"], "rows": [
        {"key": "Fälle | Fallzahl gesamt", "section": "Fälle", "item": "Fallzahl gesamt", "unit": "Anzahl", "base_label": None,
         "values": {"Gesamt": {"2026-01": v(20), "2026-02": v(13)}, "LE-A": {"2026-01": v(19), "2026-02": v(11)}, "LE-B": {"2026-01": v(1), "2026-02": v(2)}}}]}
    return {"title": "AUSWERTUNG gesamter Export", "period": "gesamter Export (Erstmeldungen 01.01.2026 - 28.02.2026)", "reference_date": "2026-03-01",
            "entities": ["Gesamt", "LE-A", "LE-B"], "labels": {"Gesamt": "Gesamt", "LE-A": "LE-A", "LE-B": "LE-B"}, "rows": rows, "time_series": ts,
            "notes": ["synthetisch"]}


def quality(entities=("Gesamt", "LE-A", "LE-B"), more=0, labels=None):
    """A small section data_quality in the structure of data_quality_mvh.py (Evaluation.section), every kind of line once;
    LE-B has no variants (base 0) and no case with both board dates (n = 0)"""
    c = lambda value, base: {"value": value, "base": base, "percent": round(100 * value / base, 1) if base else None}
    s = lambda value, n: {"value": value, "base": n, "percent": None}
    rows = []

    def add(i, sheet_row, section, content, name, kind, item, cells, level="Fall", base="RD-Fälle mit Erstmeldung im Zeitraum", unit="Anzahl",
            schema=None, fields="", query="Auswertung (Enum)", note=""):
        rows.append({"key": f"{i}|{level}|{item}", "sheet_row": sheet_row, "section": section, "content": content, "name": name, "query": query,
                     "fields": fields, "kind": kind, "level": level, "base_label": base, "item": item, "unit": unit, "in_schema": schema,
                     "by_diagnosis_code": False, "values": dict(zip(entities, cells)) if cells else None, "note": note})

    add(0, 5, "Metadaten", "Datum", "submission:date", "period", "gesamt", None, level="", base="", unit="", fields="metaData.submission.date",
        query="nein (legt den Zeitraum fest)", note="Anfang bis Ende (exklusiv)")
    a, b = 40 + more, 7
    extent = ("RD Case", "diagnosisRd", "Diagnostic Extent", "enum")
    add(1, 19, *extent, "trioGenome", (c(20 + more, a + b), c(18 + more, a), c(2, b)), schema=True, fields="case.diagnosisRd.diagnosticExtent")
    add(1, 19, *extent, "singleGenome", (c(0, a + b), c(0, a), c(0, b)), schema=True, fields="case.diagnosisRd.diagnosticExtent")
    add(1, 19, *extent, "Trio (alt)", (c(22, a + b), c(21, a), c(1, b)), schema=False, fields="case.diagnosisRd.diagnosticExtent")
    add(1, 19, *extent, "(fehlt)", (c(5, a + b), c(1, a), c(4, b)), fields="case.diagnosisRd.diagnosticExtent")
    genes = ("RD Case", "Molecular Report", "Genes Code", "fill")
    add(2, 29, *genes, "Eingabe", (c(9 + more, 12 + more), c(9 + more, 12 + more), c(0, 0)), level="Variante", base="Varianten",
        fields="molecular.smallVariants[].genes, molecular.copyNumberVariants[].genes", query="wie häufig werden Angaben gemacht?")
    add(2, 29, *genes, "Eingabe in mindestens einem Eintrag", (c(6, 8), c(6, 8), c(0, 0)), base="Fälle, die Varianten haben",
        fields="molecular.smallVariants[].genes, molecular.copyNumberVariants[].genes", query="wie häufig werden Angaben gemacht?")
    board = ("Metadaten", "Board Decision", "Zeitspanne Board 1 bis Board 2 (Tage)", "distribution")
    for item, total, le_a in (("Mittelwert", 116.47, 116.47), ("Median", 117, 117), ("1. Quartil", 87.5, 87.5), ("3. Quartil", 145.5, 145.5),
                              ("Minimum", 15, 15), ("Maximum", 236 + more, 236 + more)):
        add(3, 15, *board, item, (s(total, 30), s(le_a, 30), s(None, 0)), base="Fälle mit beiden Daten", unit="Statistik", query="Histogramm")
    variants = ("RD Case", "Molecular Report", "Varianten je Fall", "distribution")
    add(4, 28, *variants, "mindestens 1", (c(8, a + b), c(8, a), c(0, b)), query="Anzahl")
    add(4, 28, *variants, "Summe", (s(12 + more, a + b), s(12 + more, a), s(0, b)), unit="Summe", query="Anzahl")
    add(4, 28, *variants, "Median", (s(0, a + b), s(0, a), s(0, b)), unit="Statistik", query="Anzahl")
    add(5, 52, "RD Case", "diagnosisRd", "konsistent mit Follow-up?", "not-available", "nicht verfügbar", None, level="", base="", unit="",
        query="(Konsistent mit Follow up?)", note="nicht berechenbar")
    return {"sheet": "Abfragen.xlsx, Blatt Datenqualität_KDK", "entities": list(entities), "labels": labels or {e: e for e in entities}, "rows": rows,
            "notes": ["Gezählt werden Fälle, nicht Einreichungen.", "Jede Zahl mit Bezug."]}


def page_values(html):
    """The values the builder hands the page (window.__jsonDash)"""
    return json.loads(re.search(r"const W = (\{.*?\});\n", html).group(1))


def submissions(n_a=40, n_b=3, disease="rare"):
    """Datenkranz submissions as a JSON list {case, submittedAt, content, site}"""
    out = []
    for le, n in (("LE-A", n_a), ("LE-B", n_b)):
        for i in range(n):
            month = 1 + i % 3
            content = {"metaData": {"submission": {"date": f"2026-0{month}-10", "type": "initial", "submitterId": f"SUBMITTER-{le}", "diseaseType": disease},
                                    "tanC": f"TAN-{le}-{i:04d}", "localCaseId": f"LOCAL-{le}-{i}", "gender": "female" if i % 2 else "male",
                                    "birthDate": f"20{10 + i % 5}-0{1 + i % 9}"},
                       "case": {"diagnosisRd": {"libraryType": "wgs" if i % 4 else "panel", "freeTextRemark": f"Bemerkung {le} {i}",
                                                "diagnoses": [{"code": "ORPHA:558"}, {"code": f"ORPHA:{900 + i % 3}"}]}}}
            out.append({"case": f"CASE-{disease}-{le}-{i}", "site": le, "submittedAt": f"2026-0{month}-10T10:00:00", "content": content})
    out.append({"case": f"CASE-{disease}-LE-A-0", "site": "LE-A", "submittedAt": "2026-03-20T10:00:00",
                "content": {"metaData": {"submission": {"date": "2026-03-20", "type": "test", "diseaseType": disease}, "tanC": "TAN-TEST"}}})
    return out


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.vendor = self.dir / "vendor"
        self.vendor.mkdir()
        self.pins = dict(bd.VENDOR_PINS)
        for name in bd.VENDOR_PINS:      # fake third-party files with matching pins, no network
            data = b"/* fake sql.js */ var initSqlJs;" if name.endswith(".js") else os.urandom(64)
            (self.vendor / name).write_bytes(data)
            bd.VENDOR_PINS[name] = ("https://invalid.example/" + name, hashlib.sha256(data).hexdigest())

    def tearDown(self):
        bd.VENDOR_PINS.update(self.pins)
        self.tmp.cleanup()

    def write(self, name, obj):
        p = self.dir / name
        p.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
        return p

    def build(self, *args):
        out = self.dir / "dashboard.html"
        bd.main([*map(str, args), "--vendor", str(self.vendor), "--offline", "--output", str(out)])
        html = out.read_text(encoding="utf-8")
        db_path = self.dir / "db.sqlite"
        db_path.write_bytes(base64.b64decode(re.search(r'id="json-db">([^<]+)<', html).group(1)))
        db = sqlite3.connect(db_path)
        self.addCleanup(db.close)
        return html, db


class MatrixModeTests(Base):
    def test_offline_page_and_suppression(self):
        p = self.write("rd.json", matrix())
        html, db = self.build("--mode", "rd", p)
        self.assertEqual(re.findall(r'(?:src|href)="(https?://[^"]+)"', html), [])
        self.assertNotIn("SECRET", html)                                          # problems[] is never read
        self.assertIn("Aggregate je LE, nur intern", html)
        self.assertIn('"synthetic": true', html)
        r = db.execute("SELECT wert, wert_anzeige, wert_min, wert_max, unterdrueckt FROM v_wert WHERE le = 'LE-B' AND kategorie = 'Diagnose'").fetchone()
        self.assertEqual(r, (None, "unterdrückt", None, None, 1))                 # complementary suppression: no bounds
        self.assertEqual(db.execute("SELECT faelle FROM v_le_profil WHERE le = 'LE-A'").fetchone()[0], 40)
        self.assertEqual(db.execute("SELECT art FROM facette WHERE abschnitt = 'Diagnosestatus (alle Fälle)'").fetchone()[0], "teilung")

    def test_bounds_only_without_complementary_suppression(self):
        p = self.write("rd.json", matrix(complementary=0))
        _, db = self.build(p)
        r = db.execute("SELECT wert_anzeige, wert_min, wert_max FROM v_wert WHERE le = 'LE-B' AND kategorie = 'Diagnose'").fetchone()
        self.assertEqual(r, ("1–4", 1, 4))

    def test_periods_and_data_states(self):
        old = self.write("old.json", matrix(reference="2026-03-01"))
        new = self.write("new.json", matrix(reference="2026-04-01", extra_case=5))
        part = self.write("part.json", matrix(period="… - 31.01.2026"))
        _, db = self.build(old, new, part)
        self.assertEqual(db.execute("SELECT zeitraum, kurz FROM zeitraum ORDER BY reihenfolge").fetchall(), [("gesamt", "Gesamt"), ("bis-31-01-2026", "bis 31.01.2026")])
        self.assertEqual([r[0] for r in db.execute("SELECT datenstand FROM datenstand ORDER BY reihenfolge")], ["2026-03-01", "2026-04-01"])
        self.assertEqual(db.execute("SELECT differenz FROM v_datenstandvergleich WHERE le = 'LE-A' AND zeile = 1").fetchone()[0], 5)

    def test_same_period_and_state_twice_is_an_error(self):
        p = self.write("rd.json", matrix())
        with self.assertRaises(SystemExit):
            self.build(p, p)

    def test_vendor_pin_mismatch(self):
        (self.vendor / "sql-asm.js").write_bytes(b"tampered")
        with self.assertRaises(SystemExit):
            self.build(self.write("rd.json", matrix()))


class OncologyNotSuppressedTests(Base):
    """Oncology is not suppressed (decision of the data holders, 26.11.2026): every value exact, also below 5"""

    def test_onko_matrix_exact(self):
        html, db = self.build("--mode", "onko", self.write("onko.json", onko_matrix()))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM wert_stand WHERE unterdrueckt = 1").fetchone()[0], 0)
        r = db.execute("SELECT wert, wert_anzeige, anteil_prozent FROM v_wert WHERE le = 'LE-B' AND kategorie = 'GFK2 dokumentiert'").fetchone()
        self.assertEqual(r, (2, "2", 66.7))
        self.assertEqual(db.execute("SELECT wert, unterdrueckt FROM zeitreihe WHERE le = 'LE-B' AND periode = '2026-01'").fetchone(), (1, 0))
        self.assertEqual(db.execute("SELECT ergaenzende_unterdrueckung FROM datenstand").fetchone()[0], 0)
        u = page_values(html)["unterdrueckung"]
        self.assertEqual((u["aktiv"], u["laeufe"]), (False, []))
        self.assertIn("Keine Unterdrückung", u["fuss"])

    def test_onko_matrix_with_suppressed_cells_refused(self):
        d = onko_matrix()
        d["rows"][1]["values"]["LE-B"] = {"value": "<5", "base": 3, "percent": None}
        with self.assertRaises(SystemExit):
            self.build("--mode", "onko", self.write("onko.json", d))

    def test_rd_page_unchanged(self):
        html, _ = self.build("--mode", "rd", self.write("rd.json", matrix(complementary=0) | {"time_series": onko_matrix()["time_series"]}))
        u = page_values(html)["unterdrueckung"]
        self.assertEqual((u["aktiv"], u["laeufe"], u["fuss"]), (True, ["rd"], None))

    def test_datenkranz_mtb_exact_rd_suppressed(self):
        p = self.write("export.json", submissions() + submissions(disease="oncological"))
        html, db = self.build("--mode", "datenkranz", p)
        self.assertEqual([r[0] for r in db.execute("SELECT kurz FROM zeitraum ORDER BY reihenfolge")], ["MTB", "RD"])     # no "Alle"
        cases = lambda zr: db.execute("SELECT le, wert_text FROM wert_stand w JOIN kennzahl k USING (zeile) JOIN zeitraum z USING (zeitraum) "
                                      "WHERE z.kurz = ? AND k.kategorie LIKE 'Fallzahl%' ORDER BY le", [zr]).fetchall()
        self.assertEqual(cases("MTB"), [("LE-A", "40"), ("LE-B", "3")])
        self.assertEqual(cases("RD"), [("LE-A", "40"), ("LE-B", "3")])        # RD: only the diagnosis codes are suppressed
        self.assertGreater(db.execute("SELECT COUNT(*) FROM wert_stand w JOIN zeitraum z USING (zeitraum) WHERE z.kurz = 'RD' AND w.unterdrueckt = 1").fetchone()[0], 0)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM wert_stand w JOIN zeitraum z USING (zeitraum) WHERE z.kurz = 'MTB' AND w.unterdrueckt = 1").fetchone()[0], 0)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM zeitreihe WHERE unterdrueckt = 1").fetchone()[0], 0)        # time series of the main run: MTB
        u = page_values(html)["unterdrueckung"]
        self.assertEqual((u["aktiv"], u["laeufe"]), (True, []))
        self.assertIn("nur bei Seltenen Erkrankungen", u["fuss"])

    def test_datenkranz_mtb_only(self):
        html, db = self.build("--mode", "datenkranz", self.write("export.json", submissions(disease="oncological")))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM wert_stand WHERE unterdrueckt = 1").fetchone()[0], 0)
        self.assertIn("Keine Unterdrückung", db.execute("SELECT hinweis FROM zeitraum").fetchone()[0])
        self.assertFalse(page_values(html)["unterdrueckung"]["aktiv"])


class DatenkranzModeTests(Base):
    def test_no_identifiers_and_suppression(self):
        p = self.write("export.json", submissions())
        html, db = self.build("--mode", "datenkranz", p)
        text = " ".join(str(x) for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'") for row in db.execute(f"SELECT * FROM {t}") for x in row)
        for secret in ("TAN-LE", "LOCAL-LE", "CASE-LE", "Bemerkung", "SUBMITTER-"):
            self.assertNotIn(secret, text)
            self.assertNotIn(secret, html)
        notes = db.execute("SELECT hinweis FROM zeitraum").fetchone()[0]
        for path in ("metaData.tanC", "metaData.localCaseId", "metaData.submission.submitterId", "case.diagnosisRd.freeTextRemark"):
            self.assertIn(path, notes)
        kats = {r[0] for r in db.execute("SELECT kategorie FROM kennzahl")}
        self.assertIn("metaData.gender: female", kats)
        self.assertIn("case.diagnosisRd.diagnoses[].code: ORPHA:558", kats)
        self.assertIn("metaData.birthDate: 2010-01", kats)                       # dates as months
        cases = db.execute("SELECT le, wert_text FROM wert_stand w JOIN kennzahl k USING (zeile) WHERE k.kategorie LIKE 'Fallzahl%' ORDER BY le").fetchall()
        # RD: only the values of the diagnosis codes are suppressed (decision of 26.11.2026), the case count is exact
        self.assertEqual(cases, [("LE-A", "40"), ("LE-B", "3")])
        self.assertEqual(db.execute("SELECT wert_text FROM wert_stand_alle_le w JOIN kennzahl k USING (zeile) WHERE k.kategorie LIKE 'Fallzahl%'").fetchone()[0], "43")
        # LE-B has 3 cases with ORPHA:558: suppressed; LE-A (40) and Gesamt exact (no complementary suppression,
        # 27.11.2026: Gesamt minus LE-A gives LE-B's count, accepted)
        code = lambda kat: db.execute("SELECT le, wert_text FROM wert_stand w JOIN kennzahl k USING (zeile) WHERE w.zeitraum = 'gesamt' "
                                      "AND k.kategorie = ? ORDER BY le", [kat]).fetchall()
        self.assertEqual(code("case.diagnosisRd.diagnoses[].code: ORPHA:558"), [("LE-A", "40"), ("LE-B", "<5")])
        # every suppressed cell is a value of a diagnosis code; the fill rate of the codes and every other row are exact
        rows = db.execute("SELECT DISTINCT k.kategorie FROM wert_stand w JOIN kennzahl k USING (zeile) WHERE w.unterdrueckt = 1").fetchall()
        self.assertTrue(rows)
        self.assertEqual([k for (k,) in rows if not k.startswith("case.diagnosisRd.diagnoses[].code: ")], [])
        self.assertEqual(db.execute("SELECT COUNT(*) FROM zeitreihe z WHERE unterdrueckt = 1 AND kennzahl NOT LIKE '%diagnoses[].code: %'").fetchone()[0], 0)
        self.assertIn('"navA": "Felder"', html)

    def test_rare_codes_not_named(self):
        # a row named by a code of 1 to 4 cases would show that the code occurs: such codes share one row
        subs = submissions()
        subs[0]["content"]["case"]["diagnosisRd"]["diagnoses"].append({"code": "ORPHA:12345"})
        html, db = self.build("--mode", "datenkranz", self.write("export.json", subs))
        kats = {r[0] for r in db.execute("SELECT kategorie FROM kennzahl")}
        self.assertNotIn("case.diagnosisRd.diagnoses[].code: ORPHA:12345", kats)
        self.assertNotIn("ORPHA:12345", html)
        self.assertIn("case.diagnosisRd.diagnoses[].code: " + bd.OTHER_CODES.format(min_cell=5), kats)
        self.assertIn("case.diagnosisRd.diagnoses[].code: ORPHA:558", kats)      # 43 cases

    def test_only_small_code_counts_of_the_les(self):
        # primary only (27.11.2026): a code count 1 to 4 of an LE is suppressed, Gesamt and every other cell exact
        p = self.write("export.json", submissions(n_a=23, n_b=9))
        _, db = self.build("--mode", "datenkranz", p)
        rows = db.execute("SELECT k.kategorie, w.wert_text, w.unterdrueckt FROM wert_stand w JOIN kennzahl k USING (zeile) "
                          "WHERE w.zeitraum = 'gesamt'").fetchall()
        self.assertTrue(any(u for _, _, u in rows))
        for kat, text, u in rows:
            if u:
                self.assertTrue(kat.startswith("case.diagnosisRd.diagnoses[].code: "), kat)
                self.assertEqual(text, "<5")
        self.assertEqual(db.execute("SELECT COUNT(*) FROM wert_stand_alle_le WHERE unterdrueckt = 1").fetchone()[0], 0)

    def test_walk_and_names(self):
        self.assertEqual(list(bd.walk({"a": [{"b": 1}, {"b": None}], "c": ""})), [("a[].b", 1)])
        for name in ("metaData.tanC", "x.localCaseId", "plan.recommendedStudies[].id", "patient", "y.identifier", "metaData.addressAGS"):
            self.assertTrue(bd.skipped_name(name), name)
        for name in ("plan.evidenceLevel", "metaData.decisionToInclude", "case.diagnosisRd.libraryType"):
            self.assertFalse(bd.skipped_name(name), name)


class Review20261126Tests(Base):
    """Fixes after the cross-model review of 26.11.2026 (synthetic data)"""

    def test_the_note_shows_the_case_count_as_the_matrix_does(self):
        # RD: the case count is exact since only the diagnosis codes are suppressed (26.11.2026); the note shows it
        # as the matrix does
        _, db = self.build("--mode", "datenkranz", self.write("export.json", submissions(n_a=3, n_b=0)))
        note = db.execute("SELECT hinweis FROM zeitraum").fetchone()[0]
        self.assertIn("3 Fälle", note)
        self.assertIn("nur die Zeilen, die zeigen, welche Erkrankung", note)

    def test_no_alle_next_to_a_suppressed_use_case(self):
        unknown = submissions(n_a=8, n_b=0, disease="unknownDisease")
        p = self.write("export.json", submissions(n_a=1, n_b=6) + unknown)
        _, db = self.build("--mode", "datenkranz", p)
        self.assertNotIn("Alle", [r[0] for r in db.execute("SELECT kurz FROM zeitraum")])

    def test_free_text_is_counted_as_filled_only(self):
        subs = submissions(n_a=1, n_b=0)
        subs[0]["content"]["case"]["diagnosisRd"]["extraInfo"] = "fictitious patient detail"
        subs[0]["content"]["case"]["diagnosisRd"]["freeTextRemark"] = "fictitious patient remark"
        html, db = self.build("--mode", "datenkranz", self.write("export.json", subs))
        text = " ".join(str(x) for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'") for row in db.execute(f"SELECT * FROM {t}") for x in row)
        self.assertNotIn("fictitious", text)
        self.assertNotIn("fictitious", html)
        self.assertIn("case.diagnosisRd.extraInfo", {r[0] for r in db.execute("SELECT kategorie FROM kennzahl")})    # its fill rate
        self.assertTrue(bd.skipped_name("case.diagnosisRd.freeTextRemark"))

    def test_onko_refuses_a_suppressed_embedded_time_series(self):
        d = onko_matrix()
        d["time_series"]["rows"][0]["values"]["LE-B"]["2026-01"] = {"value": "<5", "base": None, "percent": None}
        with self.assertRaises(SystemExit):
            self.build("--mode", "onko", self.write("onko.json", d))
        second = onko_matrix() | {"period": "… - 31.01.2026"}
        second["time_series"] = d["time_series"]
        with self.assertRaises(SystemExit):
            self.build("--mode", "onko", self.write("a.json", onko_matrix()), self.write("b.json", second))

    def test_several_use_cases_have_no_time_series(self):
        _, db = self.build("--mode", "datenkranz", self.write("export.json", submissions() + submissions(disease="oncological")))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM zeitreihe").fetchone()[0], 0)
        _, db = self.build("--mode", "datenkranz", self.write("export1.json", submissions(disease="oncological")))
        self.assertGreater(db.execute("SELECT COUNT(*) FROM zeitreihe").fetchone()[0], 0)


class DataQualityTests(Base):
    """The view "Datenqualität": the section data_quality of the results (data_quality_mvh.py), per source as it is"""

    HOSTILE = ('</script><img src=x onerror=alert(1)>', '"><b>')

    def cells(self, db, zr="gesamt", ds=None):
        """The embedded cells of a source: {line key: {entity: (value, base, percent)}}"""
        ds = ds or db.execute("SELECT MAX(datenstand) FROM dq_quelle WHERE zeitraum = ?", [zr]).fetchone()[0]
        out = {}
        for key, le, value, vtext, base, btext, percent in db.execute(
                "SELECT z.schluessel, l.le, w.wert, w.wert_text, w.nenner, w.nenner_text, w.anteil_prozent FROM dq_wert w "
                "JOIN dq_zeile z USING (datenstand, zeitraum, nr) JOIN dq_le l USING (datenstand, zeitraum, spalte) "
                "WHERE w.datenstand = ? AND w.zeitraum = ?", [ds, zr]):
            out.setdefault(key, {})[le] = (value if vtext is None else vtext, base if btext is None else btext, percent)
        return out

    def expected(self, section):
        return {r["key"]: {e: (v["value"], v["base"], v["percent"]) for e, v in r["values"].items()} for r in section["rows"] if r["values"]}

    def all_text(self, db):
        return " ".join(str(x) for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'") for row in db.execute(f"SELECT * FROM {t}") for x in row)

    def test_section_embedded_for_rd_and_onko(self):
        for mode, d in (("rd", matrix()), ("onko", onko_matrix())):
            section = quality()
            html, db = self.build("--mode", mode, self.write(f"{mode}.json", d | {"data_quality": section}))
            self.assertIn(bd.NAV_QUALITY, html)                                   # the navigation entry of the view
            self.assertNotIn("{{NAV_DQ}}", html)
            self.assertEqual(self.cells(db), self.expected(section))              # count, base and share as in the file
            self.assertEqual(db.execute("SELECT blatt, hinweise FROM dq_quelle").fetchall(),
                             [(section["sheet"], json.dumps(section["notes"], ensure_ascii=False))])
            self.assertEqual(db.execute("SELECT le FROM dq_le ORDER BY spalte").fetchall(), [("Gesamt",), ("LE-A",), ("LE-B",)])
            # one query per (sheet row, name, kind) with section, content, paths; its lines keep level, base label, item, unit
            self.assertEqual(db.execute("SELECT blattzeile, bereich, inhalt, name, art, felder FROM dq_abfrage WHERE blattzeile = 19").fetchall(),
                             [(19, "RD Case", "diagnosisRd", "Diagnostic Extent", "enum", "case.diagnosisRd.diagnosticExtent")])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM dq_abfrage").fetchone()[0], 6)
            lines = db.execute("SELECT z.auspraegung, z.im_schema, z.ebene, z.bezug, z.einheit FROM dq_zeile z JOIN dq_abfrage a USING (abfrage) "
                               "WHERE a.blattzeile = 19 ORDER BY z.nr").fetchall()
            self.assertEqual([(i, k) for i, k, *_ in lines], [("trioGenome", 1), ("singleGenome", 1), ("Trio (alt)", 0), ("(fehlt)", None)])
            self.assertEqual(set(lines[0][2:]), {"Fall", "RD-Fälle mit Erstmeldung im Zeitraum", "Anzahl"})
            # lines without numbers (period, not-available): item and note, no cells
            self.assertEqual(db.execute("SELECT z.auspraegung, z.hinweis, (SELECT COUNT(*) FROM dq_wert w WHERE w.nr = z.nr) FROM dq_zeile z "
                                        "JOIN dq_abfrage a USING (abfrage) WHERE a.art IN ('period', 'not-available') ORDER BY z.nr").fetchall(),
                             [("gesamt", "Anfang bis Ende (exklusiv)", 0), ("nicht verfügbar", "nicht berechenbar", 0)])
            # statistics keep their decimals
            self.assertEqual(self.cells(db)["3|Fall|Mittelwert"]["Gesamt"], (116.47, 30, None))

    def test_old_result_without_section_has_no_view(self):
        for mode, d in (("rd", matrix()), ("onko", onko_matrix())):
            html, db = self.build("--mode", mode, self.write(f"{mode}.json", d))
            self.assertNotIn(bd.NAV_QUALITY, html)
            self.assertNotIn('data-v="dq"', html)
            self.assertNotIn("{{NAV_DQ}}", html)
            for table in ("dq_quelle", "dq_le", "dq_abfrage", "dq_zeile", "dq_wert"):
                self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0, table)
        html, db = self.build("--mode", "rd", self.write("empty.json", matrix() | {"data_quality": {"entities": ["Gesamt"], "rows": []}}))
        self.assertNotIn(bd.NAV_QUALITY, html)
        html, _ = self.build("--mode", "datenkranz", self.write("export.json", submissions()))
        self.assertNotIn('data-v="dq"', html)
        self.assertNotIn("{{NAV_DQ}}", html)

    def test_each_period_and_data_state_has_its_own_section(self):
        q4 = ("Gesamt", "LE-A")                                                   # a quarter can have fewer LEs
        sections = {"gesamt": quality(more=7), "2025-q4": quality(entities=q4, more=1), "2026-q1": quality(more=3)}
        total = self.write("total.json", matrix() | {"data_quality": sections["gesamt"]})
        a = self.write("q4.json", matrix(period="01.10.2025 - 31.12.2025") | {"data_quality": sections["2025-q4"]})
        b = self.write("q1.json", matrix(period="01.01.2026 - 31.03.2026") | {"data_quality": sections["2026-q1"]})
        html, db = self.build("--mode", "rd", f"Gesamt={total}", f"2025-Q4={a}", f"2026-Q1={b}")
        self.assertIn(bd.NAV_QUALITY, html)
        self.assertEqual([r[0] for r in db.execute("SELECT zeitraum FROM zeitraum ORDER BY reihenfolge")], list(sections))
        self.assertEqual({r[0] for r in db.execute("SELECT zeitraum FROM dq_quelle")}, set(sections))
        for zr, section in sections.items():
            self.assertEqual(self.cells(db, zr), self.expected(section), zr)
        self.assertEqual(self.cells(db, "gesamt")["1|Fall|trioGenome"]["LE-A"], (25, 47, 53.2))
        self.assertEqual(self.cells(db, "2025-q4")["1|Fall|trioGenome"]["LE-A"], (19, 41, 46.3))
        self.assertEqual(db.execute("SELECT le FROM dq_le WHERE zeitraum = '2025-q4' ORDER BY spalte").fetchall(), [("Gesamt",), ("LE-A",)])
        # the same query of the sheet has one id in every source (the address of the view stays valid when the period is switched)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM dq_abfrage").fetchone()[0], 6)
        self.assertEqual(db.execute("SELECT COUNT(DISTINCT z.zeitraum) FROM dq_zeile z JOIN dq_abfrage a USING (abfrage) WHERE a.blattzeile = 29").fetchone()[0], 3)
        # two data states of one period: each keeps its section
        old = self.write("old.json", matrix(reference="2026-03-01") | {"data_quality": quality(more=1)})
        new = self.write("new.json", matrix(reference="2026-04-01") | {"data_quality": quality(more=2)})
        _, db = self.build("--mode", "rd", old, new)
        self.assertEqual(self.cells(db, ds="2026-03-01"), self.expected(quality(more=1)))
        self.assertEqual(self.cells(db, ds="2026-04-01"), self.expected(quality(more=2)))

    def test_sources_with_and_without_section(self):
        total = self.write("total.json", matrix() | {"data_quality": quality()})
        part = self.write("part.json", matrix(period="01.10.2025 - 31.12.2025"))          # an older result
        html, db = self.build("--mode", "rd", f"Gesamt={total}", f"2025-Q4={part}")
        self.assertIn(bd.NAV_QUALITY, html)
        self.assertEqual(db.execute("SELECT zeitraum FROM dq_quelle").fetchall(), [("gesamt",)])
        self.assertEqual(db.execute("SELECT COUNT(*) FROM dq_zeile WHERE zeitraum = '2025-q4'").fetchone()[0], 0)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM wert_stand WHERE zeitraum = '2025-q4'").fetchone()[0], 8)       # its matrix is there
        # the total without, a period with the section; and an older data state without
        html, db = self.build("--mode", "rd", f"Gesamt={part}", f"2025-Q4={total}")
        self.assertIn(bd.NAV_QUALITY, html)
        self.assertEqual(db.execute("SELECT zeitraum FROM dq_quelle").fetchall(), [("2025-q4",)])
        old = self.write("old.json", matrix(reference="2026-03-01"))
        html, db = self.build("--mode", "rd", f"Gesamt@2026-03-01={old}", f"Gesamt@2026-04-01={total}")
        self.assertEqual(db.execute("SELECT datenstand, zeitraum FROM dq_quelle").fetchall(), [("2026-04-01", "gesamt")])

    def test_hostile_strings_stay_data(self):
        script, quote = self.HOSTILE
        section = quality(labels={"Gesamt": "Gesamt", "LE-A": script, "LE-B": quote})
        section["rows"][1]["item"], section["rows"][3]["item"] = script, quote     # enum values come from the exported data (3: not in the schema)
        section["rows"][1]["key"], section["rows"][3]["key"] = f"1|Fall|{script}", f"1|Fall|{quote}"
        section["rows"][5]["name"] = section["rows"][6]["name"] = script
        section["rows"][5]["fields"] = section["rows"][6]["fields"] = quote + "<!--<script>"
        section["notes"].append(script + "<!--")
        section["sheet"] = quote + script
        d = matrix() | {"data_quality": section, "labels": {"Gesamt": "Gesamt", "LE-A": script, "LE-B": quote}}
        html, db = self.build("--mode", "rd", self.write("rd.json", d))
        # nothing of it is in the markup of the page: the database is base64, the page inserts its texts as text nodes
        for bad in ("<img", "onerror", '"><b>', "<!--<script>", "alert(1)"):
            self.assertNotIn(bad, html)
        self.assertEqual(html.count("</script>"), html.count("<script"))
        self.assertEqual(len(re.findall(r"<script\b", html)), 4)                 # the database, sql.js, the builder's values, the page
        self.assertEqual(db.execute("SELECT auspraegung, im_schema FROM dq_zeile WHERE im_schema IS NOT NULL ORDER BY nr").fetchall(),
                         [(script, 1), ("singleGenome", 1), (quote, 0)])
        self.assertEqual(db.execute("SELECT bezeichnung FROM dq_le ORDER BY spalte").fetchall(), [("Gesamt",), (script,), (quote,)])
        self.assertEqual(db.execute("SELECT name FROM le ORDER BY kuerzel").fetchall(), [(script,), (quote,)])
        self.assertEqual(db.execute("SELECT name, felder FROM dq_abfrage WHERE blattzeile = 29").fetchall(), [(script, quote + "<!--<script>")])
        self.assertEqual(self.cells(db)[f"1|Fall|{script}"]["LE-A"], (18, 40, 45.0))
        # the page builds its elements from text nodes and attributes only, never from HTML strings
        template = bd.TEMPLATE.read_text(encoding="utf-8")
        for unsafe in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
            self.assertNotIn(unsafe, template)

    def test_only_aggregates_of_the_section_are_embedded(self):
        section = quality()
        section["problems"] = [{"le": "LE-A", "case": "SECRET-CASE-2"}]
        section["rows"][1]["cases"] = ["SECRET-CASE-3"]
        section["rows"][1]["values"]["LE-A"]["cases"] = ["SECRET-CASE-4"]
        html, db = self.build("--mode", "rd", self.write("rd.json", matrix() | {"data_quality": section}))
        self.assertNotIn("SECRET", html)                                         # problems[] of the result (matrix()) and of the section
        self.assertNotIn("SECRET", self.all_text(db))
        self.assertEqual(self.cells(db), self.expected(quality()))

    def test_base_zero_is_kept_as_no_data(self):
        _, db = self.build("--mode", "rd", self.write("rd.json", matrix() | {"data_quality": quality()}))
        cells = self.cells(db)
        self.assertEqual(cells["2|Variante|Eingabe"]["LE-B"], (0, 0, None))       # base 0: no share, the page shows "keine Daten", not 0 %
        self.assertEqual(cells["2|Fall|Eingabe in mindestens einem Eintrag"]["LE-B"], (0, 0, None))
        self.assertEqual(cells["1|Fall|singleGenome"]["LE-B"], (0, 7, 0.0))       # a real 0 % stays 0 %
        self.assertEqual(cells["3|Fall|Median"]["LE-B"], (None, 0, None))         # statistics without units: no value, n = 0
        self.assertEqual(db.execute("SELECT COUNT(*) FROM dq_wert WHERE nenner = 0 AND anteil_prozent IS NOT NULL").fetchone()[0], 0)
        template = bd.TEMPLATE.read_text(encoding="utf-8")
        self.assertIn('if (w.nenner === 0) return { art: "leer", text: "keine Daten"', template)

    def test_suppressed_cells_of_rd(self):
        # RD: in the lines that depend on the diagnosis codes an LE's count or base can be "<5"; kept as text, no number, no share
        section = quality()
        code = {"key": "6|Fall|true", "sheet_row": 23, "section": "RD Case", "content": "diagnosisRd", "name": "no matching code exists, ohne Orpha-Code",
                "query": "wie oft gefüllt?", "fields": "case.diagnosisRd.noMatchingCodeExists", "kind": "enum", "level": "Fall",
                "base_label": "RD-Fälle ohne Orpha-Code", "item": "true", "unit": "Anzahl", "in_schema": True, "by_diagnosis_code": True, "note": "",
                "values": {"Gesamt": {"value": 9, "base": 12, "percent": 75.0}, "LE-A": {"value": "<5", "base": 9, "percent": None},
                           "LE-B": {"value": "<5", "base": "<5", "percent": None}}}
        zero = dict(code, key="6|Fall|false", item="false", values={"Gesamt": {"value": 3, "base": 12, "percent": 25.0},
                                                                     "LE-A": {"value": 3, "base": 9, "percent": 33.3}, "LE-B": {"value": 0, "base": "<5", "percent": None}})
        section["rows"] += [code, zero]
        html, db = self.build("--mode", "rd", self.write("rd.json", matrix() | {"data_quality": section}))
        self.assertEqual(db.execute("SELECT l.le, w.wert, w.wert_text, w.nenner, w.nenner_text, w.anteil_prozent FROM dq_wert w "
                                    "JOIN dq_zeile z USING (datenstand, zeitraum, nr) JOIN dq_le l USING (datenstand, zeitraum, spalte) "
                                    "WHERE z.schluessel = '6|Fall|true' ORDER BY l.spalte").fetchall(),
                         [("Gesamt", 9, None, 12, None, 75.0), ("LE-A", None, "<5", 9, None, None), ("LE-B", None, "<5", None, "<5", None)])
        self.assertEqual(self.cells(db)["6|Fall|false"]["LE-B"], (0, "<5", None))
        self.assertEqual(self.cells(db), self.expected(section))
        self.assertEqual(db.execute("SELECT schluessel FROM dq_zeile WHERE nach_diagnosecode = 1 ORDER BY nr").fetchall(), [("6|Fall|true",), ("6|Fall|false",)])
        # a section without the key by_diagnosis_code (older): false
        older = quality()
        for r in older["rows"]:
            del r["by_diagnosis_code"]
        _, db = self.build("--mode", "rd", self.write("older.json", matrix() | {"data_quality": older}))
        self.assertEqual(db.execute("SELECT COUNT(*), SUM(nach_diagnosecode) FROM dq_zeile").fetchone(), (len(older["rows"]), 0))
        self.assertEqual(self.cells(db), self.expected(older))
        # oncology is never suppressed: refused, like a suppressed cell of the matrix
        with self.assertRaises(SystemExit):
            self.build("--mode", "onko", self.write("onko.json", onko_matrix() | {"data_quality": section}))
        # anything else than a number, null or "<N" is refused, never shown or computed with
        for bad in ("n/a", "<script>", True, [1]):
            broken = quality()
            broken["rows"][1]["values"]["LE-A"]["value"] = bad
            with self.assertRaises(SystemExit):
                self.build("--mode", "rd", self.write("broken.json", matrix() | {"data_quality": broken}))
        broken = quality()
        broken["rows"][1]["values"]["LE-A"]["percent"] = "<5"
        with self.assertRaises(SystemExit):
            self.build("--mode", "rd", self.write("broken.json", matrix() | {"data_quality": broken}))

    def test_section_of_another_shape_is_refused(self):
        for bad in ([], "x", {"rows": {}}, {"rows": [], "entities": "LE-A"}):
            with self.assertRaises(SystemExit):
                self.build("--mode", "rd", self.write("rd.json", matrix() | {"data_quality": bad}))


class HelperTests(unittest.TestCase):
    def test_period_name(self):
        self.assertEqual(bd.period_name("gesamter Export (Erstmeldungen 01.01.2026 - 31.03.2026)"), "Gesamt")
        self.assertEqual(bd.period_name("… - 31.12.2025"), "bis 31.12.2025")
        self.assertEqual(bd.period_name("01.01.2026 - …"), "ab 01.01.2026")

    def test_suppress(self):
        cells = {("r", "Gesamt"): 10, ("r", "A"): 7, ("r", "B"): 3}
        hidden, primary = bd.suppress(cells, [[("r", "Gesamt"), ("r", "A"), ("r", "B")]], 5)
        self.assertEqual((primary, hidden), (1, {("r", "B"), ("r", "A")}))


if __name__ == "__main__":
    unittest.main()
