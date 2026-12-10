"""Tests of monthly_matrices.py: python3 -m unittest discover -s scripts/monthly_matrices"""

import json
import os
import random
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr
from datetime import date
from types import SimpleNamespace
from io import StringIO
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "rd_evaluation_matrix"))
sys.path.insert(0, os.path.join(HERE, "..", "dnpm_evaluation_matrix"))

import monthly_matrices as mm               # noqa: E402
import rd_evaluation_matrix as rd           # noqa: E402
import test_dnpm_evaluation_matrix as dnt   # noqa: E402  (synthetic oncology submissions)
import test_rd_evaluation_matrix as rdt     # noqa: E402  (synthetic Datenkranz submissions)


class PeriodTests(unittest.TestCase):

    def test_quarter_bounds_and_labels(self):
        self.assertEqual(mm.period_start(date(2025, 12, 31), mm.QUARTER), date(2025, 10, 1))
        self.assertEqual(mm.period_start(date(2025, 1, 1), mm.QUARTER), date(2025, 1, 1))
        self.assertEqual(mm.next_period(date(2025, 10, 1), mm.QUARTER), date(2026, 1, 1))     # year boundary
        self.assertEqual(mm.next_period(date(2025, 12, 1), mm.MONTH), date(2026, 1, 1))
        self.assertEqual(mm.label(date(2025, 10, 1), mm.QUARTER), "2025-Q4")
        self.assertEqual(mm.label(date(2026, 1, 1), mm.QUARTER), "2026-Q1")
        self.assertEqual(mm.label(date(2025, 10, 1), mm.MONTH), "2025-10")

    def test_period_arguments(self):
        self.assertEqual(mm.month("2025-Q4"), date(2025, 10, 1))
        self.assertEqual(mm.month("2025-07"), date(2025, 7, 1))
        for bad in ("2025-Q5", "2025-13", "2025"):
            with self.assertRaises(Exception):
                mm.month(bad)

    def test_periods_start_with_the_earliest_initial_submission(self):
        first, last = date(2025, 11, 15), date(2026, 2, 3)
        self.assertEqual(mm.periods(first, last, mm.QUARTER), [date(2025, 10, 1), date(2026, 1, 1)])
        # an earlier --from doesn't add empty leading quarters, a later one starts at its quarter
        self.assertEqual(mm.periods(first, last, mm.QUARTER, start=date(2024, 1, 1)), [date(2025, 10, 1), date(2026, 1, 1)])
        self.assertEqual(mm.periods(first, last, mm.QUARTER, start=date(2026, 2, 1)), [date(2026, 1, 1)])
        # --until is exclusive: the periods starting before it
        self.assertEqual(mm.periods(first, last, mm.QUARTER, end=date(2026, 1, 1)), [date(2025, 10, 1)])
        self.assertEqual(mm.periods(first, last, mm.MONTH),
                         [date(2025, 11, 1), date(2025, 12, 1), date(2026, 1, 1), date(2026, 2, 1)])
        self.assertEqual(mm.periods(None, None, mm.QUARTER), [])


class RunTests(unittest.TestCase):

    def run_mm(self, kind, entries, *args):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "export.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(entries, f)
        out = os.path.join(tmp.name, "out")
        self.err = StringIO()
        with redirect_stderr(self.err):
            mm.main([path, "--matrix", kind, "--reference-date", "2026-11-01", "--output-dir", out, *args])
        directory = os.path.join(out, kind)
        results = {}
        for name in sorted(os.listdir(directory)):
            if name.endswith(".json"):
                with open(os.path.join(directory, name), encoding="utf-8") as f:
                    results[name[:-len(".json")]] = json.load(f)
        return results, sorted(os.listdir(directory))

    def run_rd(self, dates, *args):
        entries = [{"case": f"c{i}", "submittedAt": f"{d}T10:00:00", "site": "LE-A",
                    "content": rdt.datenkranz(f"t{i}", submitted=d, gfk1="2024-01-10", plan_date="2024-02-10")}
                   for i, d in enumerate(dates)]
        return self.run_mm("rd", entries, *args)[0]

    def test_one_matrix_per_quarter_of_the_initial_submission_and_their_total(self):
        dates = ["2025-11-30", "2025-12-31", "2026-01-01", "2026-03-31", "2026-04-01"]
        results = self.run_rd(dates, "--min-cell", "1")
        self.assertEqual(list(results), ["rd_2025-Q4", "rd_2026-Q1", "rd_2026-Q2", "rd_gesamt"])   # nothing before 2025-Q4
        cases = {k: r["rows"][0]["values"]["Gesamt"]["value"] for k, r in results.items()}
        self.assertEqual(cases, {"rd_2025-Q4": 2, "rd_2026-Q1": 2, "rd_2026-Q2": 1, "rd_gesamt": 5})
        q4 = results["rd_2025-Q4"]
        self.assertEqual(q4["period"], "01.10.2025 - 31.12.2025")
        self.assertIn("Fälle mit Erstmeldung vom 2025-10-01 bis vor dem 2026-01-01.", q4["notes"])
        # the total covers exactly the quarters
        self.assertEqual(results["rd_gesamt"]["period"], "01.10.2025 - 30.06.2026")
        self.assertFalse(any("Gemeinsam unterdrückt" in n for n in results["rd_gesamt"]["notes"]))     # each on its own
        # the default scope codes: only the rows derived from the diagnosis codes are suppressed, the case counts and
        # the diagnosis status of the only LE are exact
        q4 = self.run_rd(dates)["rd_2025-Q4"]
        self.assertEqual(q4["suppress_scope"], "codes")
        self.assertNotIn("derivable", q4)
        self.assertEqual(rdt.get(q4, "Fälle", "Fallzahl gesamt (Episoden mit Erstmeldung)", "LE-A"), 2)
        self.assertEqual(rdt.get(q4, "Diagnosestatus (alle Fälle)", rd.DIAGNOSED, "LE-A"), 2)
        # (no --orphanet: no disease groups; the Orphacode rows are 0, so nothing is suppressed at all)
        hidden = {(r["section"], r["item"]) for r in q4["rows"] for v in r["values"].values() if "<5" in (v["value"], v["base"])}
        self.assertEqual({k for k in hidden if not rd.is_code_row(SimpleNamespace(section=k[0], item=k[1]))}, set())
        # the former scope is refused with a hint
        with self.assertRaises(SystemExit), redirect_stderr(StringIO()) as err:
            mm.main(["missing.json", "--suppress-scope", "diagnoses"])
        self.assertIn("replaced by 'codes'", err.getvalue())

    def test_oncology_periods_end_with_the_cutoff(self):
        # an initial submission after --cutoff is dropped by the evaluation, so it opens no period either
        entries = [{"case": c, "site": "LE-A", "submittedAt": f"{d}T10:00:00", "content": dnt.datenkranz(c, submitted=d)}
                   for c, d in (("a", "2026-03-10"), ("b", "2026-10-10"))]
        results, _ = self.run_mm("dnpm", entries, "--cutoff", "2026-06-30", "--reference-date", "2026-06-30")
        self.assertEqual(list(results), ["dnpm_2026-Q1", "dnpm_gesamt"])

    def test_rd_only_per_quarter_and_the_period_range(self):
        # RD (SE) matrices only per quarter: --period month is refused for rd and both, before anything is read
        for kind in ("rd", "both"):
            with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
                mm.main(["missing.json", "--matrix", kind, "--period", "month"])
        results = self.run_rd(["2025-11-30", "2025-12-31", "2026-01-01"], "--until", "2026-Q1", "--min-cell", "1")
        self.assertEqual(list(results), ["rd_2025-Q4", "rd_gesamt"])
        self.assertEqual(results["rd_gesamt"]["rows"][0]["values"]["Gesamt"]["value"], 2)
        results = self.run_rd(["2025-11-30", "2026-05-01"], "--from", "2026-Q1")
        self.assertEqual(list(results), ["rd_2026-Q1", "rd_2026-Q2", "rd_gesamt"])     # an empty quarter within is written
        with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
            mm.main(["missing.json", "--suppress-scope", "all"])        # removed (27.11.2026)
        # a single case: its case count is exact, only its code rows are suppressed
        self.assertEqual(self.run_rd(["2026-05-01"])["rd_2026-Q2"]["rows"][0]["values"]["Gesamt"]["value"], 1)

    def test_follow_up_rows_and_interval(self):
        prefix = "Stand am Stichtag (Intervall "
        for args, months in (((), 12), (("--follow-up-months", "6"), 6)):
            result = self.run_rd(["2025-11-30"], *args)["rd_2025-Q4"]
            items = [r["item"] for r in result["rows"] if r["section"] == "Follow-up (Fälle mit GFK2)"]
            self.assertIn(f"{prefix}{months} Monate): fällig, überfällig (kein Follow-up im Intervall vor dem Stichtag)", items)

    def oncology(self, n=3, *args):
        entries = [{"case": f"c{i}", "submittedAt": f"2025-1{i % 2 + 1}-03T10:00:00", "site": ["LE-A", "LE-B"][i % 3 == 0],
                    "content": dnt.datenkranz(f"t{i}", submitted=f"2025-1{i % 2 + 1}-03",
                                              gender="male" if i == 0 else "female")} for i in range(n)]
        return self.run_mm("dnpm", entries, *args)

    def test_the_oncology_matrices_are_not_suppressed_and_have_a_total(self):
        results, _ = self.oncology(3)
        self.assertEqual(list(results), ["dnpm_2025-Q4", "dnpm_gesamt"])
        result = results["dnpm_2025-Q4"]
        self.assertEqual(result["rows"][0]["values"]["Gesamt"]["value"], 3)
        self.assertEqual(result["rows"][0]["values"]["LE-B"]["value"], 1)
        self.assertFalse({"min_cell", "suppress_scope", "suppressed"} & set(result))
        values = [v[f] for r in result["rows"] for v in r["values"].values() for f in ("value", "base")]
        self.assertFalse([v for v in values if isinstance(v, str)])
        self.assertTrue(any(r["section"].startswith("Follow-up nach SOP-Intervall") for r in result["rows"]))
        # the total has the time series by the same periods
        self.assertEqual(results["dnpm_gesamt"]["time_series"]["periods"], ["2025-Q4"])
        results, _ = self.oncology(3, "--period", "month")
        self.assertEqual(list(results), ["dnpm_2025-11", "dnpm_2025-12", "dnpm_gesamt"])
        self.assertEqual(results["dnpm_gesamt"]["time_series"]["periods"], ["2025-11", "2025-12"])

    def test_the_oncology_cross_tables_of_entity_and_sequencing_per_quarter(self):
        results, _ = self.oncology(3)
        lung = "Lunge (C33-C34)"
        for name, result in results.items():
            values = {(r["section"], r["item"]): r["values"] for r in result["rows"]}
            wgs = values[(dnt.BY_LIBRARY, f"{lung}: WGS")]
            self.assertEqual((wgs["Gesamt"]["value"], wgs["Gesamt"]["base"], wgs["LE-B"]["value"]), (3, 3, 1), name)
            germline = values[(dnt.GERMLINE, f"{lung}: WGS oder lrWGS, Keimbahnvariante berichtet (genomicSource germline)")]
            self.assertEqual((germline["Gesamt"]["value"], germline["Gesamt"]["base"]), (0, 3), name)
        self.assertEqual(dnt.series(results["dnpm_gesamt"], dnt.GERMLINE, f"{lung}: WGS oder lrWGS", "2025-Q4"), 3)

    def test_the_option_rueckfragen_per_le_is_accepted_and_has_no_effect(self):
        entries = [{"case": "c0", "submittedAt": "2025-11-03T10:00:00", "site": "LE-A",      # GFK1 after the submission
                    "content": rdt.datenkranz("t0", submitted="2025-11-03", gfk1="2025-11-10", plan_date="2025-11-11")}]
        runs = []
        for args in ((), ("--rueckfragen-per-le",)):
            results, files = self.run_mm("rd", entries, "--min-cell", "1", *args)
            runs.append((results, files))
            self.assertEqual("has no effect any more" in self.err.getvalue(), bool(args))
            self.assertFalse([f for f in files if "rueckfragen" in f or "faelle" in f])
            self.assertNotIn("problems", results["rd_2025-Q4"])
            self.assertEqual(rdt.problems(results["rd_2025-Q4"], rd.P_GFK1_AFTER_SUBMISSION, "LE-A"), 1)
        self.assertEqual(runs[0][1], runs[1][1])
        self.assertEqual(runs[0][0]["rd_gesamt"]["rows"], runs[1][0]["rd_gesamt"]["rows"])
        _, files = self.oncology(3, "--rueckfragen-per-le")
        self.assertFalse([f for f in files if "rueckfragen" in f or "faelle" in f])

    @staticmethod
    def secret_export(path):
        """RD and oncology cases failing plausibility checks, with distinctive patient and episode ids and TANs, at LE-A
        and LE-B (rdt.secret_export, and oncology: GFK2 after the submission, an episode without initial)"""
        rdt.secret_export(path)
        with open(path, encoding="utf-8") as f:
            export = json.load(f)
        for i, site, content in [("M0", "LE-A", dnt.datenkranz("TAN-SECRET-M0", mtb="2025-04-01")),
                                 ("M1", "LE-A", dnt.datenkranz("TAN-SECRET-M1", type_="followup")),
                                 ("BM0", "LE-B", dnt.datenkranz("TAN-SECRET-BM0", mtb="2025-04-01"))]:
            export["tables"][0]["rows"].append(
                {"site": site, "useCase": "MTB", "patient": f"PATIENT-SECRET-{i}", "episodeOfCare": f"EPISODE-SECRET-{i}",
                 "tan": f"TAN-SECRET-{i}", "submittedAt": "2025-03-01T10:00:00", "content": content})
        with open(path, "w", encoding="utf-8") as f:
            json.dump(export, f)

    def test_no_output_has_a_case_identifier(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, out = os.path.join(tmp, "export.json"), os.path.join(tmp, "out")
            self.secret_export(path)
            with redirect_stderr(StringIO()):
                mm.main([path, "--reference-date", "2026-11-01", "--output-dir", out, "--xlsx", "--rueckfragen-per-le"])
            self.assertEqual(sorted(os.listdir(os.path.join(out, "rd"))),
                             ["rd_2025-Q1.csv", "rd_2025-Q1.json", "rd_2025-Q1.xlsx", "rd_gesamt.csv", "rd_gesamt.json", "rd_gesamt.xlsx"])
            self.assertEqual(rdt.identifiers_in(out, rdt.SECRETS), [])
            with open(os.path.join(out, "dnpm", "dnpm_gesamt.json"), encoding="utf-8") as f:
                self.assertEqual(dnt.problems(json.load(f), dnt.dm.P_WITHOUT_INITIAL), 1)

    def test_case_files_per_le_and_period_only_with_the_option(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "export.json")
            self.secret_export(path)
            err = StringIO()
            for name, args in (("plain", ()), ("out", ("--export-case-ids-with-issues",))):
                with redirect_stderr(err):
                    mm.main([path, "--reference-date", "2026-11-01", "--output-dir", os.path.join(tmp, name), "--xlsx", *args])
            for kind in ("rd", "dnpm"):
                plain, out = os.path.join(tmp, "plain", kind), os.path.join(tmp, "out", kind)
                outputs = sorted(os.listdir(plain))
                case_files = sorted(set(os.listdir(out)) - set(outputs))
                self.assertEqual(case_files, [f"{kind}_{p}_faelle_mit_auffaelligkeiten_{le}.csv"
                                              for p in ("2025-Q1", "gesamt") for le in ("LE-A", "LE-B")])
                dnt.same_files(self, plain, out, outputs)          # the results are the same, without identifiers
                self.assertEqual(rdt.identifiers_in(out, rdt.SECRETS, skip=case_files), [])
                for f in case_files:
                    lines = dnt.case_file(os.path.join(out, f))
                    le = f[-len("LE-A.csv"):-len(".csv")]
                    self.assertTrue(lines and all(line["LE"].startswith(le) for line in lines), f)
                    found = [line["Fall"] + line["Einreichung (tanC)"] for line in lines]
                    self.assertTrue(all(("SECRET-B" in x) == (le == "LE-B") for x in found), (f, found))
            self.assertIn("do not pass it on to anyone else", err.getvalue())


    # every result of the run has the section data_quality of its period and, with --xlsx, its workbook

    def with_initial(self, result, entity="Gesamt"):
        return next(r for r in result["data_quality"]["rows"] if r["sheet_row"] == 4 and r["item"].startswith("mit Erstmeldung")
                    )["values"][entity]["value"]

    def test_the_section_of_each_period_and_use_case(self):
        results = self.run_rd(["2025-11-30", "2025-12-31", "2026-01-01", "2026-03-31", "2026-04-01"], "--min-cell", "1")
        self.assertEqual({k: self.with_initial(r) for k, r in results.items()},
                         {"rd_2025-Q4": 2, "rd_2026-Q1": 2, "rd_2026-Q2": 1, "rd_gesamt": 5})
        for result in results.values():
            self.assertEqual(self.with_initial(result), result["rows"][0]["values"]["Gesamt"]["value"])
            self.assertEqual({r["section"] for r in result["data_quality"]["rows"]}, {"Metadaten", "RD Case"})
        results, _ = self.oncology(3, "--period", "month")
        self.assertEqual({k: self.with_initial(r) for k, r in results.items()}, {"dnpm_2025-11": 2, "dnpm_2025-12": 1, "dnpm_gesamt": 3})
        self.assertEqual(self.with_initial(results["dnpm_gesamt"], "LE-B"), 1)
        self.assertEqual({r["section"] for r in results["dnpm_gesamt"]["data_quality"]["rows"]}, {"Metadaten", "Oncology"})

    def test_workbooks_only_with_xlsx_and_without_case_keys(self):
        entries = [{"case": "secret-case", "submittedAt": "2025-11-03T10:00:00", "site": "LE-A",
                    "content": rdt.datenkranz("SECRET-TAN", submitted="2025-11-03", gfk1="2025-11-10", plan_date="2025-11-11")}]
        _, files = self.run_mm("rd", entries)
        self.assertFalse([f for f in files if f.endswith(".xlsx")])
        for args in (("--xlsx",), ("--xlsx", "--rueckfragen-per-le")):
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            path = os.path.join(tmp.name, "export.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(entries + [{"case": "secret-case-2", "submittedAt": "2025-11-03T10:00:00", "site": "LE-A",
                                      "content": dnt.datenkranz("SECRET-TAN-2", submitted="2025-11-03", mtb="2026-04-01")}], f)
            out = os.path.join(tmp.name, "out")
            with redirect_stderr(StringIO()):
                mm.main([path, "--reference-date", "2026-11-01", "--output-dir", out, *args])
            for kind in ("rd", "dnpm"):
                books = sorted(f for f in os.listdir(os.path.join(out, kind)) if f.endswith(".xlsx"))
                self.assertEqual(books, [f"{kind}_2025-Q4.xlsx", f"{kind}_gesamt.xlsx"])
                for book in books:
                    with zipfile.ZipFile(os.path.join(out, kind, book)) as z:
                        xml = "".join(z.read(n).decode("utf-8") for n in z.namelist())
                    self.assertNotIn("secret-case", xml)
                    self.assertNotIn("SECRET-TAN", xml)
                    self.assertIn('<sheet name="Datenqualität"', xml)
            # a rerun into the same directory needs --replace, which also removes the workbooks
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                mm.main([path, "--reference-date", "2026-11-01", "--output-dir", out])
            with redirect_stderr(StringIO()):
                mm.main([path, "--reference-date", "2026-11-01", "--output-dir", out, "--replace"])
            self.assertFalse([f for f in os.listdir(os.path.join(out, "rd")) if f.endswith(".xlsx")])


def spread(rows, seed):
    """The synthetic RD submissions of test_rd_evaluation_matrix, their initial submissions spread over five quarters"""
    rnd = random.Random(seed)
    out = []
    for r in rows:
        d = f"{rnd.choice(['2025-11', '2025-12', '2026-02', '2026-05', '2026-08', '2026-11'])}-0{rnd.randint(1, 9)}"
        content = json.loads(json.dumps(r.content))
        content["metaData"]["submission"]["date"] = d
        out.append(rd.SubmissionRow(r.case, f"{d}T10:00:00", content, r.site, r.reason))
    return out


def joint(rows, min_cell=5, scope=rd.SUPPRESS_CODES):
    """The total and the quarterly RD matrices of one run"""
    starts = [date(2025, 10, 1), date(2026, 1, 1), date(2026, 4, 1), date(2026, 7, 1), date(2026, 10, 1)]
    ranges = [(s, mm.next_period(s, mm.QUARTER)) for s in starts]
    return rd.run_joint(rows, [], rdt.HEADS, ranges, date(2026, 11, 24), min_cell, suppress_scope=scope,
                        start=ranges[0][0], end=ranges[-1][1])


class OutputTests(unittest.TestCase):
    """Reruns into the same directory, colliding LE file names, an initial submission without date"""

    def entries(self, dates, site="LE-A"):
        return [{"case": f"c{site}{i}", "submittedAt": f"{d}T10:00:00", "site": site,
                 "content": rdt.datenkranz(f"t{i}", submitted=d, gfk1="2025-11-10", plan_date="2025-11-11")}
                for i, d in enumerate(dates)]

    def main(self, tmp, entries, *args):
        path = os.path.join(tmp, "export.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(entries, f)
        with redirect_stderr(StringIO()):
            mm.main([path, "--matrix", "rd", "--reference-date", "2026-11-01", "--output-dir", os.path.join(tmp, "out"), *args])
        return sorted(os.listdir(os.path.join(tmp, "out", "rd")))

    def test_a_second_run_into_the_same_directory_is_refused_or_replaces_all(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = self.main(tmp, self.entries(["2025-11-03", "2026-02-03"]), "--export-case-ids-with-issues")
            self.assertIn("rd_2025-Q4.json", files)
            self.assertIn("rd_2026-Q1_faelle_mit_auffaelligkeiten_LE-A.csv", files)
            # the case list of a version before 12/2026
            open(os.path.join(tmp, "out", "rd", "rd_2025-Q4_rueckfragen_LE-A.csv"), "w").close()
            with self.assertRaises(SystemExit):
                self.main(tmp, self.entries(["2026-02-03"]))
            files = self.main(tmp, self.entries(["2026-02-03"]), "--replace")
            self.assertFalse([f for f in files if "2025-Q4" in f or "rueckfragen" in f or "faelle" in f], files)

    def test_an_initial_submission_without_date_doesnt_abort_the_run(self):
        entries = self.entries(["2025-11-03", "2026-02-03", "2026-02-04"])
        del entries[2]["content"]["metaData"]["submission"]["date"]
        with tempfile.TemporaryDirectory() as tmp:
            files = self.main(tmp, entries, "--min-cell", "1")
            self.assertIn("rd_gesamt.json", files)
            with open(os.path.join(tmp, "out", "rd", "rd_gesamt.json"), encoding="utf-8") as f:
                result = json.load(f)
        self.assertEqual(rdt.get(result, "Fälle", "Fallzahl gesamt (Episoden mit Erstmeldung)"), 2)
        # undated, it belongs to no period and so to a run without --from/--until only (02.12.2026), not to the
        # total of the periods
        self.assertEqual(rdt.get(result, "Fälle", "Episoden ohne Erstmeldung (nicht in den Fällen)"), 0)


class WriteTests(unittest.TestCase):
    """Each RD file of a run suppressed on its own (primary only), written without blocking"""

    def test_each_file_primary_only_on_random_sets(self):
        check = rdt.PrimarySuppressionTests("test_gesamt_and_the_status_rows_exact")
        hidden = 0
        for seed in range(4):
            rows = spread(rdt.varied(seed), seed)
            total, parts = joint(rows)
            full_total, full_parts = joint(rows, min_cell=1)
            for full, result in zip([full_total] + full_parts, [total] + parts):
                with self.subTest(seed=seed, period=result["period"]):
                    hidden += check.check(full, result)
                    self.assertNotIn("derivable", result)
        self.assertGreater(hidden, 0)

    def test_the_command_line_writes_every_file(self):
        entries = [{"case": r.case, "submittedAt": r.submitted_at, "content": r.content, "site": r.site}
                   for r in self.quarters([(3, 3, 1, 0), (3, 3, 0, 0), (0, 0, 3, 3), (0, 0, 3, 3)])]
        with tempfile.TemporaryDirectory() as tmp:
            path, out = os.path.join(tmp, "export.json"), os.path.join(tmp, "out")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(entries, f)
            with redirect_stderr(StringIO()):
                mm.main([path, "--reference-date", "2026-12-31", "--output-dir", out, "--rueckfragen-per-le", "--min-cell", "5"])
            names = sorted(os.listdir(os.path.join(out, "rd")))
            self.assertEqual([n for n in names if n.endswith(".json")],
                             ["rd_2026-Q1.json", "rd_2026-Q2.json", "rd_2026-Q3.json", "rd_2026-Q4.json", "rd_gesamt.json"])
            self.assertTrue(os.path.exists(os.path.join(out, "dnpm")))
            with open(os.path.join(out, "rd", "rd_2026-Q1.json"), encoding="utf-8") as f:
                result = json.load(f)
            self.assertEqual(result["suppressed"]["complementary"], 0)
            self.assertTrue(any("keine Sekundärunterdrückung" in n for n in result["notes"]))

    @staticmethod
    def quarters(counts, assessment="confirmedGeneticDiagnosis"):
        rows = []
        for qi, cs in enumerate(counts):
            for le, n in zip("ABCD", cs):
                for i in range(n):
                    d = f"2026-{3 * qi + 2:02d}-05"
                    rows.append(rd.SubmissionRow(f"{le}{qi}{i}", f"{d}T10:00:00",
                                                 rdt.datenkranz(f"{le}{qi}{i}", submitted=d, assessment=assessment), le, None))
        return rows

    def test_a_failed_write_removes_the_files_of_the_run(self):
        entries = [{"case": r.case, "submittedAt": r.submitted_at, "content": r.content, "site": r.site}
                   for r in self.quarters([(3, 3, 1, 0), (3, 3, 0, 0)])]
        original = rd.write_outputs
        calls = []

        def failing(*a, **k):
            calls.append(1)
            if len(calls) == 2:
                raise OSError("disk full")
            return original(*a, **k)
        with tempfile.TemporaryDirectory() as tmp:
            path, out = os.path.join(tmp, "export.json"), os.path.join(tmp, "out")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(entries, f)
            with mock.patch.object(rd, "write_outputs", failing), self.assertRaises(OSError), redirect_stderr(StringIO()):
                mm.main([path, "--matrix", "rd", "--reference-date", "2026-12-31", "--output-dir", out])
            self.assertEqual(os.listdir(out), [])         # nothing of the run, not even its folders or staging directory


class RunJointTests(unittest.TestCase):

    def test_the_total_must_cover_exactly_the_periods(self):
        ranges = [(date(2026, 1, 1), date(2026, 4, 1)), (date(2026, 4, 1), date(2026, 7, 1))]
        for kwargs in ({"start": date(2025, 1, 1)}, {"end": date(2027, 1, 1)}):
            with self.assertRaises(ValueError):
                rd.run_joint([], [], rdt.HEADS, ranges, date(2026, 12, 31), **kwargs)
        with self.assertRaises(ValueError):
            rd.run_joint([], [], rdt.HEADS, [ranges[1], ranges[0]], date(2026, 12, 31))


class StreamingInputTests(unittest.TestCase):
    """The export read as a stream (RD only its own rows, oncology in passes per result): the same matrices as the
    export parsed at once, and never parsed as a whole (an export of all use cases may be larger than the memory)"""

    @staticmethod
    def export(path, columns_first=True):
        onco = dnt.random_submissions(11, n=120)
        rare = rdt.synthetic(5)
        columns = ["site", "useCase", "patient", "episodeOfCare", "tan", "submittedAt", "content", "reasonResearchConsentMissing"]
        data = [{"site": r.site, "useCase": use, "patient": r.case, "episodeOfCare": "e", "tan": f"t{i}",
                 "submittedAt": r.submitted_at, "content": r.content, "reasonResearchConsentMissing": None}
                for i, (use, r) in enumerate([("MTB", r) for r in onco] + [("RD", r) for r in rare])]
        random.Random(3).shuffle(data)
        failures = [{"site": "LE-A", "useCase": use, "patient": f"f{use}", "episodeOfCare": "e", "tan": f"tf{use}",
                     "submittedAt": "2025-05-01T10:00:00", "error": "kaputt"} for use in ("MTB", "RD", "GRZ")]
        table = {"name": "datenkranz", "columns": columns, "rows": data}
        if not columns_first:       # a reserialized export: columns after the rows, rows without the empty reason
            for r in data:
                del r["reasonResearchConsentMissing"]
            table = {"name": "datenkranz", "rows": data, "columns": columns}
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"statistic": "export-datenkranz", "tables": [table, {"name": "failures", "rows": failures}],
                       "notes": ["ü", 1.5e3]}, f)
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    @staticmethod
    def parsed_dates(rows, cutoff=None):
        """the oncology periods as before the streaming input: build_cases over all rows in memory"""
        if cutoff:
            rows = [r for r in rows if not (mm.dnpm.submission_date(r) and mm.dnpm.submission_date(r) > cutoff)]
        cases, *_ = mm.dnpm.build_cases(rows)
        return sorted(d for d in (mm.dnpm.submission_date(mm.dnpm.initial_submission(c)) for c in cases) if d)

    def test_the_same_as_parsed_at_once(self):
        for columns_first in (True, False):
            with tempfile.TemporaryDirectory() as tmp, redirect_stderr(StringIO()):
                path = os.path.join(tmp, "export.json")
                data = self.export(path, columns_first)
                self.assertEqual(mm.rd_input(path), rd.submissions_from(data, path))
                rows, failures = mm.dnpm.submissions_from(data, path)
                for cutoff in (None, date(2025, 8, 15)):
                    self.assertEqual(sorted(mm.dnpm_initial_dates(mm.dnpm.InputFile(path), cutoff)), self.parsed_dates(rows, cutoff))
                    args = SimpleNamespace(period=mm.QUARTER, start=None, end=None, cutoff=cutoff, reference_date=cutoff or date(2025, 12, 31),
                                           min_medical_days=14, export_case_ids_with_issues=False)
                    streamed = mm.dnpm_results(mm.dnpm.InputFile(path), args)
                    self.assertGreater(len(streamed), 2)
                    for name, result, _ in streamed:
                        start, end = (None, None) if name == mm.TOTAL_LABEL else (mm.month(name), mm.next_period(mm.month(name), mm.QUARTER))
                        if name == mm.TOTAL_LABEL:
                            start, end = mm.month(streamed[1][0]), mm.next_period(mm.month(streamed[-1][0]), mm.QUARTER)
                        parsed = mm.dnpm.run(rows, failures, start, end, args.reference_date, 14, mm.dnpm.QUARTER, cutoff)
                        self.assertEqual(json.dumps(result, sort_keys=True, default=str), json.dumps(parsed, sort_keys=True, default=str), name)

    def test_the_export_is_never_parsed_as_a_whole(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, out = os.path.join(tmp, "export.json"), os.path.join(tmp, "out")
            self.export(path)
            with mock.patch("json.load", side_effect=AssertionError("export parsed as a whole")), redirect_stderr(StringIO()):
                mm.main([path, "--reference-date", "2025-12-31", "--output-dir", out])
            self.assertTrue(os.listdir(os.path.join(out, "rd")) and os.listdir(os.path.join(out, "dnpm")))


if __name__ == "__main__":
    unittest.main()
