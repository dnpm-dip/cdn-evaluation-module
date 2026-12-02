"""Tests of the fixes after the reviews of 02.12.2026 (RD matrix, time series, template), synthetic data only:
python3 -m unittest discover -s scripts/rd_evaluation_matrix"""

import contextlib
import csv
import io
import json
import os
import tempfile
import unittest
from unittest import mock

import rd_evaluation_matrix as rdm
import rd_time_series as ts
from datetime import date

from test_rd_evaluation_matrix import HEADS, MDAT_RESEARCH_USE, REFERENCE, datenkranz, get, row


def export(rows, failures=()):
    """An export-datenkranz result"""
    return {"tables": [{"name": "datenkranz", "rows": list(rows)}, {"name": "failures", "rows": list(failures)}]}


def export_row(content, patient="p1", episode="e1", site=None, submitted_at=None):
    return {"useCase": "RD", "site": site, "patient": patient, "episodeOfCare": episode, "content": content,
            "submittedAt": submitted_at or content["metaData"]["submission"]["date"] + "T10:00:00"}


def evaluate(rows, failures=(), start=None, end=None, min_cell=1):
    issues = []
    result = rdm.run(rows, list(failures), HEADS, start, end, REFERENCE, min_cell=min_cell, issues=issues)
    return result, issues


def cells(path, delimiter=";"):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return [c for line in csv.reader(f, delimiter=delimiter) for c in line]


def quiet(function, *args):
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        return function(*args)


def hidden_cells(result):
    """The cells of a result (matrix and data quality) with a suppressed value or base ("<N")"""
    rows = result["rows"] + (result.get("data_quality") or {}).get("rows", [])
    return [(r["key"], e) for r in rows for e, v in (r.get("values") or {}).items()
            if any(isinstance(v.get(k), str) and v[k].startswith("<") for k in ("value", "base"))]


CASES = ("Fälle", "Fallzahl gesamt (Episoden mit Erstmeldung)")


class PrivacyTests(unittest.TestCase):

    def test_the_episode_key_has_the_resolved_le(self):
        # no site: the same patient and episode ids at two submitters are two episodes; LE-B's issue never goes to LE-A
        a = datenkranz("TAN-A", submitter="LE-A")
        b = datenkranz("TAN-B", submitter="LE-B", submitted="2025-03-02")
        b2 = datenkranz("TAN-B2", type_="correction", submitter="LE-B", submitted="2025-03-05", library="panel")
        rows, failures = rdm.submissions_from(export([export_row(a), export_row(b), export_row(b2)]))
        result, issues = evaluate(rows, failures)
        self.assertEqual(get(result, *CASES), 2)
        self.assertEqual([(p["le"], p["tan"]) for p in issues if p["problem"] == rdm.P_NO_GENOME], [("LE-B", "TAN-B2")])

    def test_no_case_file_for_an_unresolved_le(self):
        c = datenkranz("TAN-NOBODY", library="panel")
        del c["metaData"]["submission"]["submitterId"]
        result, issues = evaluate([row("1", c)])
        self.assertIn("?", {p["le"] for p in issues})      # rdm.UNKNOWN_LE
        with tempfile.TemporaryDirectory() as tmp:
            written = rdm.write_outputs(os.path.join(tmp, "out"), result, issues=issues)
            self.assertEqual([p for p in written if rdm.CASE_FILE in p], [])
            self.assertEqual(sorted(os.listdir(tmp)), ["out.csv", "out.json"])

    def test_texts_of_the_export_are_no_formulas(self):
        c = datenkranz("=HYPERLINK(1)", submitter="=1+1", library="panel")
        failure = rdm.Failure("@LE", "+key", "-TAN", "=2+2")
        rows = [rdm.SubmissionRow("=case", "2025-03-01T10:00:00", c)]
        result, issues = evaluate(rows, [failure])
        with tempfile.TemporaryDirectory() as tmp:
            written = rdm.write_outputs(os.path.join(tmp, "out"), result, issues=issues)
            for path in written:
                found = [x for x in cells(path) if x[:1] in ("=", "+", "@") or x.startswith("-T")]
                self.assertEqual(found, [], path)
            self.assertIn("'=1+1", cells(os.path.join(tmp, "out.csv")))
            series = ts.run(rows, [], None, None, REFERENCE)
            ts.write_csv(os.path.join(tmp, "ts.csv"), series)
            self.assertNotIn("=1+1", cells(os.path.join(tmp, "ts.csv")))
            self.assertIn("'=1+1", cells(os.path.join(tmp, "ts.csv")))

    def test_the_template_writes_texts_as_texts(self):
        try:
            import fill_template
        except ImportError:
            self.skipTest("openpyxl not installed")
        import openpyxl
        result, _ = evaluate([row("1", datenkranz("T1", submitter="=1+1"))])
        with tempfile.TemporaryDirectory() as tmp:
            template, out = os.path.join(tmp, "t.xlsx"), os.path.join(tmp, "o.xlsx")
            path = os.path.join(tmp, "r.json")
            rdm.write_json(path, result)
            quiet(fill_template.main, [path, template, "--new-template"])
            quiet(fill_template.main, [path, template, "--output", out])
            ws = openpyxl.load_workbook(out)[fill_template.COUNTS]
            header = [ws.cell(fill_template.HEADER_ROW, col) for col in range(1, ws.max_column + 1)]
            label = next(cell for cell in header if str(cell.value).startswith("=1+1"))
            self.assertEqual(label.data_type, "s")

    def test_no_abbreviated_options(self):
        # "--export" must not switch on --export-case-ids-with-issues (nor any other abbreviation an option)
        mains = [(rdm.main, ["missing.json", "--export"]), (ts.main, ["missing.json", "--per", "month"])]
        try:
            import fill_template
            mains.append((fill_template.main, ["missing.json", "t.xlsx", "--new"]))
            import plot_time_series
            mains.append((plot_time_series.main, ["missing.csv", "--out", "x"]))
        except ImportError:     # openpyxl, matplotlib
            pass
        for main, args in mains:
            with self.assertRaises(SystemExit) as caught:
                quiet(main, args)
            self.assertEqual(caught.exception.code, 2, main.__module__)

    def test_refuses_case_files_of_an_earlier_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, out = os.path.join(tmp, "in.json"), os.path.join(tmp, "out")
            with open(source, "w", encoding="utf-8") as f:
                json.dump([{"case": "1", "submittedAt": "2025-03-01T10:00:00", "content": datenkranz("T1")}], f)
            for leftover in ("out_faelle_mit_auffaelligkeiten_LE-A.csv", "out_rueckfragen.csv", "out_rueckfragen_LE-A.csv"):
                open(os.path.join(tmp, leftover), "w").close()
                with self.assertRaises(SystemExit):
                    quiet(rdm.main, [source, "--output", out])
                self.assertFalse(os.path.exists(out + ".json"))
                os.remove(os.path.join(tmp, leftover))
            quiet(rdm.main, [source, "--output", out])
            self.assertTrue(os.path.exists(out + ".json"))


def consent(*provisions):
    """A FHIR Consent with research provisions (type, start, end)"""
    return {"resourceType": "Consent", "provision": {"type": "deny", "provision": [
        {"type": kind, "period": {"start": start, **({"end": end} if end else {})},
         "code": [{"coding": [{"code": MDAT_RESEARCH_USE}]}]} for kind, start, end in provisions]}}


LOSSES = ("Fälle", "Episoden ohne Erstmeldung (nicht in den Fällen)")
FAILED = ("Fälle", "Einreichungen nicht konvertierbar (nicht in den Fällen)")
STALE = ("Fälle", "davon Episode mit älterem Stand ausgewertet (eine spätere Einreichung nicht konvertierbar)")


class CountingTests(unittest.TestCase):

    def test_losses_belong_to_the_period_of_their_date(self):
        rows = [row(f"a{i}", datenkranz(f"A{i}", submitted="2025-11-10")) for i in range(3)]
        rows += [row(f"b{i}", datenkranz(f"B{i}", submitted="2026-02-10")) for i in range(3)]
        rows.append(row("x", datenkranz("X", type_="correction", submitted="2026-02-20")))     # no initial
        failures = [rdm.Failure(None, "f1", "TF1", "conversion failed", "2026-02-21T10:00:00"),
                    rdm.Failure(None, "f2", "TF2", "conversion failed", "")]                    # undated
        q4 = evaluate(rows, failures, date(2025, 10, 1), date(2026, 1, 1))[0]
        q1 = evaluate(rows, failures, date(2026, 1, 1), date(2026, 4, 1))[0]
        whole = evaluate(rows, failures)[0]
        self.assertEqual([get(r, *LOSSES) for r in (q4, q1, whole)], [0, 1, 1])
        self.assertEqual([get(r, *FAILED) for r in (q4, q1, whole)], [0, 1, 2])

    def test_a_failure_before_the_latest_state_is_not_stale(self):
        rows = [row("a", datenkranz("A1"), "2025-03-01T10:00:00")]
        earlier = rdm.Failure(None, rows[0].case, "T0", "conversion failed", "2025-02-01T10:00:00")
        later = rdm.Failure(None, rows[0].case, "T2", "conversion failed", "2025-04-01T10:00:00")
        self.assertEqual(get(evaluate(rows, [earlier])[0], *STALE), 0)
        self.assertEqual(get(evaluate(rows, [earlier, later])[0], *STALE), 1)

    def test_the_time_series_reads_the_dip_reason_of_a_list_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, out = os.path.join(tmp, "list.json"), os.path.join(tmp, "ts")
            with open(path, "w", encoding="utf-8") as f:
                json.dump([{"case": 42, "submittedAt": "2025-03-01T10:00:00", "content": datenkranz("T1"),
                            "reasonResearchConsentMissing": "patient-inability"}], f)
            quiet(ts.main, [path, "--output", out])
            with open(out + ".json", encoding="utf-8") as f:
                series = json.load(f)
        values = {r["item"]: r["value"] for r in series["rows"] if r["le"] == rdm.TOTAL and r["period"] == ts.WHOLE}
        self.assertEqual(values[f"{ts.CONSENT_MISSING_DIP}: Patient nicht einwilligungsfähig"], 1)
        self.assertEqual(values[f"{ts.CONSENT_MISSING_DIP}: {ts.DIP_NONE}"], 0)

    def test_the_time_series_has_the_populations_of_the_matrix(self):
        rows = [row("a", datenkranz("A", include=False, library="none", plan_date=None, assessment="noGeneticDiagnosis")),
                row("b", datenkranz("B")), row("c", datenkranz("C", assessment="noGeneticDiagnosis", plan_date=None))]
        matrix = evaluate(rows)[0]
        series = ts.run(rows, [], None, None, REFERENCE, 1)
        for section, block in (("Diagnosestatus (alle Fälle)", ts.B_STATUS), ("Diagnoserate (abgeschlossene Fälle)", ts.B_RATE)):
            for r in [r for r in matrix["rows"] if r["section"] == section and "partiell" not in r["item"]]:
                line = next(x for x in series["rows"] if x["block"] == block and x["item"] == r["item"]
                            and x["le"] == rdm.TOTAL and x["period"] == ts.WHOLE)
                self.assertEqual((line["value"], line["base"]), (r["values"][rdm.TOTAL]["value"], r["values"][rdm.TOTAL]["base"]),
                                 (section, r["item"]))

    def test_an_unknown_library_type_is_not_sequenced(self):
        result = evaluate([row("a", datenkranz("A", library="bad-code"))])[0]
        self.assertEqual(get(result, "Diagnosestatus (alle Fälle)", "Diagnose", field="base"), 0)
        self.assertEqual(get(result, "Sequenzierung (libraryType)", "anderer Wert (nicht im Schema)"), 1)     # rdm.UNKNOWN_LIBRARY

    def test_a_death_after_the_reference_date_doesnt_count_before(self):
        death = {"followUpDate": "2026-03-01", "vitalStatus": "deceased", "deathDate": "2026-03-01"}
        rows = [row("a", datenkranz("A", gfk1="2024-01-10", plan_date="2024-02-10", submitted="2024-03-01", follow_up=death))]
        result = rdm.run(rows, [], HEADS, None, None, date(2025, 3, 31), min_cell=1)
        item = f"Stand am Stichtag (Intervall 12 Monate): {rdm.FU_DECEASED}"
        self.assertEqual(get(result, rdm.FU_SECTION, item), 0)
        self.assertEqual(get(rdm.run(rows, [], HEADS, None, None, date(2026, 3, 31), min_cell=1), rdm.FU_SECTION, item), 1)

    def test_an_expired_permit_and_its_renewal(self):
        at = date(2025, 3, 1)
        expired, renewal = consent(("permit", "2023-02-01", "2025-02-01")), consent(("permit", "2025-02-02", "2030-01-01"))
        self.assertTrue(rdm.permits_research_use([{"scope": expired}, {"scope": renewal}], at))
        self.assertFalse(rdm.permits_research_use([{"scope": expired}], at))
        # an explicit denial still wins
        self.assertFalse(rdm.permits_research_use([{"scope": consent(("deny", "2023-02-01", None))}, {"scope": renewal}], at))

    def test_a_birth_date_after_the_board_is_implausible(self):
        result = evaluate([row("a", datenkranz("A", birth="2026-12"))])[0]
        self.assertEqual(get(result, rdm.PROBLEMS_SECTION, "Alter unplausibel"), 1)        # rdm.P_AGE

    def test_a_submission_without_submitted_at_is_ordered_by_its_date(self):
        rows = [row("a", datenkranz("A1", submitted="2025-03-01"), ""),
                row("a", datenkranz("A2", type_="correction", submitted="2025-03-05", library="panel"), "2025-03-05T10:00:00")]
        self.assertEqual(get(evaluate(rows)[0], "Sequenzierung (libraryType)", "Panel"), 1)

    def test_the_name_of_the_total_is_no_le(self):
        for site in ("Gesamt", "gesamt"):
            with self.assertRaises(ValueError):
                evaluate([row("a", datenkranz("A"), site=site)])

    def test_a_table_twice_is_refused(self):
        data = export([export_row(datenkranz("A"))])
        data["tables"].append({"name": "datenkranz", "rows": [export_row(datenkranz("B"), patient="p2")]})
        with self.assertRaises(ValueError):
            rdm.submissions_from(data)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "dup.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f)
            with self.assertRaises(ValueError):
                ts.load_failures(path)


class DecisionTests(unittest.TestCase):
    """The decisions of the data holders of 02.12.2026"""

    def test_by_default_nothing_is_suppressed(self):
        rows = [row("a", datenkranz("A", orpha=None), site="LE-A")] + [row(f"b{i}", datenkranz(f"B{i}"), site="LE-B") for i in range(6)]
        with tempfile.TemporaryDirectory() as tmp:
            source, out = os.path.join(tmp, "in.json"), os.path.join(tmp, "out")
            with open(source, "w", encoding="utf-8") as f:
                json.dump([{"case": r.case, "site": r.site, "submittedAt": r.submitted_at, "content": r.content} for r in rows], f)
            quiet(rdm.main, [source, "--output", out, "--xlsx"])
            with open(out + ".json", encoding="utf-8") as f:
                result = json.load(f)
            self.assertEqual((result["min_cell"], result["suppressed"]), (0, {"cells": 0, "complementary": 0}))
            self.assertEqual(hidden_cells(result), [])
            self.assertFalse([c for c in cells(out + ".csv") if c.startswith("<")])
            self.assertEqual(get(result, "Orphacode", "Erkr. ohne Orphacode (keine Orphanet-Kodierung)", "LE-A"), 1)
            quiet(rdm.main, [source, "--output", out + "5", "--min-cell", "5"])
            with open(out + "5.json", encoding="utf-8") as f:
                self.assertEqual(get(json.load(f), "Orphacode", "Erkr. ohne Orphacode (keine Orphanet-Kodierung)", "LE-A"), "<5")
            series = os.path.join(tmp, "ts")
            quiet(ts.main, [source, "--output", series])
            with open(series + ".json", encoding="utf-8") as f:
                self.assertEqual(json.load(f)["min_cell"], 0)

    def test_a_corrected_follow_up_counts_once(self):
        living = {"followUpDate": "2025-08-01", "vitalStatus": "living", "diagnosisEstablished": True}
        rows = [row("a", datenkranz("A1", follow_up=living), "2025-03-01T10:00:00"),
                row("a", datenkranz("A2", type_="correction", submitted="2025-09-01", follow_up=dict(living, vitalStatus="deceased")),
                    "2025-09-01T10:00:00"),
                row("a", datenkranz("A3", type_="followup", submitted="2025-10-01", follow_up=dict(living, followUpDate="2025-09-20")),
                    "2025-10-01T10:00:00")]
        result = evaluate(rows)[0]
        self.assertEqual(get(result, rdm.FU_FIELDS_SECTION, "Follow-up-Einträge gesamt"), 2)      # two dates
        self.assertEqual(get(result, rdm.FU_FIELDS_SECTION, "deathDate, von Einträgen mit vitalStatus deceased", field="base"), 1)

    def test_an_omitted_molecular_is_unchanged(self):
        molecular = {"smallVariants": [{"zygosity": "heterozygous"}]}
        rows = [row("a", datenkranz("A1", molecular=molecular), "2025-03-01T10:00:00"),
                row("a", datenkranz("A2", type_="correction", submitted="2025-03-05"), "2025-03-05T10:00:00")]
        result = evaluate(rows)[0]
        self.assertEqual(get(result, "Füllgrad optionaler Felder (Varianten der letzten Einreichung)", "Varianten gesamt"), 1)
        # the recommendations of an omitted plan stay too (the matrix counts those of all submissions)
        rows = [row("b", datenkranz("B1", plan={"carePlanRd": {"studyRecommended": True}}), "2025-03-01T10:00:00"),
                row("b", datenkranz("B2", type_="correction", submitted="2025-03-05", plan_date=None), "2025-03-05T10:00:00")]
        self.assertEqual(get(evaluate(rows)[0], "Weiterempfehlungen", "1) Klinische Studie"), 1)


class WriteTests(unittest.TestCase):

    def test_an_error_leaves_the_earlier_outputs(self):
        result, _ = evaluate([row("a", datenkranz("A"))])
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "old")
            for ext in (".json", ".csv", ".xlsx"):
                with open(out + ext, "w") as f:
                    f.write("earlier run")
            with mock.patch.object(rdm, "write_csv", side_effect=OSError("disk full")), self.assertRaises(OSError):
                rdm.write_outputs(out, result, xlsx=True)
            for ext in (".json", ".csv", ".xlsx"):
                with open(out + ext) as f:
                    self.assertEqual(f.read(), "earlier run", ext)
            self.assertEqual(sorted(os.listdir(tmp)), ["old.csv", "old.json", "old.xlsx"])

    def test_a_bad_delimiter_is_refused_before_anything_is_read_or_written(self):
        for main in (rdm.main, ts.main):
            with self.assertRaises(SystemExit) as caught:
                quiet(main, ["missing.json", "--delimiter", "xx"])
            self.assertEqual(caught.exception.code, 2)

    def test_the_template_refilled_has_nothing_of_the_earlier_result(self):
        try:
            import fill_template
            import openpyxl
        except ImportError:
            self.skipTest("openpyxl not installed")
        two = [rdm.SubmissionRow(f"{le}{i}", "2025-03-01T10:00:00", datenkranz(f"{le}{i}"), le, "patient-refusal")
               for le in ("LE-A", "LE-B") for i in range(2)]
        one = [rdm.SubmissionRow("A0", "2025-03-01T10:00:00", datenkranz("A0"), "LE-A")]
        with tempfile.TemporaryDirectory() as tmp:
            paths = {name: os.path.join(tmp, name) for name in ("two.json", "one.json", "t.xlsx", "filled.xlsx", "again.xlsx")}
            rdm.write_json(paths["two.json"], evaluate(two)[0])
            rdm.write_json(paths["one.json"], evaluate(one)[0])
            quiet(fill_template.main, [paths["two.json"], paths["t.xlsx"], "--new-template"])
            quiet(fill_template.main, [paths["two.json"], paths["t.xlsx"], "--output", paths["filled.xlsx"]])
            self.assertIn(fill_template.REASONS_BY_MONTH, openpyxl.load_workbook(paths["filled.xlsx"]).sheetnames)
            quiet(fill_template.main, [paths["one.json"], paths["filled.xlsx"], "--output", paths["again.xlsx"]])
            wb = openpyxl.load_workbook(paths["again.xlsx"])
            self.assertNotIn(fill_template.REASONS_BY_MONTH, wb.sheetnames)
            text = " ".join(str(c.value) for ws in wb for r in ws.iter_rows() for c in r if c.value is not None)
            self.assertNotIn("LE-B", text)


class RobustnessTests(unittest.TestCase):

    def test_null_in_a_list_makes_the_case_unreadable_not_the_run(self):
        rows = [row("a", datenkranz("A", priors=[None])), row("b", datenkranz("B"))]
        result = evaluate(rows)[0]
        self.assertEqual((get(result, *CASES), get(result, rdm.PROBLEMS_SECTION, rdm.P_UNREADABLE)), (1, 1))
        series = ts.run(rows, [], None, None, REFERENCE)
        self.assertEqual(next(r["value"] for r in series["rows"] if r["item"] == ts.UNREADABLE and r["le"] == rdm.TOTAL
                              and r["period"] == ts.WHOLE), 1)


class Round2WriteTests(unittest.TestCase):
    """The second review of 02.12.2026: private staging, checked destinations, case-insensitive stems"""

    def test_a_file_of_another_run_is_never_touched(self):
        result, _ = evaluate([row("a", datenkranz("A"))])
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "out.csv.part"), "w") as f:
                f.write("another run")
            rdm.write_outputs(os.path.join(tmp, "out"), result)
            with open(os.path.join(tmp, "out.csv.part")) as f:
                self.assertEqual(f.read(), "another run")
            self.assertEqual(sorted(os.listdir(tmp)), ["out.csv", "out.csv.part", "out.json"])

    def test_a_destination_that_is_a_directory_changes_nothing(self):
        result, _ = evaluate([row("a", datenkranz("A"))])
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "out.json"), "w") as f:
                f.write("earlier run")
            os.mkdir(os.path.join(tmp, "out.csv"))
            with self.assertRaises(SystemExit):
                rdm.write_outputs(os.path.join(tmp, "out"), result)
            with open(os.path.join(tmp, "out.json")) as f:
                self.assertEqual(f.read(), "earlier run")
            self.assertEqual(sorted(os.listdir(tmp)), ["out.csv", "out.json"])

    def test_case_files_are_found_without_case_and_in_abandoned_staging(self):
        result, _ = evaluate([row("a", datenkranz("A"))])
        for leftover in ("Out_faelle_mit_auffaelligkeiten_LE-A.csv", os.path.join(".staging-x", "out_faelle_mit_auffaelligkeiten_LE-A.csv"),
                         os.path.join(".rd-old", "rd_gesamt_rueckfragen.csv")):
            with tempfile.TemporaryDirectory() as tmp:
                os.makedirs(os.path.dirname(os.path.join(tmp, leftover)), exist_ok=True)
                open(os.path.join(tmp, leftover), "w").close()
                with self.assertRaises(SystemExit):
                    rdm.write_outputs(os.path.join(tmp, "out"), result)
                self.assertFalse(os.path.exists(os.path.join(tmp, "out.json")), leftover)


class Round2CountingTests(unittest.TestCase):
    """The second review of 02.12.2026"""

    def test_every_provision_of_a_consent_counts(self):
        at = date(2025, 3, 1)
        renewed = consent(("permit", "2023-02-01", "2025-02-01"), ("permit", "2025-02-02", "2030-01-01"))
        self.assertTrue(rdm.permits_research_use([{"scope": renewed}], at))
        withdrawn = consent(("permit", "2025-01-01", "2030-01-01"), ("deny", "2025-02-01", None))
        self.assertFalse(rdm.permits_research_use([{"scope": withdrawn}], at))

    def test_a_stale_failure_is_stale_in_its_own_period(self):
        rows = [row("a", datenkranz("A1", submitted="2025-11-10"), "2025-11-10T10:00:00")]
        failure = rdm.Failure(None, rows[0].case, "T2", "conversion failed", "2026-02-15T10:00:00")
        q4 = evaluate(rows, [failure], date(2025, 10, 1), date(2026, 1, 1))[0]
        q1 = evaluate(rows, [failure], date(2026, 1, 1), date(2026, 4, 1))[0]
        whole = evaluate(rows, [failure])[0]
        self.assertEqual([get(r, *STALE) for r in (q4, q1, whole)], [0, 1, 1])
        undated = rdm.Failure(None, rows[0].case, "T3", "conversion failed", "")
        self.assertEqual(get(evaluate(rows, [undated])[0], *STALE), 0)      # no comparable time: not called stale

    def test_an_undated_submission_counts_in_an_unbounded_series_only(self):
        undated = datenkranz("T9", type_="test")
        del undated["metaData"]["submission"]["date"]
        rows = [row("a", datenkranz("A1", submitted="2025-03-01")), row("b", undated)]
        value = lambda r: next(x["value"] for x in r["rows"] if x["item"] == ts.WITHOUT_DATE and x["le"] == rdm.TOTAL and x["period"] == ts.WHOLE)
        self.assertEqual(value(ts.run(rows, [], date(2025, 1, 1), date(2025, 4, 1), REFERENCE)), 0)
        self.assertEqual(value(ts.run(rows, [], None, None, REFERENCE)), 1)

    def test_month_precision_dates_of_a_death_after_the_reference_date(self):
        death = {"followUpDate": "2027-01", "vitalStatus": "deceased", "deathDate": "2027-01"}
        rows = [row("a", datenkranz("A", gfk1="2024-01-10", plan_date="2024-02-10", submitted="2024-03-01", follow_up=death))]
        result = rdm.run(rows, [], HEADS, None, None, date(2026, 3, 31), min_cell=1)
        self.assertEqual(get(result, rdm.FU_SECTION, f"Stand am Stichtag (Intervall 12 Monate): {rdm.FU_DECEASED}"), 0)

    def test_a_submission_without_type_makes_its_case_unreadable_not_the_run(self):
        broken = datenkranz("A2", type_="correction", submitted="2025-03-05")
        del broken["metaData"]["submission"]["type"]
        alone = datenkranz("C1")
        del alone["metaData"]["submission"]["type"]
        rows = [row("a", datenkranz("A1")), row("a", broken, "2025-03-05T10:00:00"), row("b", datenkranz("B1")), row("c", alone)]
        result = evaluate(rows)[0]
        self.assertEqual((get(result, *CASES), get(result, rdm.PROBLEMS_SECTION, rdm.P_UNREADABLE)), (1, 1))
        ts.run(rows, [], None, None, REFERENCE)

    def test_an_implausible_age_is_in_no_age_group(self):
        result = evaluate([row("a", datenkranz("A", birth="2026-12")), row("b", datenkranz("B"))])[0]
        self.assertEqual(get(result, "Alter bei Einschluss (GFK1)", rdm.AGE_GROUPS[0]), 0)
        self.assertEqual(get(result, "Alter bei Einschluss (GFK1)", "unbekannt (Alter unplausibel)"), 1)
        self.assertEqual(get(result, "Erkrankungsgruppen Pädiatrisch (unter 18)", rdm.NAMED_GROUPS[0], field="base"), 1)


class Round2OutputTests(unittest.TestCase):
    """The second review of 02.12.2026: fill_template, plot_time_series"""

    def test_a_refilled_template_has_no_value_of_the_earlier_result(self):
        try:
            import fill_template
            import openpyxl
        except ImportError:
            self.skipTest("openpyxl not installed")
        two = [row(f"{le}{i}", datenkranz(f"{le}{i}"), site=le) for le in ("LE-A", "LE-B") for i in range(2)]
        with tempfile.TemporaryDirectory() as tmp:
            p = {n: os.path.join(tmp, n) for n in ("two.json", "none.json", "t.xlsx", "filled.xlsx", "again.xlsx")}
            rdm.write_json(p["two.json"], evaluate(two)[0])
            rdm.write_json(p["none.json"], rdm.run([], [], None, None, None, REFERENCE))     # Gesamt only, no disease groups
            quiet(fill_template.main, [p["two.json"], p["t.xlsx"], "--new-template"])
            quiet(fill_template.main, [p["two.json"], p["t.xlsx"], "--output", p["filled.xlsx"]])
            quiet(fill_template.main, [p["none.json"], p["filled.xlsx"], "--output", p["again.xlsx"]])
            ws = openpyxl.load_workbook(p["again.xlsx"])[fill_template.COUNTS]
            keyed = [r for r in range(fill_template.FIRST_ROW, ws.max_row + 1) if ws.cell(r, fill_template.KEY_COL).value]
            self.assertEqual([ws.cell(r, c).value for r in keyed for c in range(fill_template.FIRST_LE_COL, ws.max_column + 1)
                              if ws.cell(r, c).value is not None], [])
            groups = [r for r in keyed if str(ws.cell(r, fill_template.KEY_COL).value).startswith("Erkrankungsgruppen")]
            self.assertTrue(groups)
            self.assertEqual({ws.cell(r, fill_template.TOTAL_COL).value for r in groups}, {None})

    def test_the_plot_names_the_base_of_the_diagnosis_rate(self):
        try:
            import plot_time_series
        except ImportError:
            self.skipTest("matplotlib not installed")
        notes = {f.name: f.note for f in plot_time_series.FIGURES}
        self.assertIn("{base}", notes["diagnose_alle"])
        self.assertIn("{base}", notes["offen"])


if __name__ == "__main__":
    unittest.main()
