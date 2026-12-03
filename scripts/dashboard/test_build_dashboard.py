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


ORPHANET = "https://www.orpha.net"
CASES = "RD-Fälle mit Erstmeldung im Zeitraum"
HOSTILE = ('</script><img src=x onerror=alert(1)>', '"><b>', "<!--<script>", "-->", "]]>", "<!--")


ORPHANET = "https://www.orpha.net"
CASES = "RD-Fälle mit Erstmeldung im Zeitraum"
HOSTILE = ('</script><img src=x onerror=alert(1)>', '"><b>', "<!--<script>", "-->", "]]>", "<!--")


def quality(entities=("Gesamt", "LE-A", "LE-B"), more=0, labels=None, changes=True, suppressed=False):
    """
    A small section data_quality as data_quality_mvh.py writes it (Evaluation.section, format 2), with every kind of
    line: values in and not in the schema, the pooled rare values, the special lines, changes, episodes, types, fill
    rates (per unit and per case), distributions with and without "mindestens 1"/"Summe", period, not available.
    LE-B has no variants (base 0) and no case with both board dates (n = 0). changes=False: a period without
    corrections; suppressed=True: "<5" in the line by diagnosis code, as rd_evaluation_matrix.py writes it (without: no LE has a
    count or base of 1 to 4 there, which the dashboard refuses in an RD result).
    """
    c = lambda value, base: {"value": value, "base": base, "percent": round(100 * value / base, 1) if base else None}
    s = lambda value, n: {"value": value, "base": n, "percent": None}
    a, b = 40 + more, 7
    rows = []

    def add(sheet_row, section, content, name, kind, item, cells, fields=(), n=1, level="Fall", base=CASES, unit="Anzahl", query="Auswertung (Enum)",
            note="", by_code=False, **marks):
        query_id = f"{sheet_row}.{kind}.{fields[0] if fields else '-'}" + (f"#{n}" if n > 1 else "")
        rows.append({"key": f"{query_id}|{level}|{item}", "query_id": query_id, "sheet_row": sheet_row, "section": section, "content": content, "name": name,
                     "query": query, "fields": list(fields), "kind": kind, "level": level, "base_label": base, "item": item, "unit": unit, "in_schema": None,
                     "special": None, "stat": None, "per_case": False, **marks, "by_diagnosis_code": by_code,
                     "values": dict(zip(entities, cells)) if cells else None, "note": note})

    le = ("Metadaten", "ID des Leistungserbringers", "submission:submitterId", "episodes")
    add(4, *le, "mit Erstmeldung (ausgewertet)", (c(a + b, a + b + 1), c(a, a + 1), c(b, b)), ["metaData.submission.submitterId"], base="Episoden im Zeitraum", in_schema=True)
    add(4, *le, "ohne Erstmeldung (nicht ausgewertet)", (c(1, a + b + 1), c(1, a + 1), c(0, b)), ["metaData.submission.submitterId"], base="Episoden im Zeitraum", in_schema=True)
    add(5, "Metadaten", "Datum", "submission:date", "period", "gesamt", None, ["metaData.submission.date"], level="", base="", unit="",
        query="nein (legt den Zeitraum fest)", note="Anfang bis Ende (exklusiv)")
    types = ("Metadaten", "Submission", "type:initial/correction", "types")
    add(6, *types, "initial", (c(a + b, a + b + 4), c(a, a + 4), c(b, b)), ["metaData.submission.type"], level="Einreichung", base="Einreichungen im Zeitraum", in_schema=True)
    add(6, *types, "correction", (c(4, a + b + 4), c(4, a + 4), c(0, b)), ["metaData.submission.type"], level="Einreichung", base="Einreichungen im Zeitraum", in_schema=True)
    changed = ("Metadaten", "Submission", "type:correction/(addition)", "changes")
    unit = {"level": "Einreichung", "base": "Korrekturen und Ergänzungen im Zeitraum", "query": "veränderte Felder: Häufigkeit"}
    if changes:
        add(7, *changed, "case.diagnosisRd.phenotypes[].code", (c(2, 4), c(2, 4), c(0, 0)), **unit)
        add(7, *changed, "(keine Änderung)", (c(1, 4), c(1, 4), c(0, 0)), special="no_change", **unit)
        add(7, *changed, "(keine vorherige Submission im Export)", (c(1, 4), c(1, 4), c(0, 0)), special="no_previous", **unit)
    else:
        add(7, *changed, "(keine Korrekturen/Ergänzungen im Zeitraum)", (c(0, 0), c(0, 0), c(0, 0)), special="no_changes", **unit)
    board = ("Metadaten", "Board Decision", "Zeitspanne Board 1 bis Board 2 (Tage)", "distribution")      # a duration: statistics only
    for item, stat, total in (("Mittelwert", "mean", 116.47), ("Median", "median", 117), ("1. Quartil", "q1", 87.5), ("3. Quartil", "q3", 145.5),
                              ("Minimum", "min", 15), ("Maximum", "max", 236 + more)):
        add(15, *board, item, (s(total, 30), s(total, 30), s(None, 0)), ["metaData.molecularBoardDecisionDate", "plan.carePlanRd.molecularBoardDecisionDate"],
            base="Fälle mit beiden Daten", unit="Statistik", query="Histogramm", stat=stat)
    add(18, "RD Case", "diagnosisRd", "Klasse ohne Werteliste", "enum", "früh", (c(a, a + b), c(a, a), c(0, b)), ["case.diagnosisRd.onsetClass"])    # no schema list
    extent = ("RD Case", "diagnosisRd", "Diagnostic Extent", "enum")
    for item, cells, marks in (
            ("trioGenome", (c(20 + more, a + b), c(18 + more, a), c(2, b)), {"in_schema": True}),
            ("singleGenome", (c(0, a + b), c(0, a), c(0, b)), {"in_schema": True}),
            ("duoGenome", (c(10, a + b), c(10, a), c(0, b)), {"in_schema": True}),
            ("(Wert nicht im Schema)", (c(3, a + b), c(2, a), c(1, b)), {"in_schema": False, "special": "other"}),
            ("(leere Liste)", (c(2, a + b), c(2, a), c(0, b)), {"special": "empty_list"}),
            ("(kein einfacher Wert)", (c(4, a + b), c(4, a), c(0, b)), {"special": "not_simple"}),
            ("(nicht auswertbar)", (c(3, a + b), c(3, a), c(0, b)), {"special": "not_readable"}),
            ("(fehlt)", (c(5, a + b), c(1, a), c(4, b)), {"special": "missing"})):
        add(19, *extent, item, cells, ["case.diagnosisRd.diagnosticExtent"], **marks)
    code = ("RD Case", "diagnosisRd")           # two queries of one sheet row, kind and first path: the second one is "#2"
    add(23, *code, "no matching code exists", "enum", "true", (c(30, a + b), c(28, a), c(2, b)), ["case.diagnosisRd.noMatchingCodeExists"], in_schema=True)
    hidden = {"value": "<5", "base": "<5", "percent": None}
    add(23, *code, "no matching code exists, ohne Orpha-Code", "enum", "true", (c(9, 12), {"value": "<5", "base": 9, "percent": None} if suppressed else c(6, 9),
                                                                                hidden if suppressed else c(0, 0)),
        ["case.diagnosisRd.noMatchingCodeExists", "case.diagnosisRd.diagnoses[].system"], n=2, base="RD-Fälle ohne Orpha-Code", by_code=True, in_schema=True)
    add(23, *code, "no matching code exists, ohne Orpha-Code", "enum", "false", (c(3, 12), c(0, 9), {"value": 0, "base": "<5", "percent": None} if suppressed else c(0, 0)),
        ["case.diagnosisRd.noMatchingCodeExists", "case.diagnosisRd.diagnoses[].system"], n=2, base="RD-Fälle ohne Orpha-Code", by_code=True, in_schema=True)
    variants = ("RD Case", "Molecular Report", "Varianten je Fall", "distribution")      # a count per unit: also "mindestens 1" and "Summe"
    add(28, *variants, "mindestens 1", (c(8, a + b), c(8, a), c(0, b)), ["molecular.smallVariants[]"], query="Anzahl", stat="at_least_one")
    add(28, *variants, "Summe", (s(12 + more, a + b), s(12 + more, a), s(0, b)), ["molecular.smallVariants[]"], unit="Summe", query="Anzahl", stat="sum")
    add(28, *variants, "Median", (s(0, a + b), s(0, a), s(0, b)), ["molecular.smallVariants[]"], unit="Statistik", query="Anzahl", stat="median")
    genes = ("RD Case", "Molecular Report", "Genes Code", "fill")
    paths = ["molecular.smallVariants[].genes", "molecular.copyNumberVariants[].genes"]
    add(29, *genes, "Eingabe", (c(9 + more, 12 + more), c(9 + more, 12 + more), c(0, 0)), paths, level="Variante", base="Varianten", query="wie häufig?")
    add(29, *genes, "Eingabe in mindestens einem Eintrag", (c(6, 8), c(6, 8), c(0, 0)), paths, base="Fälle, die Varianten haben", query="wie häufig?", per_case=True)
    add(52, "RD Case", "diagnosisRd", "konsistent mit Follow-up?", "not-available", "nicht verfügbar", None, level="", base="", unit="",
        query="(Konsistent mit Follow up?)", note="nicht berechenbar", special="not_available")
    return {"format": 2, "sheet": "Abfragen.xlsx, Blatt Datenqualität_KDK", "entities": list(entities), "labels": labels or {e: e for e in entities}, "rows": rows,
            "notes": ["Gezählt werden Fälle, nicht Einreichungen.", "Jede Zahl mit Bezug."]}


def format_1(section):
    """The same section as data_quality_mvh.py wrote it before "format": 2: no format, query_id, stat, special, per_case;
    the paths as one string; the key from the number of the field; in_schema null for every special line"""
    numbers, rows = {}, []
    for r in section["rows"]:
        i = numbers.setdefault(r["query_id"], len(numbers))
        old = {k: v for k, v in r.items() if k not in ("query_id", "stat", "special", "per_case")}
        rows.append(old | {"key": f"{i}|{r['level']}|{r['item']}", "fields": ", ".join(r["fields"]), "in_schema": None if r["special"] else r["in_schema"]})
    return {k: v for k, v in section.items() if k != "format"} | {"rows": rows}


def line(section, query_id, item, level=None):
    """A line of a section by query, item and, where a query has two levels, level"""
    return next(r for r in section["rows"] if r["key"].startswith(query_id + "|") and r["item"] == item and level in (None, r["level"]))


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
                                                "diagnoses": [{"code": "ORPHA:558", "system": ORPHANET}, {"code": f"ORPHA:{900 + i % 3}", "system": ORPHANET}]}}}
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

    def test_the_plausibility_checks_under_their_old_and_new_name(self):
        # results before 12/2026 name the section "Rückfragen an LE (…)" and carry problems[] (case keys, TANs)
        v = lambda value, base: {"value": value, "base": base, "percent": round(100 * value / base, 1)}
        jsons = []
        for name, section in (("alt", "Rückfragen an LE (Anzahl, Einzelfälle siehe Rückfragen)"),
                              ("neu", "Plausibilitätsprüfungen (Anzahl Fälle)")):
            m = matrix(period=f"Zeitraum {name}")
            if name == "neu":
                del m["problems"]
            m["rows"] += [{"key": f"{section} | {item}", "section": section, "item": item, "unit": "Anzahl",
                           "base_label": "Fälle", "values": {"Gesamt": v(n, 47), "LE-A": v(n, 40), "LE-B": v(0, 7)}}
                          for item, n in (("GFK1 nach dem Einreichungsdatum", 3), ("Fall nicht auswertbar", 44))]
            jsons.append(f"{name}={self.write(f'{name}.json', m)}")
            _, db = self.build("--mode", "rd", jsons[-1])          # each alone: no distribution of the counts
            self.assertEqual(db.execute("SELECT COUNT(*) FROM facette WHERE abschnitt = ?", (section,)).fetchone()[0], 0, name)
        html, db = self.build("--mode", "rd", *jsons)
        self.assertNotIn("SECRET", html)
        sections = {r[0] for r in db.execute("SELECT abschnitt FROM kennzahl")}
        self.assertTrue({"Rückfragen an LE (Anzahl, Einzelfälle siehe Rückfragen)", "Plausibilitätsprüfungen (Anzahl Fälle)"} <= sections)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM facette WHERE abschnitt LIKE 'Rückfragen%' OR abschnitt LIKE 'Plausibilit%'").fetchone()[0], 0)

    def test_a_case_list_is_refused(self):
        # a case file of --export-case-ids-with-issues (or a Rückfragen file of an earlier version), by name or by its
        # columns, as source or as time series: refused, nothing written
        text = "Prüfung;LE;Fall;Einreichung (tanC);Detail\nFall nicht auswertbar;LE-A;SECRET-CASE-9;SECRET-TAN-9;x\n"
        rd = self.write("rd.json", matrix())
        for name in ("rd_gesamt_faelle_mit_auffaelligkeiten_LE-A.csv", "m_rueckfragen_LE-A.csv", "renamed.csv"):
            case_list = self.dir / name
            case_list.write_text(text, encoding="utf-8-sig")
            for args in (("--mode", "rd", rd, "--time-series", case_list), ("--mode", "rd", case_list), (case_list,)):
                with self.subTest(name=name, args=args), self.assertRaises(SystemExit) as refused:
                    self.build(*args)
                self.assertNotIn("SECRET", str(refused.exception))
                # by name, or by the columns of a time series; a renamed one as source isn't JSON
                expected = "not readable" if name == "renamed.csv" and "--time-series" not in args else "a case list"
                self.assertIn(expected, str(refused.exception))
                self.assertFalse((self.dir / "dashboard.html").exists())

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
        html, db = self.build("--mode", "datenkranz", "--min-cell", "5", p)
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
    # the tests of the suppression pass --min-cell 5: by default nothing is suppressed (decision of 02.12.2026)
    def test_no_identifiers_and_suppression(self):
        p = self.write("export.json", submissions())
        html, db = self.build("--mode", "datenkranz", "--min-cell", "5", p)
        text = " ".join(str(x) for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'") for row in db.execute(f"SELECT * FROM {t}") for x in row)
        for secret in ("TAN-LE", "LOCAL-LE", "CASE-LE", "Bemerkung", "SUBMITTER-"):
            self.assertNotIn(secret, text)
            self.assertNotIn(secret, html)
        notes = db.execute("SELECT hinweis FROM zeitraum").fetchone()[0]
        for path in ("metaData.tanC", "metaData.submission.submitterId"):          # a key outside the schema isn't named at all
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
        subs[0]["content"]["case"]["diagnosisRd"]["diagnoses"].append({"code": "ORPHA:12345", "system": ORPHANET})
        html, db = self.build("--mode", "datenkranz", "--min-cell", "5", self.write("export.json", subs))
        kats = {r[0] for r in db.execute("SELECT kategorie FROM kennzahl")}
        self.assertNotIn("case.diagnosisRd.diagnoses[].code: ORPHA:12345", kats)
        self.assertNotIn("ORPHA:12345", html)
        self.assertIn("case.diagnosisRd.diagnoses[].code: " + bd.OTHER_CODES.format(min_cell=5), kats)
        self.assertIn("case.diagnosisRd.diagnoses[].code: ORPHA:558", kats)      # 43 cases

    def test_only_small_code_counts_of_the_les(self):
        # primary only (27.11.2026): a code count 1 to 4 of an LE is suppressed, Gesamt and every other cell exact
        p = self.write("export.json", submissions(n_a=23, n_b=9))
        _, db = self.build("--mode", "datenkranz", "--min-cell", "5", p)
        rows = db.execute("SELECT k.kategorie, w.wert_text, w.unterdrueckt FROM wert_stand w JOIN kennzahl k USING (zeile) "
                          "WHERE w.zeitraum = 'gesamt'").fetchall()
        self.assertTrue(any(u for _, _, u in rows))
        for kat, text, u in rows:
            if u:
                self.assertTrue(kat.startswith("case.diagnosisRd.diagnoses[].code: "), kat)
                self.assertEqual(text, "<5")
        self.assertEqual(db.execute("SELECT COUNT(*) FROM wert_stand_alle_le WHERE unterdrueckt = 1").fetchone()[0], 0)

    def test_walk_and_names(self):
        self.assertEqual(list(bd.walk({"case": [{"code": 1}, {"code": None}], "text": ""})), [("case[].code", 1)])
        self.assertEqual(list(bd.walk({"case": {"P-0042": 1}})), [("(Feld nicht im Schema)", 1)])      # a key outside the schema
        for name in ("metaData.tanC", "x.localCaseId", "plan.recommendedStudies[].id", "patient", "y.identifier", "metaData.addressAGS"):
            self.assertTrue(bd.skipped_name(name), name)
        for name in ("plan.evidenceLevel", "metaData.decisionToInclude", "case.diagnosisRd.libraryType"):
            self.assertFalse(bd.skipped_name(name), name)


class Review20261126Tests(Base):
    """Fixes after the cross-model review of 26.11.2026 (synthetic data)"""

    def test_the_note_shows_the_case_count_as_the_matrix_does(self):
        # RD: the case count is exact since only the diagnosis codes are suppressed (26.11.2026); the note shows it
        # as the matrix does
        _, db = self.build("--mode", "datenkranz", "--min-cell", "5", self.write("export.json", submissions(n_a=3, n_b=0)))
        note = db.execute("SELECT hinweis FROM zeitraum").fetchone()[0]
        self.assertIn("3 Fälle", note)
        self.assertIn("nur die Zeilen, die zeigen, welche Erkrankung", note)

    def test_no_alle_next_to_a_suppressed_use_case(self):
        unknown = submissions(n_a=8, n_b=0, disease="unknownDisease")
        p = self.write("export.json", submissions(n_a=1, n_b=6) + unknown)
        _, db = self.build("--mode", "datenkranz", "--min-cell", "5", p)
        self.assertNotIn("Alle", [r[0] for r in db.execute("SELECT kurz FROM zeitraum")])

    def test_free_text_is_counted_as_filled_only(self):
        subs = submissions(n_a=1, n_b=0)
        subs[0]["content"]["case"]["diagnosisRd"]["extraInfo"] = "fictitious patient detail"
        subs[0]["content"]["case"]["diagnosisRd"]["freeTextRemark"] = "fictitious patient remark"
        html, db = self.build("--mode", "datenkranz", self.write("export.json", subs))
        text = " ".join(str(x) for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'") for row in db.execute(f"SELECT * FROM {t}") for x in row)
        self.assertNotIn("fictitious", text)
        self.assertNotIn("fictitious", html)
        self.assertIn("(Feld nicht im Schema)", {r[0] for r in db.execute("SELECT kategorie FROM kennzahl")})    # its fill rate, no key outside the schema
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
        _, db = self.build("--mode", "datenkranz", "--min-cell", "5", self.write("export.json", submissions() + submissions(disease="oncological")))
        self.assertEqual(db.execute("SELECT COUNT(*) FROM zeitreihe").fetchone()[0], 0)
        _, db = self.build("--mode", "datenkranz", "--min-cell", "5", self.write("export1.json", submissions(disease="oncological")))
        self.assertGreater(db.execute("SELECT COUNT(*) FROM zeitreihe").fetchone()[0], 0)


class DataQualityTests(Base):
    """The view "Datenqualität": the section data_quality of the results (data_quality_mvh.py), per source as it is"""

    EXTENT, GENES, BOARD = "19.enum.case.diagnosisRd.diagnosticExtent", "29.fill.molecular.smallVariants[].genes", "15.distribution.metaData.molecularBoardDecisionDate"
    TABLES = ("dq_quelle", "dq_le", "dq_abfrage", "dq_zeile", "dq_wert")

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

    def marks(self, db):
        """What the page knows of each line: (kind, item, special, stat, per case, in schema, by diagnosis code)"""
        return db.execute("SELECT a.art, z.auspraegung, z.sonderfall, z.statistik, z.je_fall, z.im_schema, z.nach_diagnosecode FROM dq_zeile z "
                          "JOIN dq_abfrage a USING (abfrage) ORDER BY z.nr").fetchall()

    def view_data(self, db):
        return {t: db.execute(f"SELECT * FROM {t} ORDER BY 1, 2, 3, 4").fetchall() for t in self.TABLES}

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
            # one query per query_id with sheet row, section, content, paths (a list); its lines keep level, base label, item, unit
            self.assertEqual(db.execute("SELECT kennung, blattzeile, bereich, inhalt, name, art, felder FROM dq_abfrage WHERE blattzeile = 19").fetchall(),
                             [(self.EXTENT, 19, "RD Case", "diagnosisRd", "Diagnostic Extent", "enum", '["case.diagnosisRd.diagnosticExtent"]')])
            self.assertEqual([r[0] for r in db.execute("SELECT kennung FROM dq_abfrage ORDER BY abfrage")], list(dict.fromkeys(r["query_id"] for r in section["rows"])))
            self.assertEqual(db.execute("SELECT felder FROM dq_abfrage WHERE blattzeile = 29").fetchone()[0],
                             '["molecular.smallVariants[].genes", "molecular.copyNumberVariants[].genes"]')
            lines = db.execute("SELECT z.ebene, z.bezug, z.einheit FROM dq_zeile z JOIN dq_abfrage a USING (abfrage) WHERE a.blattzeile = 19").fetchall()
            self.assertEqual(set(lines), {("Fall", CASES, "Anzahl")})
            # lines without numbers (period, not available): item and note, no cells
            self.assertEqual(db.execute("SELECT z.auspraegung, z.hinweis, (SELECT COUNT(*) FROM dq_wert w WHERE w.nr = z.nr) FROM dq_zeile z "
                                        "JOIN dq_abfrage a USING (abfrage) WHERE a.art IN ('period', 'not-available') ORDER BY z.nr").fetchall(),
                             [("gesamt", "Anfang bis Ende (exklusiv)", 0), ("nicht verfügbar", "nicht berechenbar", 0)])
            # statistics keep their decimals
            self.assertEqual(self.cells(db)[f"{self.BOARD}|Fall|Mittelwert"]["Gesamt"], (116.47, 30, None))

    LINES = [      # every kind of line of quality(): (kind, item, special, stat, per case, in schema, by diagnosis code)
        ("episodes", "mit Erstmeldung (ausgewertet)", None, None, 0, 1, 0), ("episodes", "ohne Erstmeldung (nicht ausgewertet)", None, None, 0, 1, 0),
        ("period", "gesamt", None, None, 0, None, 0),
        ("types", "initial", None, None, 0, 1, 0), ("types", "correction", None, None, 0, 1, 0),
        ("changes", "case.diagnosisRd.phenotypes[].code", None, None, 0, None, 0), ("changes", "(keine Änderung)", "no_change", None, 0, None, 0),
        ("changes", "(keine vorherige Submission im Export)", "no_previous", None, 0, None, 0),
        ("distribution", "Mittelwert", None, "mean", 0, None, 0), ("distribution", "Median", None, "median", 0, None, 0),
        ("distribution", "1. Quartil", None, "q1", 0, None, 0), ("distribution", "3. Quartil", None, "q3", 0, None, 0),
        ("distribution", "Minimum", None, "min", 0, None, 0), ("distribution", "Maximum", None, "max", 0, None, 0),
        ("enum", "früh", None, None, 0, None, 0),                                 # a field without a list of values
        ("enum", "trioGenome", None, None, 0, 1, 0), ("enum", "singleGenome", None, None, 0, 1, 0), ("enum", "duoGenome", None, None, 0, 1, 0),
        ("enum", "(Wert nicht im Schema)", "other", None, 0, 0, 0), ("enum", "(leere Liste)", "empty_list", None, 0, None, 0),
        ("enum", "(kein einfacher Wert)", "not_simple", None, 0, None, 0), ("enum", "(nicht auswertbar)", "not_readable", None, 0, None, 0),
        ("enum", "(fehlt)", "missing", None, 0, None, 0),
        ("enum", "true", None, None, 0, 1, 0), ("enum", "true", None, None, 0, 1, 1), ("enum", "false", None, None, 0, 1, 1),
        ("distribution", "mindestens 1", None, "at_least_one", 0, None, 0), ("distribution", "Summe", None, "sum", 0, None, 0),
        ("distribution", "Median", None, "median", 0, None, 0),
        ("fill", "Eingabe", None, None, 0, None, 0), ("fill", "Eingabe in mindestens einem Eintrag", None, None, 1, None, 0),
        ("not-available", "nicht verfügbar", "not_available", None, 0, None, 0)]

    def test_format_2_is_read_by_its_keys(self):
        _, db = self.build("--mode", "rd", self.write("rd.json", matrix() | {"data_quality": quality()}))
        self.assertEqual(self.marks(db), self.LINES)
        _, db = self.build("--mode", "rd", self.write("none.json", matrix() | {"data_quality": quality(changes=False)}))
        self.assertIn(("changes", "(keine Korrekturen/Ergänzungen im Zeitraum)", "no_changes", None, 0, None, 0), self.marks(db))
        # the keys say what a line is, not its text: other texts keep their marks, and a value that reads like a special line is a value
        section = quality()
        for item, new in (("(fehlt)", "ohne Angabe"), ("(Wert nicht im Schema)", "Sonstige"), ("Median", "Zentralwert"),
                          ("mindestens 1", "eine oder mehr"), ("Eingabe in mindestens einem Eintrag", "je Fall"), ("nicht verfügbar", "n. v."),
                          ("früh", "Median")):
            for r in section["rows"]:
                r["item"] = new if r["item"] == item else r["item"]
        _, db = self.build("--mode", "rd", self.write("texts.json", matrix() | {"data_quality": section}))
        # the pooled line keeps its fixed label
        renamed = {"(fehlt)": "ohne Angabe", "(Wert nicht im Schema)": "(Wert nicht im Schema)", "Median": "Zentralwert", "mindestens 1": "eine oder mehr",
                   "Eingabe in mindestens einem Eintrag": "je Fall", "nicht verfügbar": "n. v.", "früh": "Median"}
        self.assertEqual(self.marks(db), [(k, renamed.get(i, i), *rest) for k, i, *rest in self.LINES])

    def test_format_1_is_brought_into_the_same_shape(self):
        # the section as the script wrote it before "format": 2: the marks come from the item texts, the paths from the string, the id from row, kind, first path
        for options in ({}, {"changes": False}, {"suppressed": True}, {"more": 3, "entities": ("Gesamt", "LE-A")}):
            new, old = quality(**options), format_1(quality(**options))
            self.assertNotIn("format", old)
            self.assertEqual({type(r["fields"]) for r in old["rows"]}, {str})
            self.assertFalse({"query_id", "stat", "special", "per_case"} & set(old["rows"][0]))
            _, db_new = self.build("--mode", "rd", self.write("new.json", matrix() | {"data_quality": new}))
            _, db_old = self.build("--mode", "rd", self.write("old.json", matrix() | {"data_quality": old}))
            want, got = self.view_data(db_new), self.view_data(db_old)
            for table in self.TABLES:                                             # the same embedded view data from both formats
                self.assertEqual(got[table], want[table], (table, options))
            self.assertEqual(self.cells(db_old), self.expected(new))
        _, db = self.build("--mode", "rd", self.write("old.json", matrix() | {"data_quality": format_1(quality())}))
        self.assertEqual(self.marks(db), self.LINES)
        self.assertEqual([r[0] for r in db.execute("SELECT kennung FROM dq_abfrage WHERE blattzeile = 23 ORDER BY abfrage")],
                         ["23.enum.case.diagnosisRd.noMatchingCodeExists", "23.enum.case.diagnosisRd.noMatchingCodeExists#2"])
        self.assertEqual(db.execute("SELECT kennung, felder FROM dq_abfrage WHERE blattzeile = 7").fetchall(), [("7.changes.-", "[]")])
        # the function itself: format 1 normalised equals format 2 normalised
        self.assertEqual(bd.normalise_quality(format_1(quality(suppressed=True))), bd.normalise_quality(quality(suppressed=True)))
        self.assertEqual([{k: r[k] for k in ("key", "query_id", "fields", "stat", "special", "per_case", "in_schema")} for r in bd.normalise_quality(quality())],
                         [{k: r[k] for k in ("key", "query_id", "fields", "stat", "special", "per_case", "in_schema")} for r in quality()["rows"]])
        # in format 1 a text that is special in one kind of line is none in another (a statistic's name as an enum value, a special text in a fill rate)
        old = format_1(quality())
        for item, new in (("früh", "Median"), ("Eingabe", "(fehlt)")):
            next(r for r in old["rows"] if r["item"] == item)["item"] = new
        rows = bd.normalise_quality(old)
        self.assertEqual([(r["stat"], r["special"]) for r in rows if r["item"] == "Median" and r["kind"] == "enum"], [(None, None)])
        self.assertEqual([(r["stat"], r["special"], r["per_case"]) for r in rows if r["item"] == "(fehlt)" and r["kind"] == "fill"], [(None, None, False)])

    def test_old_result_without_section_has_no_view(self):
        for mode, d in (("rd", matrix()), ("onko", onko_matrix())):
            html, db = self.build("--mode", mode, self.write(f"{mode}.json", d))
            self.assertNotIn(bd.NAV_QUALITY, html)
            self.assertNotIn('data-v="dq"', html)
            self.assertNotIn("{{NAV_DQ}}", html)
            for table in self.TABLES:
                self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0, table)
        html, db = self.build("--mode", "rd", self.write("empty.json", matrix() | {"data_quality": {"entities": ["Gesamt"], "rows": []}}))
        self.assertNotIn(bd.NAV_QUALITY, html)
        html, _ = self.build("--mode", "datenkranz", self.write("export.json", submissions()))
        self.assertNotIn('data-v="dq"', html)
        self.assertNotIn("{{NAV_DQ}}", html)

    def test_each_period_and_data_state_has_its_own_section(self):
        q4 = ("Gesamt", "LE-A")                                                   # a quarter can have fewer LEs
        sections = {"gesamt": quality(more=7), "2025-q4": format_1(quality(entities=q4, more=1)), "2026-q1": quality(more=3, changes=False)}
        total = self.write("total.json", matrix() | {"data_quality": sections["gesamt"]})
        a = self.write("q4.json", matrix(period="01.10.2025 - 31.12.2025") | {"data_quality": sections["2025-q4"]})        # an older file, format 1
        b = self.write("q1.json", matrix(period="01.01.2026 - 31.03.2026") | {"data_quality": sections["2026-q1"]})
        html, db = self.build("--mode", "rd", f"Gesamt={total}", f"2025-Q4={a}", f"2026-Q1={b}")
        self.assertIn(bd.NAV_QUALITY, html)
        self.assertEqual([r[0] for r in db.execute("SELECT zeitraum FROM zeitraum ORDER BY reihenfolge")], list(sections))
        self.assertEqual({r[0] for r in db.execute("SELECT zeitraum FROM dq_quelle")}, set(sections))
        sections["2025-q4"] = quality(entities=q4, more=1)                        # the keys of format 2
        for zr, section in sections.items():
            self.assertEqual(self.cells(db, zr), self.expected(section), zr)
        self.assertEqual(self.cells(db, "gesamt")[f"{self.EXTENT}|Fall|trioGenome"]["LE-A"], (25, 47, 53.2))
        self.assertEqual(self.cells(db, "2025-q4")[f"{self.EXTENT}|Fall|trioGenome"]["LE-A"], (19, 41, 46.3))
        self.assertEqual(db.execute("SELECT le FROM dq_le WHERE zeitraum = '2025-q4' ORDER BY spalte").fetchall(), [("Gesamt",), ("LE-A",)])
        # the same query of the sheet has one id in every source, whatever the format (the address of the view stays valid when the period is switched)
        self.assertEqual(db.execute("SELECT COUNT(*), COUNT(DISTINCT kennung) FROM dq_abfrage").fetchone(), (12, 12))
        self.assertEqual(db.execute("SELECT COUNT(DISTINCT z.zeitraum) FROM dq_zeile z JOIN dq_abfrage a USING (abfrage) WHERE a.blattzeile = 29").fetchone()[0], 3)
        # two data states of one period: each keeps its section
        old = self.write("old.json", matrix(reference="2026-03-01") | {"data_quality": quality(more=1)})
        new = self.write("new.json", matrix(reference="2026-04-01") | {"data_quality": quality(more=2)})
        _, db = self.build("--mode", "rd", old, new)
        self.assertEqual(self.cells(db, ds="2026-03-01"), self.expected(quality(more=1)))
        self.assertEqual(self.cells(db, ds="2026-04-01"), self.expected(quality(more=2)))
        # a query whose texts differ between two sources is kept with both texts, under the same query_id
        other = quality(more=2)
        for r in other["rows"]:
            r["name"] = r["name"].replace("Diagnostic Extent", "Diagnostic extent (neu)")
        newer = self.write("newer.json", matrix(reference="2026-04-01") | {"data_quality": other})
        _, db = self.build("--mode", "rd", old, newer)
        self.assertEqual(db.execute("SELECT name FROM dq_abfrage WHERE kennung = ? ORDER BY abfrage", [self.EXTENT]).fetchall(),
                         [("Diagnostic extent (neu)",), ("Diagnostic Extent",)])

    def test_a_query_is_addressed_by_its_query_id(self):
        # the page's address of a query is #dq/<query_id>: one query per id in every source, the same id in every source and format
        paths = [self.write("total.json", matrix() | {"data_quality": quality(more=2)}),
                 self.write("q4.json", matrix(period="01.10.2025 - 31.12.2025") | {"data_quality": format_1(quality(changes=False))}),
                 self.write("q1.json", matrix(period="01.01.2026 - 31.03.2026") | {"data_quality": quality(suppressed=True)})]
        _, db = self.build("--mode", "rd", f"Gesamt={paths[0]}", f"2025-Q4={paths[1]}", f"2026-Q1={paths[2]}")
        ids = list(dict.fromkeys(r["query_id"] for r in quality()["rows"]))
        self.assertIn("23.enum.case.diagnosisRd.noMatchingCodeExists#2", ids)
        for zr in ("gesamt", "2025-q4", "2026-q1"):
            got = [r[0] for r in db.execute("SELECT a.kennung FROM dq_zeile z JOIN dq_abfrage a USING (abfrage) WHERE z.zeitraum = ? "
                                            "GROUP BY a.abfrage ORDER BY MIN(z.nr)", [zr])]
            self.assertEqual(got, ids, zr)
        # lines of one query_id whose name differs (not written by the script) could be two queries shown as one: refused
        # (test_two_queries_under_one_id_are_refused)
        odd = quality()
        line(odd, self.EXTENT, "(fehlt)")["name"] = "Diagnostic Extent, anders geschrieben"
        with self.assertRaises(SystemExit):
            self.build("--mode", "rd", self.write("odd.json", matrix() | {"data_quality": odd}))
        template = bd.TEMPLATE.read_text(encoding="utf-8")
        self.assertIn('const dqPfad = (a) => "dq/" + encodeURIComponent(a.kennung);', template)
        self.assertNotIn('ln("dq/" + a.id)', template)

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
        script, quote, comment = HOSTILE[:3]
        for make in (lambda s: s, format_1):
            section = quality(labels={"Gesamt": "Gesamt", "LE-A": script, "LE-B": quote})
            trio, alt, fill = line(section, self.EXTENT, "trioGenome"), line(section, self.EXTENT, "duoGenome"), [r for r in section["rows"] if r["kind"] == "fill"]
            trio["item"], alt["item"] = script, quote                             # values of the export, not in the schema: pooled (02.12.2026)
            trio["key"], alt["key"] = f"{self.EXTENT}|Fall|{script}", f"{self.EXTENT}|Fall|{quote}"
            for r in fill:
                r["name"], r["fields"] = script, [quote + comment, "molecular.x"]
            section["notes"].append(script + "<!--")
            section["sheet"] = quote + script
            d = matrix() | {"data_quality": make(section), "labels": {"Gesamt": "Gesamt", "LE-A": script, "LE-B": quote}}
            html, db = self.build("--mode", "rd", self.write("rd.json", d))
            # nothing of it is in the markup of the page: the database is base64, the page inserts its texts as text nodes
            for bad in ("<img", "onerror", '"><b>', "<!--<script>", "alert(1)"):
                self.assertNotIn(bad, html)
            self.assertEqual(html.count("</script>"), html.count("<script"))
            self.assertEqual(len(re.findall(r"<script\b", html)), 4)             # the database, sql.js, the builder's values, the page
            self.assertEqual(db.execute("SELECT z.auspraegung, z.im_schema FROM dq_zeile z JOIN dq_abfrage a USING (abfrage) "
                                        "WHERE a.kennung = ? AND z.sonderfall IS NULL ORDER BY z.nr", [self.EXTENT]).fetchall(),
                             [("singleGenome", 1)])
            self.assertEqual(db.execute("SELECT bezeichnung FROM dq_le ORDER BY spalte").fetchall(), [("Gesamt",), (script,), (quote,)])
            self.assertEqual(db.execute("SELECT name FROM le ORDER BY kuerzel").fetchall(), [(script,), (quote,)])
            self.assertEqual(db.execute("SELECT name, felder FROM dq_abfrage WHERE blattzeile = 29").fetchall(),
                             [(script, json.dumps([quote + comment, "molecular.x"]))])
            self.assertEqual(json.loads(db.execute("SELECT hinweise FROM dq_quelle").fetchone()[0])[-1], script + "<!--")
            self.assertEqual(self.cells(db)[f"{self.EXTENT}|Fall|(Wert nicht im Schema)"]["LE-A"], (30, 40, 75.0))
        # the page builds its elements from text nodes and attributes only, never from HTML strings
        template = bd.TEMPLATE.read_text(encoding="utf-8")
        for unsafe in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
            self.assertNotIn(unsafe, template)

    def test_values_for_the_page_cannot_leave_their_script_block(self):
        # what the builder hands the page as JavaScript values (notes of the result, titles of the key figures, names of the sources):
        # "<", ">" and "&" are written as \u escapes, so "<!--", "<!--<script>", "</script>", "-->" and "]]>" never appear in the block
        hostile = list(HOSTILE)
        section = quality(labels={"Gesamt": "Gesamt", "LE-A": "LE-A <!--<script>", "LE-B": "LE-B -->"})
        next(r for r in section["rows"] if r["item"] == "früh")["item"] = "<!--<script></script>-->"     # a field without a list of values
        section["notes"] += hostile
        d = matrix() | {"data_quality": section, "labels": section["labels"], "notes": hostile + ["Stichtag 2026-04-01", "a & b \u2028 c"]}
        d["rows"][1]["base_label"] = "<!--<script>"                               # into the title of a key figure
        d["rows"][1]["item"] = "Diagnose"
        html, db = self.build("--mode", "rd", "--title", "T <!-- --> </script><img src=x>", f"A <!--<script> -->={self.write('rd.json', d)}")
        block = re.search(r"<script>\s*\(function \(\) \{\s*\"use strict\";\s*const W = (\{.*?\});\n", html).group(1)
        for bad in ("<", ">", "&", "\u2028"):
            self.assertNotIn(bad, block)
        values = page_values(html)                                               # parsed back: exactly the texts of the input
        self.assertEqual(values["notes"], d["notes"])
        self.assertEqual(values["kern"][0]["t"], "Diagnose (<!--<script>)")
        self.assertIn("rd.json (A <!--<script> -->, Datenstand 2026-04-01)", values["sources"])
        self.assertEqual(html.count("</script>"), html.count("<script"))
        self.assertEqual(len(re.findall(r"<script\b", html)), 4)
        head, body = html.split("\n", 1)                                         # the leading comment, then the page
        self.assertTrue(head.startswith("<!-- ") and head.endswith(" -->") and "--" not in head[4:-3], head)
        self.assertNotIn("<!--", body)
        self.assertNotIn("<img", html)
        self.assertIn("<h1>T &lt;!-- --&gt; &lt;/script&gt;&lt;img src=x&gt;</h1>", html)
        # the texts of the view are in the database, as they are
        self.assertEqual(db.execute("SELECT bezeichnung FROM dq_le ORDER BY spalte").fetchall(), [("Gesamt",), ("LE-A <!--<script>",), ("LE-B -->",)])
        self.assertEqual(json.loads(db.execute("SELECT hinweise FROM dq_quelle").fetchone()[0]), section["notes"])
        self.assertEqual(db.execute("SELECT COUNT(*) FROM dq_zeile WHERE auspraegung = '<!--<script></script>-->'").fetchone()[0], 1)
        self.assertEqual(db.execute("SELECT kurz FROM zeitraum").fetchone()[0], "A <!--<script> -->")
        # the function: any JSON value, parsed back, is the value
        for value in (hostile, {"<!--": ["</script>", "<script>", "-->", "]]>", "&amp;", "\u2028\u2029", "\\u003c", 'a"b\\']}, "<", 1.5, None):
            text = bd.script_json(value)
            self.assertEqual(json.loads(text), value)
            self.assertFalse(set("<>&\u2028\u2029") & set(text))

    def test_only_aggregates_of_the_section_are_embedded(self):
        section = quality()
        section["problems"] = [{"le": "LE-A", "case": "SECRET-CASE-2"}]
        section["rows"][0]["cases"] = ["SECRET-CASE-3"]
        section["rows"][0]["values"]["LE-A"]["cases"] = ["SECRET-CASE-4"]
        html, db = self.build("--mode", "rd", self.write("rd.json", matrix() | {"data_quality": section}))
        self.assertNotIn("SECRET", html)                                         # problems[] of the result (matrix()) and of the section
        self.assertNotIn("SECRET", self.all_text(db))
        self.assertEqual(self.cells(db), self.expected(quality()))

    def test_base_zero_is_kept_as_no_data(self):
        _, db = self.build("--mode", "rd", self.write("rd.json", matrix() | {"data_quality": quality()}))
        cells = self.cells(db)
        self.assertEqual(cells[f"{self.GENES}|Variante|Eingabe"]["LE-B"], (0, 0, None))   # base 0: no share, the page shows "keine Daten", not 0 %
        self.assertEqual(cells[f"{self.GENES}|Fall|Eingabe in mindestens einem Eintrag"]["LE-B"], (0, 0, None))
        self.assertEqual(cells[f"{self.EXTENT}|Fall|singleGenome"]["LE-B"], (0, 7, 0.0))  # a real 0 % stays 0 %
        self.assertEqual(cells[f"{self.BOARD}|Fall|Median"]["LE-B"], (None, 0, None))     # statistics without units: no value, n = 0
        self.assertEqual(db.execute("SELECT COUNT(*) FROM dq_wert WHERE nenner = 0 AND anteil_prozent IS NOT NULL").fetchone()[0], 0)
        template = bd.TEMPLATE.read_text(encoding="utf-8")
        self.assertIn('if (w.nenner === 0) return { art: "leer", text: "keine Daten"', template)

    def test_suppressed_cells_of_rd(self):
        # RD: in the lines that depend on the diagnosis codes an LE's count or base can be "<5"; kept as text, no number, no share
        code = "23.enum.case.diagnosisRd.noMatchingCodeExists#2|Fall|"
        for make in (lambda s: s, format_1):
            section = quality(suppressed=True)
            html, db = self.build("--mode", "rd", self.write("rd.json", matrix() | {"data_quality": make(section)}))
            self.assertEqual(db.execute("SELECT l.le, w.wert, w.wert_text, w.nenner, w.nenner_text, w.anteil_prozent FROM dq_wert w "
                                        "JOIN dq_zeile z USING (datenstand, zeitraum, nr) JOIN dq_le l USING (datenstand, zeitraum, spalte) "
                                        "WHERE z.schluessel = ? ORDER BY l.spalte", [code + "true"]).fetchall(),
                             [("Gesamt", 9, None, 12, None, 75.0), ("LE-A", None, "<5", 9, None, None), ("LE-B", None, "<5", None, "<5", None)])
            self.assertEqual(self.cells(db)[code + "false"]["LE-B"], (0, "<5", None))
            self.assertEqual(self.cells(db), self.expected(section))
            self.assertEqual(db.execute("SELECT schluessel FROM dq_zeile WHERE nach_diagnosecode = 1 ORDER BY nr").fetchall(), [(code + "true",), (code + "false",)])
            # oncology is never suppressed: refused, like a suppressed cell of the matrix
            with self.assertRaises(SystemExit):
                self.build("--mode", "onko", self.write("onko.json", onko_matrix() | {"data_quality": make(section)}))
        # a section without the key by_diagnosis_code (older): false
        older = format_1(quality())
        for r in older["rows"]:
            del r["by_diagnosis_code"]
        _, db = self.build("--mode", "rd", self.write("older.json", matrix() | {"data_quality": older}))
        self.assertEqual(db.execute("SELECT COUNT(*), SUM(nach_diagnosecode) FROM dq_zeile").fetchone(), (len(older["rows"]), 0))
        self.assertEqual(self.cells(db), self.expected(quality()))
        # anything else than a number, null or "<N" is refused, never shown or computed with
        for bad in ("n/a", "<script>", True, [1]):
            broken = quality()
            line(broken, self.EXTENT, "trioGenome")["values"]["LE-A"]["value"] = bad
            with self.assertRaises(SystemExit):
                self.build("--mode", "rd", self.write("broken.json", matrix() | {"data_quality": broken}))
        broken = quality()
        line(broken, self.EXTENT, "trioGenome")["values"]["LE-A"]["percent"] = "<5"
        with self.assertRaises(SystemExit):
            self.build("--mode", "rd", self.write("broken.json", matrix() | {"data_quality": broken}))

    def test_section_of_another_shape_is_refused(self):
        for bad in ([], "x", {"rows": {}}, {"rows": [], "entities": "LE-A"}):
            with self.assertRaises(SystemExit):
                self.build("--mode", "rd", self.write("rd.json", matrix() | {"data_quality": bad}))

    def test_only_cells_of_the_declared_les_and_texts_reach_the_page(self):
        # a section that was edited or extended: nothing of it is embedded, the build stops with the file and the reason
        def changed(change):
            section = quality()
            change(section)
            return section
        row = lambda s: next(r for r in s["rows"] if r["values"])
        bad = {
            "a cell under a name that is no LE": lambda s: row(s)["values"].update({"SECRET-CASE-17": {"value": 1, "base": 1, "percent": 100.0}}),
            "a note that is an object": lambda s: s["notes"].append({"case": "SECRET-CASE-42"}),
            "notes as one text": lambda s: s.update(notes="SECRET-CASE-43"),
            "a label that is an object": lambda s: s["labels"].update({"LE-A": {"case": "SECRET-CASE-44"}}),
            "a line that is no object": lambda s: s["rows"].append(None),
            "a cell that is a number": lambda s: row(s)["values"].update({"LE-A": 3}),
            "an entity twice": lambda s: s["entities"].append("LE-A"),
            "an entity that is no text": lambda s: s["entities"].append(7),
            "a note of a line that is an object": lambda s: row(s).update(note={"case": "SECRET-CASE-45"}),
            "an item that is an object": lambda s: row(s).update(item={"case": "SECRET-CASE-46"}),
            "a path that is an object": lambda s: row(s).update(fields=[{"case": "SECRET-CASE-47"}]),
            "a cell of Gesamt that isn't declared": lambda s: (s["entities"].remove("Gesamt"), s["labels"].pop("Gesamt", None)),
        }
        for what, change in bad.items():
            with self.assertRaises(SystemExit, msg=what) as e:
                self.build("--mode", "rd", self.write("rd.json", matrix() | {"data_quality": changed(change)}))
            self.assertIn("rd.json", str(e.exception), what)
            self.assertNotIn("SECRET", str(e.exception), what)
            self.assertFalse((self.dir / "dashboard.html").exists(), what)       # the page build() would have written

    def test_two_queries_under_one_id_are_refused(self):
        def collide(section, first, second):
            """All lines of the query `second` under the id of the query `first`"""
            for r in section["rows"]:
                if r["query_id"] == second:
                    r.update(query_id=first, key=f"{first}|{r['level']}|{r['item']}|2")
            return section
        section = quality()
        enum = next(r["query_id"] for r in section["rows"] if r["kind"] == "enum")
        fill = next(r["query_id"] for r in section["rows"] if r["kind"] == "fill")
        # the same sheet row, paths and kind, as two of the queries of row 23: only the name tells them apart
        twin = quality()
        copies = [dict(r, name=r["name"] + " (ohne Orpha-Code)", query_id=r["query_id"] + "#2",
                       key=f"{r['query_id']}#2|{r['level']}|{r['item']}") for r in twin["rows"] if r["query_id"] == enum]
        twin["rows"] += copies
        self.build("--mode", "rd", self.write("rd.json", matrix() | {"data_quality": twin}))       # two ids: fine
        for bad in (collide(section, enum, fill), collide(twin, enum, enum + "#2")):
            with self.assertRaises(SystemExit) as e:
                self.build("--mode", "rd", self.write("rd.json", matrix() | {"data_quality": bad}))
            self.assertIn(enum, str(e.exception))

    def test_the_page_script_guards_its_exports_and_graphics(self):
        """What only a browser can run (checked there, see the README): here that the code is in the page"""
        template = (Path(bd.__file__).parent / "template.html").read_text(encoding="utf-8")
        csv_text = template[template.index("function csvText("):][:900]
        # a text of a result is written so that a spreadsheet doesn't read it as a formula, and never ends its cell or line
        self.assertIn(r"/^[\t\r\n]|^\s*[=+\-@]/", csv_text)
        self.assertIn(r"/^[+\-]?\d+(?:[.,]\d+)?$/", csv_text)                   # but a number written as text stays that number
        self.assertIn(r'/[";\r\n\t]/', csv_text)
        # a suppressed cell is no number for the graphic of a distribution
        table = template[template.index("function dqVerteilungTabelle("):]
        self.assertIn("!dqUnt(w) && w.wert != null", table[:1500])
        self.assertIn('"; Skala " + dqZahl(min) + " bis " + dqZahl(max)', table[:6000])       # the scale the axis has, also below 0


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
