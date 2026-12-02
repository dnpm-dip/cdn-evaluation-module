"""Tests of the fixes after the reviews of 02.12.2026 (RD matrix, time series, template), synthetic data only:
python3 -m unittest discover -s scripts/rd_evaluation_matrix"""

import contextlib
import csv
import io
import json
import os
import tempfile
import unittest

import rd_evaluation_matrix as rdm
import rd_time_series as ts
from test_rd_evaluation_matrix import HEADS, REFERENCE, datenkranz, get, row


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


if __name__ == "__main__":
    unittest.main()
