"""Tests of the fixes after the reviews of 02.12.2026 (oncology matrix), synthetic data only:
python3 -m unittest discover -s scripts/dnpm_evaluation_matrix"""

import contextlib
import csv
import io
import json
import os
import tempfile
import unittest
from datetime import date
from unittest import mock

import dnpm_evaluation_matrix as dm
from test_dnpm_evaluation_matrix import MDAT_RESEARCH_USE, REFERENCE, datenkranz, get, row


def export(rows, failures=()):
    """An export-datenkranz result"""
    return {"tables": [{"name": "datenkranz", "rows": list(rows)}, {"name": "failures", "rows": list(failures)}]}


def export_row(content, patient="p1", episode="e1", site=None, submitted_at=None):
    return {"useCase": "MTB", "site": site, "patient": patient, "episodeOfCare": episode, "content": content,
            "submittedAt": submitted_at or content["metaData"]["submission"]["date"] + "T10:00:00"}


def evaluate(rows, failures=(), start=None, end=None):
    issues = []
    return dm.run(rows, list(failures), start, end, REFERENCE, issues=issues), issues


def write_export(directory, data):
    path = os.path.join(directory, "in.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)
    return path


def cells(path, delimiter=";"):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return [c for line in csv.reader(f, delimiter=delimiter) for c in line]


def quiet(function, *args):
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        return function(*args)


CASES = ("Fälle", "Fallzahl gesamt (Episoden mit Erstmeldung)")


class PrivacyTests(unittest.TestCase):

    def test_the_episode_key_has_the_resolved_le(self):
        # no site: the same patient and episode ids at two submitters are two episodes, in the streamed and the parsed input
        a = datenkranz("TAN-A", submitter="LE-A")
        b = datenkranz("TAN-B", submitter="LE-B", submitted="2025-03-02")
        b2 = datenkranz("TAN-B2", type_="correction", submitter="LE-B", submitted="2025-03-05", tnm=("cT2",))
        data = export([export_row(a), export_row(b), export_row(b2)])
        with tempfile.TemporaryDirectory() as tmp:
            streamed = dm.load_submissions(write_export(tmp, data))
        for rows, failures in (streamed, dm.submissions_from(data)):
            result, issues = evaluate(rows, failures)
            self.assertEqual(get(result, *CASES), 2)
            self.assertEqual([(p["le"], p["tan"]) for p in issues if p["problem"] == dm.P_TNM], [("LE-B", "TAN-B2")])

    def test_no_case_file_for_an_unresolved_le(self):
        c = datenkranz("TAN-NOBODY", tnm=("cT2",))
        del c["metaData"]["submission"]["submitterId"]
        result, issues = evaluate([dm.SubmissionRow("x", "2025-03-01T10:00:00", c)])
        self.assertIn("?", {p["le"] for p in issues})       # dm.UNKNOWN_LE
        with tempfile.TemporaryDirectory() as tmp:
            written = dm.write_outputs(os.path.join(tmp, "out"), result, issues=issues)
            self.assertEqual([p for p in written if dm.CASE_FILE in p], [])
            self.assertEqual(sorted(os.listdir(tmp)), ["out.csv", "out.json", "out_zeitreihe.csv"])

    def test_texts_of_the_export_are_no_formulas(self):
        c = datenkranz("=HYPERLINK(1)", tnm=("cT2",))
        rows = [dm.SubmissionRow("=case", "2025-03-01T10:00:00", c, "=1+1")]
        failure = dm.Failure("@LE", "+key", "-TAN", "2025-03-02T10:00:00", "=2+2")
        result, issues = evaluate(rows, [failure])
        with tempfile.TemporaryDirectory() as tmp:
            written = dm.write_outputs(os.path.join(tmp, "out"), result, issues=issues)
            self.assertTrue([p for p in written if dm.CASE_FILE in p])
            for path in written:
                found = [x for x in cells(path) if x[:1] in ("=", "+", "@") or x.startswith("-T")]
                self.assertEqual(found, [], path)
            self.assertTrue(any(x.startswith("'=1+1") for x in cells(os.path.join(tmp, "out_zeitreihe.csv"))))

    def test_no_abbreviated_options(self):
        with self.assertRaises(SystemExit) as caught:
            quiet(dm.main, ["missing.json", "--export"])
        self.assertEqual(caught.exception.code, 2)

    def test_refuses_case_files_of_an_earlier_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = write_export(tmp, [{"case": "a", "site": "LE-A", "submittedAt": "2025-03-01", "content": datenkranz("t1")}])
            out = os.path.join(tmp, "out")
            for leftover in ("out_faelle_mit_auffaelligkeiten_LE-A.csv", "out_rueckfragen_LE-B.csv"):
                open(os.path.join(tmp, leftover), "w").close()
                with self.assertRaises(SystemExit):
                    quiet(dm.main, [source, "--output", out])
                self.assertFalse(os.path.exists(out + ".json"))
                os.remove(os.path.join(tmp, leftover))
            quiet(dm.main, [source, "--output", out])
            self.assertTrue(os.path.exists(out + ".json"))


def consent(kind, start, end=None):
    """A FHIR Consent with one research provision"""
    return {"resourceType": "Consent", "provision": {"type": "deny", "provision": [
        {"type": kind, "period": {"start": start, **({"end": end} if end is not None else {})},
         "code": [{"coding": [{"code": MDAT_RESEARCH_USE}]}]}]}}


class CountingTests(unittest.TestCase):

    def test_an_undated_submission_belongs_to_an_unbounded_run_only(self):
        undated = datenkranz("T9", type_="test")
        del undated["metaData"]["submission"]["date"]
        rows = [row("a", datenkranz("T1", submitted="2025-02-01")), dm.SubmissionRow("b", "unreadable", undated, "LE-A")]
        q1 = evaluate(rows, start=date(2025, 1, 1), end=date(2025, 4, 1))[0]
        whole = evaluate(rows)[0]
        tests = ("Einreichungen (nach Einreichungsdatum)", "Einreichungen test")
        self.assertEqual((get(q1, *tests), get(whole, *tests)), (0, 1))

    def test_an_expired_permit_and_its_renewal(self):
        at = date(2025, 3, 1)
        expired, renewal = consent("permit", "2023-02-01", "2025-02-01"), consent("permit", "2025-02-02", "2030-01-01")
        self.assertTrue(dm.permits_research_use([{"scope": expired}, {"scope": renewal}], at))
        self.assertFalse(dm.permits_research_use([{"scope": consent("deny", "2023-02-01")}, {"scope": renewal}], at))

    def test_an_unreadable_end_is_no_open_end(self):
        at = date(2025, 3, 1)
        self.assertFalse(dm.permits_research_use([{"scope": consent("permit", "2025-01-01", "invalid")}], at))
        self.assertTrue(dm.permits_research_use([{"scope": consent("permit", "2025-01-01")}], at))

    def test_a_submission_without_submitted_at_is_ordered_by_its_date(self):
        rows = [row("a", datenkranz("A1", submitted="2025-03-01"), submitted_at="x"),
                row("a", datenkranz("A2", type_="correction", submitted="2025-03-05", library="panel"))]
        self.assertEqual(get(evaluate(rows)[0], "Sequenzierung (libraryType, eingeschlossene Fälle)", "Panel"), 1)

    def test_the_name_of_the_total_is_no_le(self):
        with self.assertRaises(ValueError):
            evaluate([row("a", datenkranz("A"), site="Gesamt")])

    def test_a_table_twice_is_refused(self):
        data = export([export_row(datenkranz("A"))])
        data["tables"].append({"name": "datenkranz", "rows": [export_row(datenkranz("B"), patient="p2")]})
        with self.assertRaises(ValueError):
            dm.submissions_from(data)
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                dm.load_submissions(write_export(tmp, data))


class DecisionTests(unittest.TestCase):
    """The decisions of the data holders of 02.12.2026"""

    def test_a_corrected_follow_up_counts_once(self):
        from test_dnpm_evaluation_matrix import follow_up
        rows = [row("a", datenkranz("A1", follow_ups=[follow_up("2025-08-01")])),
                row("a", datenkranz("A2", type_="correction", submitted="2025-09-01",
                                    follow_ups=[follow_up("2025-08-01", vital="deceased", death="2025-07-30")])),
                row("a", datenkranz("A3", type_="followup", submitted="2025-10-01", follow_ups=[follow_up("2025-09-20")]))]
        built, *_ = dm.build_cases(rows)
        e = dm.evaluate_case(built[0], REFERENCE, 14)
        self.assertEqual(sorted(f["followUpDate"] for f in e.fu_entries), ["2025-08-01", "2025-09-20"])
        self.assertEqual([f["vitalStatus"] for f in e.fu_entries if f["followUpDate"] == "2025-08-01"], ["deceased"])

    def test_an_omitted_molecular_or_plan_is_unchanged(self):
        molecular = {"smallVariants": [{"identifier": "v1"}]}
        rows = [row("a", datenkranz("A1", molecular=molecular, therapies=[{"identifier": "t1"}])),
                row("a", datenkranz("A2", type_="correction", submitted="2025-03-05", mtb=None))]
        built, *_ = dm.build_cases(rows)
        e = dm.evaluate_case(built[0], REFERENCE, 14)
        self.assertEqual((e.has_molecular, len(e.small), e.has_plan, len(e.therapies)), (True, 1, True, 1))


class WriteTests(unittest.TestCase):

    def test_an_error_leaves_nothing_of_the_run(self):
        result, _ = evaluate([row("a", datenkranz("A"))])
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(dm, "write_series_csv", side_effect=OSError("disk full")), self.assertRaises(OSError):
                dm.write_outputs(os.path.join(tmp, "out"), result)
            self.assertEqual(os.listdir(tmp), [])

    def test_a_bad_delimiter_is_refused(self):
        with self.assertRaises(SystemExit) as caught:
            quiet(dm.main, ["missing.json", "--delimiter", "xx"])
        self.assertEqual(caught.exception.code, 2)


class RobustnessTests(unittest.TestCase):

    def test_a_tmb_that_is_no_finite_number_is_no_tmb(self):
        for tmb in (float("inf"), float("nan")):
            molecular = {"complexBiomarkers": [{"identifier": "b1", "tmb": tmb}]}
            result, _ = evaluate([row("a", datenkranz("A", molecular=molecular)), row("b", datenkranz("B"))])
            self.assertEqual(get(result, "Molekulare Befunde", "TMB angegeben"), 0)
        with tempfile.TemporaryDirectory() as tmp:       # as read from a file: 1e999
            path = os.path.join(tmp, "in.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write(json.dumps([{"case": "a", "site": "LE-A", "submittedAt": "2025-03-01T10:00:00",
                                     "content": datenkranz("A", molecular={"complexBiomarkers": [{"tmb": 1.5}]})}]).replace("1.5", "1e999"))
            quiet(dm.main, [path, "--output", os.path.join(tmp, "out")])
            self.assertTrue(os.path.exists(os.path.join(tmp, "out.json")))


class Round2WriteTests(unittest.TestCase):

    def test_a_destination_that_is_a_directory_changes_nothing(self):
        result, _ = evaluate([row("a", datenkranz("A"))])
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "out.json"), "w") as f:
                f.write("earlier run")
            os.mkdir(os.path.join(tmp, "out_zeitreihe.csv"))
            with self.assertRaises(SystemExit):
                dm.write_outputs(os.path.join(tmp, "out"), result)
            with open(os.path.join(tmp, "out.json")) as f:
                self.assertEqual(f.read(), "earlier run")
            self.assertEqual(sorted(os.listdir(tmp)), ["out.json", "out_zeitreihe.csv"])


class Round2CountingTests(unittest.TestCase):
    """The second review of 02.12.2026"""

    def test_every_provision_of_a_consent_counts(self):
        def two(*provisions):
            return {"resourceType": "Consent", "provision": {"type": "deny", "provision": [
                {"type": kind, "period": {"start": start, **({"end": end} if end else {})},
                 "code": [{"coding": [{"code": MDAT_RESEARCH_USE}]}]} for kind, start, end in provisions]}}
        at = date(2025, 3, 1)
        self.assertTrue(dm.permits_research_use([{"scope": two(("permit", "2023-02-01", "2025-02-01"), ("permit", "2025-02-02", "2030-01-01"))}], at))
        self.assertFalse(dm.permits_research_use([{"scope": two(("permit", "2025-01-01", "2030-01-01"), ("deny", "2025-02-01", None))}], at))

    def test_a_stale_failure_is_stale_in_its_own_period(self):
        rows = [row("a", datenkranz("A1", submitted="2025-11-10"))]
        failure = dm.Failure("LE-A", rows[0].case, "T2", "2026-02-15T10:00:00", "conversion failed")
        stale = ("Fälle", "davon Episode mit älterem Stand ausgewertet (eine spätere Einreichung nicht konvertierbar)")
        q4 = evaluate(rows, [failure], date(2025, 10, 1), date(2026, 1, 1))[0]
        q1 = evaluate(rows, [failure], date(2026, 1, 1), date(2026, 4, 1))[0]
        whole = evaluate(rows, [failure])[0]
        self.assertEqual([get(r, *stale) for r in (q4, q1, whole)], [0, 1, 1])
        undated = dm.Failure("LE-A", rows[0].case, "T3", "", "conversion failed")
        self.assertEqual(get(evaluate(rows, [undated])[0], *stale), 0)

    def test_a_library_type_list_makes_the_case_unreadable_not_the_run(self):
        broken = datenkranz("B")
        broken["case"]["diagnosisOd"]["libraryType"] = ["wgs"]
        result, _ = evaluate([row("a", datenkranz("A")), row("b", broken)])
        self.assertEqual((get(result, *CASES), get(result, dm.PROBLEMS_SECTION, dm.P_UNREADABLE)), (1, 1))

    def test_an_implausible_age_is_in_no_age_group(self):
        result, _ = evaluate([row("a", datenkranz("A", birth="1880-01"))])
        self.assertEqual(get(result, "Alter bei Einschluss (GFK1)", "80+ Jahre"), 0)
        self.assertEqual(get(result, "Alter bei Einschluss (GFK1)", dm.MISSING), 1)


if __name__ == "__main__":
    unittest.main()
