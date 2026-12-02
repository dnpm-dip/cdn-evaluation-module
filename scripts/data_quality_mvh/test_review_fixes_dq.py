"""Tests of the fixes after the reviews of 02.12.2026 (data quality), synthetic data only:
python3 -m unittest discover -s scripts/data_quality_mvh"""

import contextlib
import io
import json
import os
import tempfile
import unittest

import data_quality_mvh as dq
from test_data_quality_mvh import cell, evaluate, rd_case, row, submission


def quiet(function, *args):
    with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
        return function(*args)


class PrivacyTests(unittest.TestCase):

    def test_an_identifier_like_value_is_pooled_whatever_its_frequency(self):
        # a patient id in libraryType of three episodes at one LE: never a line of its own
        rows = [row(submission(f"t{i}", case=rd_case(libraryType="P-00042")), patient=f"p{i}") for i in range(3)]
        section = evaluate(rows)
        self.assertNotIn("P-00042", json.dumps(section))
        self.assertEqual(cell(section, 20, dq.OTHER), (3, 3, 100.0))

    def test_the_guard_on_unknown_values(self):
        def at(value, sites):
            return [row(submission(f"{value}{i}", case=rd_case(libraryType=value)), site=site, patient=f"{value}{i}")
                    for i, site in enumerate(sites)]
        rows = (at("wgsx", ("LE-A", "LE-B", "LE-A"))                       # 3 cases at 2 LEs: named
                + at("lr", ("LE-A", "LE-A", "LE-A"))                       # 3 cases at one LE: pooled
                + at("x1234", ("LE-A", "LE-B", "LE-A"))                    # 4 digits: pooled
                + at("a-very-long-value-of-some-kind", ("LE-A", "LE-B", "LE-B")))    # longer than 24 characters: pooled
        section = evaluate(rows)
        self.assertEqual(cell(section, 20, "wgsx")[0], 3)
        self.assertEqual(cell(section, 20, dq.OTHER)[0], 9)
        for hidden in ("lr", "x1234", "a-very-long"):
            self.assertNotIn(f'"{hidden}', json.dumps(section))

    def test_a_key_of_the_export_is_no_line_of_the_changed_fields(self):
        rows = [row(submission("t1", case=rd_case(), date="2026-03-01")),
                row(submission("t2", "correction", case={**rd_case(), "extra": {"PATIENT-EXAMPLE": "x", "p0042": 1}},
                               date="2026-03-02"))]
        section = evaluate(rows)
        text = json.dumps(section)
        self.assertNotIn("PATIENT-EXAMPLE", text)
        self.assertNotIn("p0042", text)
        self.assertEqual(cell(section, 7, "case.extra.*"), (1, 1, 100.0))

    def test_no_abbreviated_options(self):
        with self.assertRaises(SystemExit) as caught:
            quiet(dq.main, ["missing.json", "--per-q"])
        self.assertEqual(caught.exception.code, 2)


class CountingTests(unittest.TestCase):

    def test_a_submission_without_submitted_at_is_ordered_by_its_date(self):
        rows = [row(submission("t1", case=rd_case(libraryType="wgs"), date="2026-03-01"), submitted_at="unreadable"),
                row(submission("t2", "correction", case=rd_case(libraryType="panel"), date="2026-03-05"))]
        section = evaluate(rows)
        self.assertEqual((cell(section, 20, "panel")[0], cell(section, 20, "wgs")[0]), (1, 0))

    def test_the_name_of_the_total_is_no_le(self):
        with self.assertRaises(ValueError):
            evaluate([row(submission("t1"), site="Gesamt")])

    def test_a_table_twice_is_refused(self):
        data = {"tables": [{"name": "datenkranz", "rows": [row(submission("t1"))]},
                           {"name": "datenkranz", "rows": [row(submission("t2"), patient="p2")]}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "dup.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f)
            with self.assertRaises(ValueError):
                list(dq.Export(path).rows())


class DecisionTests(unittest.TestCase):
    """The decisions of the data holders of 02.12.2026"""

    def test_a_corrected_follow_up_counts_once(self):
        def fu(day, vital):
            return {"followUpRds": [{"followUpDate": day, "vitalStatus": vital}]}
        rows = [row(submission("t1", followUp=fu("2026-02-01", "living"), date="2026-03-01")),
                row(submission("t2", "correction", followUp=fu("2026-02-01", "deceased"), date="2026-03-02")),
                row(submission("t3", "followup", followUp=fu("2026-02-20", "living"), date="2026-03-03"))]
        section = evaluate(rows)
        self.assertEqual(cell(section, 47, "deceased"), (1, 2, 50.0))
        self.assertEqual(cell(section, 47, "living"), (1, 2, 50.0))

    def test_an_omitted_molecular_is_unchanged(self):
        rows = [row(submission("t1", molecular={"smallVariants": [{"zygosity": "hemi"}]})),
                row(submission("t2", "correction", date="2026-03-02"))]
        self.assertEqual(cell(evaluate(rows), 33, "hemi"), (1, 1, 100.0))


class RobustnessTests(unittest.TestCase):

    def test_the_streaming_reader_wants_one_comma_between_rows(self):
        good = json.dumps(row(submission("t1")))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "export.json")
            for rows, ok in ((f"[{good}, {good}]", True), (f"[{good},,{good}]", False), (f"[{good}, {good},]", False),
                             (f"[{good} {good}]", False), (f"[,{good}]", False)):
                with open(path, "w", encoding="utf-8") as f:
                    f.write('{"tables": [{"name": "datenkranz", "rows": ' + rows + '}]}')
                if ok:
                    self.assertEqual(len(list(dq.Export(path).rows())), 2)
                else:
                    with self.assertRaises(ValueError, msg=rows[:20]):
                        list(dq.Export(path).rows())


if __name__ == "__main__":
    unittest.main()
