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
from test_build_dashboard import Base, matrix, quality, submissions  # noqa: E402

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
        self.assertIn("extra.*", {k for (k,) in db.execute("SELECT kategorie FROM kennzahl")})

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
