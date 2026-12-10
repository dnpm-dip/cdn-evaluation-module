"""Tests of the fixes after the reviews of 02.12.2026 (quarterly runs, the command lines), synthetic data only:
python3 -m unittest discover -s scripts/monthly_matrices"""

import ast
import glob
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from io import StringIO
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "rd_evaluation_matrix"))
sys.path.insert(0, os.path.join(HERE, "..", "dnpm_evaluation_matrix"))

import monthly_matrices as mm               # noqa: E402
import test_dnpm_evaluation_matrix as dnt   # noqa: E402
import test_rd_evaluation_matrix as rdt     # noqa: E402


def write_export(directory, entries):
    path = os.path.join(directory, "export.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(entries, f)
    return path


class CommandLineTests(unittest.TestCase):

    def test_no_abbreviated_options(self):
        # "--export" must not switch on --export-case-ids-with-issues
        with tempfile.TemporaryDirectory() as tmp:
            path = write_export(tmp, [{"case": "1", "site": "LE-A", "submittedAt": "2026-02-05T10:00:00",
                                       "content": rdt.datenkranz("T1", submitted="2026-02-05")}])
            out = os.path.join(tmp, "out")
            with self.assertRaises(SystemExit) as caught, redirect_stderr(StringIO()):
                mm.main([path, "--matrix", "rd", "--reference-date", "2026-12-31", "--output-dir", out, "--export"])
            self.assertEqual(caught.exception.code, 2)
            self.assertFalse(os.path.exists(out))

    def test_every_parser_refuses_abbreviations(self):
        for path in glob.glob(os.path.join(HERE, "..", "*", "*.py")):
            with open(path, encoding="utf-8") as f:
                tree = ast.parse(f.read())
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "ArgumentParser":
                    flags = {k.arg: getattr(k.value, "value", None) for k in node.keywords}
                    self.assertIs(flags.get("allow_abbrev"), False, os.path.basename(path))


class DecisionTests(unittest.TestCase):

    def test_by_default_nothing_is_suppressed(self):
        entries = [{"case": f"{le}{i}", "site": le, "submittedAt": "2026-02-05T10:00:00",
                    "content": rdt.datenkranz(f"{le}{i}", submitted="2026-02-05", orpha=None if le == "LE-A" else "ORPHA:558")}
                   for le, n in (("LE-A", 1), ("LE-B", 6)) for i in range(n)]
        with tempfile.TemporaryDirectory() as tmp:
            path, out = write_export(tmp, entries), os.path.join(tmp, "out")
            with redirect_stderr(StringIO()):
                mm.main([path, "--matrix", "rd", "--reference-date", "2026-12-31", "--output-dir", out])
            for name in os.listdir(os.path.join(out, "rd")):
                if name.endswith(".json"):
                    with open(os.path.join(out, "rd", name), encoding="utf-8") as f:
                        result = json.load(f)
                    self.assertEqual(result["min_cell"], 0)
                    rows = result["rows"] + result["data_quality"]["rows"]
                    self.assertFalse([1 for r in rows for v in (r["values"] or {}).values()
                                      if any(str(v.get(k)).startswith("<") for k in ("value", "base"))], name)


def quarter_entries():
    return [{"case": f"{le}{q}{i}", "site": le, "submittedAt": f"2026-0{3 * q + 2}-05T10:00:00",
             "content": rdt.datenkranz(f"{le}{q}{i}", submitted=f"2026-0{3 * q + 2}-05")}
            for le in ("LE-A", "LE-B") for q in (0, 1) for i in range(3)] + [
        {"case": f"o{le}{i}", "site": le, "submittedAt": "2026-02-05T10:00:00", "content": dnt.datenkranz(f"o{le}{i}", submitted="2026-02-05")}
        for le in ("LE-A", "LE-B") for i in range(2)]


def snapshot(directory):
    out = {}
    for base, _, files in os.walk(directory):
        for name in files:
            with open(os.path.join(base, name), "rb") as f:
                out[os.path.relpath(os.path.join(base, name), directory)] = f.read()
    return out


class WriteTests(unittest.TestCase):

    def run_mm(self, *args):
        with redirect_stderr(StringIO()):
            mm.main([*args, "--reference-date", "2026-12-31"])

    def test_replace_deletes_only_the_files_of_an_earlier_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, out = write_export(tmp, quarter_entries()), os.path.join(tmp, "out")
            os.makedirs(os.path.join(out, "rd", "rd_folder"))
            for name in ("rd_2025-Q1.json", "rd_notes.txt", "rd_2026-Q1_faelle_mit_auffaelligkeiten_LE-A.csv"):
                open(os.path.join(out, "rd", name), "w").close()
            self.run_mm(path, "--matrix", "rd", "--output-dir", out, "--replace")
            names = sorted(os.listdir(os.path.join(out, "rd")))
            self.assertIn("rd_notes.txt", names)
            self.assertIn("rd_folder", names)
            self.assertNotIn("rd_2025-Q1.json", names)
            self.assertNotIn("rd_2026-Q1_faelle_mit_auffaelligkeiten_LE-A.csv", names)
            self.assertIn("rd_2026-Q2.json", names)

    def test_a_failed_run_leaves_the_earlier_delivery(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, out = write_export(tmp, quarter_entries()), os.path.join(tmp, "out")
            self.run_mm(path, "--output-dir", out)
            before = snapshot(out)
            with self.assertRaises(SystemExit):        # a bad option: refused before anything is deleted or written
                self.run_mm(path, "--output-dir", out, "--replace", "--delimiter", "xx")
            self.assertEqual(snapshot(out), before)
            # oncology fails after RD is evaluated: neither is published, the earlier files stay
            with mock.patch.object(mm.dnpm, "run_file", side_effect=ValueError("broken")), self.assertRaises(ValueError):
                self.run_mm(path, "--output-dir", out, "--replace")
            self.assertEqual(snapshot(out), before)


class Round2WriteTests(unittest.TestCase):
    """The second review of 02.12.2026"""
    run_mm = WriteTests.run_mm

    def test_replace_matches_only_the_names_written(self):
        for name, kind in (("rd_2026-99.json", "rd"), ("rd_gesamt_zeitreihe.csv", "rd"), ("rd_2026-Q5.csv", "rd"), ("rd_2026-13.csv", "rd")):
            self.assertFalse(mm.generated(name, kind), name)
        for name, kind in (("dnpm_gesamt_zeitreihe.csv", "dnpm"), ("rd_2026-Q1.json", "rd"), ("RD_2026-02.CSV", "rd"),
                           ("rd_gesamt_faelle_mit_auffaelligkeiten_LE-A.csv", "rd")):
            self.assertTrue(mm.generated(name, kind), name)

    def test_both_domains_are_published_together(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, out = write_export(tmp, quarter_entries()), os.path.join(tmp, "out")
            self.run_mm(path, "--output-dir", out)
            before = snapshot(out)
            # the oncology writer fails after RD is written: nothing is published, the earlier files stay
            with mock.patch.object(mm.dnpm, "write_outputs", side_effect=OSError("disk full")), self.assertRaises(OSError):
                self.run_mm(path, "--output-dir", out, "--replace")
            self.assertEqual(snapshot(out), before)
            self.assertEqual([n for n in os.listdir(out) if n.startswith(".")], [])
            # a destination that is a directory: refused before anything is replaced
            os.remove(os.path.join(out, "rd", "rd_gesamt.csv"))
            os.mkdir(os.path.join(out, "rd", "rd_gesamt.csv"))
            before = snapshot(out)
            with self.assertRaises(SystemExit):
                self.run_mm(path, "--output-dir", out, "--replace")
            self.assertEqual(snapshot(out), before)

    def test_case_files_of_an_abandoned_staging_directory_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, out = write_export(tmp, quarter_entries()), os.path.join(tmp, "out")
            os.makedirs(os.path.join(out, "rd", ".rd-x1"))
            open(os.path.join(out, "rd", ".rd-x1", "rd_gesamt_faelle_mit_auffaelligkeiten_LE-A.csv"), "w").close()
            with self.assertRaises(SystemExit):
                self.run_mm(path, "--output-dir", out, "--replace")
            self.assertFalse(os.path.exists(os.path.join(out, "rd", "rd_gesamt.json")))


if __name__ == "__main__":
    unittest.main()
