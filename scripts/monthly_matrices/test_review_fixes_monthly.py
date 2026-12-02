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

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "rd_evaluation_matrix"))
sys.path.insert(0, os.path.join(HERE, "..", "dnpm_evaluation_matrix"))

import monthly_matrices as mm               # noqa: E402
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


if __name__ == "__main__":
    unittest.main()
