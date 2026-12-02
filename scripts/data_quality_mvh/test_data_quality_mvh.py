import csv
import json
import os
import tempfile
import unittest

import data_quality_mvh as dq


def submission(tan, submission_type="initial", disease="rare", submitter="ID-A", date="2026-03-01", **parts):
    content = {
        "metaData": {
            "tanC": tan,
            "submission": {"date": date, "type": submission_type, "submitterId": submitter, "diseaseType": disease},
        }
    }
    for name, part in parts.items():
        if name in ("researchConsents", "molecularBoardDecisionDate"):
            content["metaData"][name] = part
        else:
            content[name] = part
    return content


def row(content, site="LE-A", patient="p1", episode="e1", submitted_at=None):
    """A row of the export; submittedAt defaults to the date of the submission"""
    use_case = "RD" if content["metaData"]["submission"]["diseaseType"] == "rare" else "MTB"
    return {"site": site, "useCase": use_case, "patient": patient, "episodeOfCare": episode, "tan": content["metaData"]["tanC"],
            "submittedAt": submitted_at or content["metaData"]["submission"]["date"] + "T00:00:00", "content": content}


def rd_case(extent="trioGenome", **diagnosis):
    return {"diagnosisRd": {"diagnosticExtent": extent, **diagnosis}}


TAB_FORMULA = chr(9) + "=2*3"


def onco(tan, submission_type="initial", **parts):
    return submission(tan, submission_type, disease="oncological", **parts)


class Rows:
    """An export in memory"""
    failures = 0

    def __init__(self, rows):
        self._rows = rows

    def rows(self):
        return iter(self._rows)


def evaluate(rows, start=None, end=None, resolution=None, period=dq.WHOLE):
    return dq.run(Rows(rows), start, end, resolution).section(period)


def cell(section, sheet_row, item, name=None, level=None, entity=dq.TOTAL):
    """(value, base, percent) of the line of a sheet row with the value `item`"""
    found = [r for r in section["rows"] if r["sheet_row"] == sheet_row and r["item"] == item
             and name in (None, r["name"]) and level in (None, r["level"])]
    if len(found) != 1:
        raise AssertionError(f"{len(found)} lines for row {sheet_row}, {item!r}, {name!r}, {level!r}")
    v = found[0]["values"][entity]
    return v["value"], v["base"], v["percent"]


def line(section, sheet_row, item, name=None, level=None):
    return next(r for r in section["rows"] if r["sheet_row"] == sheet_row and r["item"] == item
                and name in (None, r["name"]) and level in (None, r["level"]))


class ExportTests(unittest.TestCase):

    def write(self, text):
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        f.write(text)
        f.close()
        self.addCleanup(os.remove, f.name)
        return f.name

    def export(self, rows, failures=(), pretty=True):
        data = {
            "statistic": "export-datenkranz",
            "tables": [
                {"name": "datenkranz", "columns": ["site", "content"], "rows": rows},
                {"name": "failures", "columns": ["tan", "error"], "rows": list(failures)},
            ],
            "notes": ["2 submissions converted"],
            "collection": {"cases": 2},
        }
        return self.write(json.dumps(data, indent=2 if pretty else None))

    def test_streams_the_rows_with_small_chunks_each_time_anew(self):
        rows = [row(submission(f"t{i}", case=rd_case(), note="x" * 300)) for i in range(5)]
        for pretty in (True, False):
            export = dq.Export(self.export(rows, failures=[{"tan": "t9", "error": "e"}], pretty=pretty))
            export.CHUNK = 7
            for _ in range(2):      # the evaluation reads the export twice
                self.assertEqual([r["tan"] for r in export.rows()], ["t0", "t1", "t2", "t3", "t4"])
            self.assertEqual(export.failures, 1)
            self.assertEqual(export.notes, ["2 submissions converted"])

    def test_reads_the_format_of_the_evaluation_module(self):
        # as written by ResultWriter: pretty-printed values, notes and collection after the tables
        text = (
            '{\n  "statistic" : "export-datenkranz",\n  "tables" : [\n    {\n      "name" : "datenkranz",\n'
            '      "columns" : [ "site" ],\n      "rows" : [\n        ' + json.dumps(row(submission("t1")), indent=2) +
            ',\n        ' + json.dumps(row(submission("t2"))) + '\n      ]\n    },\n    {\n      "name" : "failures",\n'
            '      "columns" : [ "tan" ],\n      "rows" : [ ]\n    }\n  ],\n  "notes" : [ "n" ],\n  "collection" : { }\n}'
        )
        export = dq.Export(self.write(text))
        self.assertEqual([r["tan"] for r in export.rows()], ["t1", "t2"])
        self.assertEqual((export.failures, export.notes), (0, ["n"]))

    def test_empty_export(self):
        export = dq.Export(self.export([]))
        self.assertEqual(list(export.rows()), [])
        self.assertEqual(export.failures, 0)

    def test_rejects_other_files(self):
        with self.assertRaises(ValueError):
            list(dq.Export(self.write('{"tables": [{"name": "documents", "rows": []}]}')).rows())
        with self.assertRaises(ValueError):
            list(dq.Export(self.write('[1, 2]')).rows())


class CaseTests(unittest.TestCase):
    """Cases: counted once in their last state, dated by their earliest initial submission"""

    def test_a_case_counts_once_despite_correction_and_follow_up(self):
        variants = {"smallVariants": [{"zygosity": "hemi"}, {"zygosity": "hemi"}]}
        follow_up = {"followUpRds": [{"followUpDate": "2026-09-01", "vitalStatus": "living"}]}
        rows = [
            row(submission("t1", case=rd_case("singleGenome"), molecular=variants)),
            row(submission("t2", "correction", date="2026-04-01", case=rd_case("trioGenome"), molecular=variants)),
            # the follow-up comes without molecular and repeats nothing else
            row(submission("t3", "followup", date="2026-09-02", case=rd_case("trioGenome"), followUp=follow_up)),
            row(submission("t4", "followup", date="2026-12-02", case=rd_case("trioGenome"), followUp=follow_up)),
        ]
        section = evaluate(rows)
        self.assertEqual(cell(section, 4, dq.WITH_INITIAL), (1, 1, 100.0))
        self.assertEqual(cell(section, 10, "rare"), (1, 1, 100.0))
        # the last state, not every submission
        self.assertEqual(cell(section, 19, "trioGenome"), (1, 1, 100.0))
        self.assertEqual(cell(section, 19, "singleGenome"), (0, 1, 0.0))
        # molecular of the latest submission that has it, the follow-up entry of two submissions once
        self.assertEqual(cell(section, 33, "hemi"), (2, 2, 100.0))
        self.assertEqual(cell(section, 47, "living"), (1, 1, 100.0))
        self.assertEqual(cell(section, 44, dq.SUM)[0], 1)
        # the submissions are counted in row 6 only
        self.assertEqual([cell(section, 6, t)[0] for t in ("initial", "correction", "followup")], [1, 1, 2])
        self.assertEqual(cell(section, 6, "initial")[1], 4)

    def test_last_state_by_submitted_at_not_by_the_order_of_the_export(self):
        rows = [
            row(submission("t2", "correction", date="2026-04-01", case=rd_case("duoGenome")), submitted_at="2026-04-01T10:00:00+02:00"),
            row(submission("t9", case=rd_case("trioGenome")), patient="p2"),
            row(submission("t3", "correction", date="2026-04-01", case=rd_case("trioGenome")), submitted_at="2026-04-01T09:00:00Z"),
            row(submission("t1", case=rd_case("singleGenome")), submitted_at="2026-03-01T00:00:00Z"),
        ]
        section = evaluate(rows)
        self.assertEqual(cell(section, 19, "trioGenome"), (2, 2, 100.0))     # 09:00Z is after 10:00+02:00
        # each correction against the submission sent before it
        self.assertEqual(cell(section, 7, "case.diagnosisRd.diagnosticExtent"), (2, 2, 100.0))

    def test_a_case_belongs_to_the_period_of_its_earliest_initial_submission(self):
        rows = [
            # two initial submissions: dated by the earlier one, though it was sent later
            row(submission("t1", date="2026-04-10", case=rd_case()), submitted_at="2026-04-10T00:00:00"),
            row(submission("t2", date="2026-03-20", case=rd_case()), submitted_at="2026-04-11T00:00:00"),
            row(submission("t3", "correction", date="2026-07-01", case=rd_case("duoGenome"))),
            row(submission("t4", date="2026-05-05", case=rd_case()), patient="p2"),
        ]
        first = evaluate(rows, "2026-01-01", "2026-04-01")
        self.assertEqual(cell(first, 4, dq.WITH_INITIAL), (1, 1, 100.0))
        self.assertEqual(cell(first, 19, "duoGenome"), (1, 1, 100.0))       # its last state, from a later period
        self.assertEqual(cell(first, 6, "initial"), (1, 1, 100.0))          # the submissions by their own date
        second = evaluate(rows, "2026-04-01", "2026-07-01")
        self.assertEqual(cell(second, 4, dq.WITH_INITIAL), (1, 1, 100.0))
        self.assertEqual(cell(second, 19, "trioGenome"), (1, 1, 100.0))
        self.assertEqual(cell(second, 6, "initial"), (2, 2, 100.0))
        third = evaluate(rows, "2026-07-01")
        self.assertEqual(cell(third, 4, dq.WITH_INITIAL)[0], 0)
        self.assertEqual(cell(third, 7, "case.diagnosisRd.diagnosticExtent"), (1, 1, 100.0))

    def test_quarters(self):
        rows = [row(submission("t1", date="2026-03-31", case=rd_case()), patient="p1"),
                row(submission("t2", date="2026-04-01", case=rd_case("duoGenome")), patient="p2"),
                row(submission("t3", date="2026-06-30", case=rd_case("duoGenome")), patient="p3")]
        evaluation = dq.run(Rows(rows), resolution=dq.QUARTER)
        self.assertEqual(evaluation.found_periods(), [dq.WHOLE, "2026-Q1", "2026-Q2"])
        self.assertEqual(cell(evaluation.section(), 19, "duoGenome"), (2, 3, 66.7))
        self.assertEqual(cell(evaluation.section("2026-Q1"), 19, "duoGenome"), (0, 1, 0.0))
        self.assertEqual(cell(evaluation.section("2026-Q2"), 19, "duoGenome"), (2, 2, 100.0))
        self.assertEqual(dq.run(Rows(rows), resolution=dq.MONTH).found_periods(), [dq.WHOLE, "2026-03", "2026-04", "2026-06"])

    def test_episodes_without_initial_submission_and_tests_are_no_cases(self):
        rows = [
            row(submission("t1", case=rd_case())),
            row(submission("t2", "followup", case=rd_case("duoGenome")), patient="p2"),
            row(submission("t3", "test", case=rd_case("singleGenome")), patient="p3"),
            row(submission("t4", "test", case=rd_case("singleGenome"))),        # a test is no state of a case either
        ]
        section = evaluate(rows)
        self.assertEqual(cell(section, 4, dq.WITH_INITIAL), (1, 2, 50.0))
        self.assertEqual(cell(section, 4, dq.WITHOUT_INITIAL), (1, 2, 50.0))
        self.assertEqual(cell(section, 19, "trioGenome"), (1, 1, 100.0))
        self.assertEqual(cell(section, 6, "test"), (2, 4, 50.0))

    def test_per_le_and_fields_of_the_use_case_only(self):
        rows = [
            row(submission("t1", case=rd_case())),
            row(submission("t2", submitter="ID-B", case=rd_case()), site="LE-B", patient="p2"),
            row(onco("t3", submitter="ID-B", case={"diagnosisOd": {"grading": "2"}}), site="LE-B", patient="p3"),
        ]
        evaluation = dq.run(Rows(rows))
        section = evaluation.section()
        self.assertEqual(section["entities"], [dq.TOTAL, "LE-A", "LE-B"])
        self.assertEqual(section["labels"]["LE-B"], "LE-B (ID-B)")
        self.assertEqual(cell(section, 19, "trioGenome", entity="LE-B"), (1, 1, 100.0))     # the oncology case isn't in the base
        self.assertEqual(cell(section, 57, "2", entity="LE-B"), (1, 1, 100.0))
        self.assertEqual(cell(section, 57, "2", entity="LE-A"), (0, 0, None))
        self.assertEqual(cell(section, 10, "rare"), (2, 3, 66.7))
        # the entities of a matrix result: an LE without data has zeros, Gesamt counts all LEs
        other = evaluation.section(entities=[dq.TOTAL, "LE-A", "LE-C"])
        self.assertEqual(cell(other, 10, "rare", entity="LE-C"), (0, 0, None))
        self.assertEqual(cell(other, 10, "rare"), (2, 3, 66.7))
        # the fields of one use case
        rare = dq.Evaluation(diseases=dq.RARE)
        self.assertEqual({f.section for f in rare.fields}, {"Metadaten", "RD Case"})
        self.assertEqual({f.section for f in dq.Evaluation(diseases=dq.ONCO).fields}, {"Metadaten", "Oncology"})

    def test_every_count_has_its_base_and_share(self):
        molecular = {"smallVariants": [{"genomicSource": "somatic"}], "complexBiomarkers": [{"tmb": 3.5}]}
        rows = [row(submission("t1", case=rd_case(), molecular={"smallVariants": [{"zygosity": "hemi"}]})),
                row(onco("t2", case={"diagnosisOd": {}}, molecular=molecular), patient="p2"),
                row(onco("t3", "correction", case={"diagnosisOd": {"grading": "1"}}), patient="p2")]
        section = evaluate(rows)
        counted = [r for r in section["rows"] if r["unit"] == "Anzahl"]
        self.assertGreater(len(counted), 300)
        for r in section["rows"]:
            if r["kind"] in (dq.NOT_AVAILABLE, dq.PERIOD):
                self.assertIsNone(r["values"])
                continue
            self.assertTrue(r["level"] and r["base_label"], r)
            for v in r["values"].values():
                self.assertIsInstance(v["base"], int, r)
                if r["unit"] == "Anzahl":
                    self.assertLessEqual(v["value"], v["base"], r)
                    self.assertEqual(v["percent"], dq.percent(v["value"], v["base"]), r)
        self.assertEqual(line(section, 19, "trioGenome")["base_label"], "RD-Fälle mit Erstmeldung im Zeitraum")
        self.assertEqual(line(section, 33, "hemi")["base_label"], "Varianten")
        self.assertEqual(line(section, 57, "1")["base_label"], "Onkologie-Fälle mit Erstmeldung im Zeitraum")
        self.assertEqual(line(section, 12, "2026.0.1")["base_label"], "researchConsents-Einträge (Stand der Erstmeldung)")


class FieldTests(unittest.TestCase):

    def test_enum_values_of_the_schema_others_and_missing(self):
        rows = [
            row(submission("t1", case=rd_case("trioGenome")), patient="p1"),
            row(submission("t3", case={"diagnosisRd": {}}), patient="p3"),
            row(submission("t4"), patient="p4"),
        ] + [row(submission(f"q{i}", case=rd_case("quadGenome")), patient=f"q{i}", site=("LE-A", "LE-B")[i % 2]) for i in range(4)]
        section = evaluate(rows)
        self.assertEqual(cell(section, 19, "trioGenome"), (1, 7, 14.3))
        self.assertEqual(cell(section, 19, "duoGenome"), (0, 7, 0.0))
        self.assertEqual(cell(section, 19, "quadGenome"), (4, 7, 57.1))
        self.assertEqual(cell(section, 19, dq.MISSING), (2, 7, 28.6))
        self.assertEqual([line(section, 19, v)["in_schema"] for v in ("trioGenome", "quadGenome", dq.MISSING)], [True, False, None])

    def test_a_value_the_schema_does_not_know_is_listed_only_from_three_cases_on(self):
        # it could be anything, also an identifier of a case put into the wrong field: every LE reads these lines
        def variants(*zygosities):
            return {"smallVariants": [{"zygosity": z} for z in zygosities]}
        rows = [row(submission(f"a{i}", case=rd_case("TAN-0815"), molecular=variants("id-7", "id-7", "id-7", "hemi")),
                    patient=f"a{i}") for i in range(2)]
        rows += [row(submission(f"b{i}", submitter="ID-B", case=rd_case(f"TAN-{i}"), molecular=variants("homo")),
                     site="LE-A" if i == 2 else "LE-B", patient=f"b{i}") for i in range(3)]       # "homo" at two LEs
        evaluation = dq.run(Rows(rows))
        section = evaluation.section()
        text = json.dumps(section, ensure_ascii=False)
        for secret in ("TAN-0815", "TAN-0", "id-7"):       # in two cases, in one case, six times but in two cases
            self.assertNotIn(secret, text)
        self.assertEqual(cell(section, 19, dq.OTHER), (5, 5, 100.0))
        self.assertEqual(cell(section, 19, dq.OTHER, entity="LE-B"), (2, 2, 100.0))
        self.assertFalse(line(section, 19, dq.OTHER)["in_schema"])
        self.assertEqual(cell(section, 33, dq.OTHER), (6, 11, 54.5))
        self.assertEqual(cell(section, 33, "homo"), (3, 11, 27.3))       # in three cases: listed
        self.assertEqual(cell(section, 33, "hemi"), (2, 11, 18.2))       # a value of the schema: always listed
        # the file of an LE has the lines of all LEs: none of them shows such a value either
        self.assertNotIn("TAN-", json.dumps(evaluation.section(entities=[dq.TOTAL, "LE-A"]), ensure_ascii=False))
        # submission types: from three cases on, not from three submissions of one case
        odd = [row(submission(f"o{i}", "resend"), patient=f"o{i}", site=("LE-A", "LE-B")[i % 2]) for i in range(3)]
        odd += [row(submission(f"s{i}", "secret-type", date=f"2026-03-0{i + 2}"), patient="o0") for i in range(4)]
        section = evaluate(odd)
        self.assertEqual((cell(section, 6, "resend"), cell(section, 6, dq.OTHER)), ((3, 7, 42.9), (4, 7, 57.1)))
        self.assertNotIn("secret-type", json.dumps(section))
        # ... counted in the period of the submissions, also if their cases belong to an earlier period
        later = [r for i in range(3) for r in (row(submission(f"i{i}", date="2026-03-10"), patient=f"l{i}", site=("LE-A", "LE-B")[i % 2]),
                                                row(submission(f"r{i}", "resend", date="2026-05-10"), patient=f"l{i}", site=("LE-A", "LE-B")[i % 2]))]
        self.assertEqual(cell(evaluate(later, "2026-04-01", "2026-07-01"), 6, "resend"), (3, 3, 100.0))
        quarters = dq.run(Rows(later), resolution=dq.QUARTER)
        self.assertEqual(cell(quarters.section("2026-Q2"), 6, "resend"), (3, 3, 100.0))
        self.assertEqual(cell(quarters.section(), 6, "resend"), (3, 6, 50.0))

    def test_a_value_that_reads_like_a_special_line_stays_a_value(self):
        # a site writes "(fehlt)" into the field: that is a value the schema doesn't know, not a missing field
        cases = [rd_case(dq.MISSING)] * 3 + [rd_case(dq.OTHER)] * 3 + [{"diagnosisRd": {}}]
        section = evaluate([row(submission(f"t{i}", case=c), patient=f"p{i}", site=("LE-A", "LE-B")[i % 2]) for i, c in enumerate(cases)])
        self.assertEqual(cell(section, 19, dq.MISSING), (1, 7, 14.3))
        self.assertEqual(cell(section, 19, '"(fehlt)"'), (3, 7, 42.9))
        literal = line(section, 19, '"(fehlt)"')
        self.assertEqual((literal["special"], literal["in_schema"]), (None, False))
        # a literal of the pooled line is longer than 24 characters: pooled itself, never a line of its own
        self.assertFalse([r for r in section["rows"] if r["sheet_row"] == 19 and r["item"] == f'"{dq.OTHER}"'])
        self.assertEqual(cell(section, 19, dq.OTHER), (3, 7, 42.9))

    def test_only_simple_and_short_values_of_the_export_are_shown(self):
        cases = [rd_case({"name": "a patient"}), rd_case(["x"])] + [rd_case("free text " * 10)] * 3 + [rd_case(3)] * 3 + [rd_case(" ")] * 3
        section = evaluate([row(submission(f"t{i}", case=c), patient=f"p{i}", site=("LE-A", "LE-B")[i % 2]) for i, c in enumerate(cases)])
        self.assertEqual(cell(section, 19, dq.NOT_SIMPLE), (2, 11, 18.2))
        self.assertEqual(cell(section, 19, dq.OTHER), (3, 11, 27.3))            # longer than 24 characters: pooled
        self.assertNotIn("free text", json.dumps(section))
        self.assertEqual(cell(section, 19, "3")[0], 3)
        self.assertEqual(cell(section, 19, "(leer)")[0], 3)
        self.assertNotIn("a patient", json.dumps(section, ensure_ascii=False))
        self.assertIsNone(line(section, 19, dq.NOT_SIMPLE)["in_schema"])

    def test_values_of_lists_count_once_per_element(self):
        studies = {"recommendedStudies": [{"evidenceLevelDetails": ["is", "Z", "Z"]}, {"evidenceLevelDetails": []}, {}]}
        section = evaluate([row(onco("t1", plan=studies))])
        self.assertEqual([cell(section, 95, v)[0] for v in ("is", "Z", "iv", dq.EMPTY_LIST, dq.MISSING)], [1, 1, 0, 1, 1])
        self.assertEqual(cell(section, 95, "Z"), (1, 3, 33.3))
        self.assertEqual(line(section, 95, "Z")["base_label"], "Studienempfehlungen")

    def test_distributions_per_case(self):
        def molecular(n_small, n_cnv):
            return {"smallVariants": [{}] * n_small, "copyNumberVariants": [{}] * n_cnv}
        rows = [row(submission(f"t{i}", molecular=molecular(*n)), patient=f"p{i}")
                for i, n in enumerate([(0, 0), (1, 0), (2, 1), (4, 0), (9, 1)])]
        rows.append(row(submission("t9"), patient="p9"))        # without molecular: not in the base
        section = evaluate(rows)
        expected = {dq.AT_LEAST_ONE: (4, 5, 80.0), dq.SUM: (18, 5, None), "Mittelwert": (3.6, 5, None), "Median": (3, 5, None),
                    "1. Quartil": (1, 5, None), "3. Quartil": (4, 5, None), "Minimum": (0, 5, None), "Maximum": (10, 5, None)}
        for item, values in expected.items():
            self.assertEqual(cell(section, 27, item), values, item)
        self.assertEqual(line(section, 27, "Median")["level"], "Fall")
        self.assertEqual(line(section, 27, "Median")["base_label"], "RD-Fälle mit Erstmeldung im Zeitraum und molecular")
        # by type
        self.assertEqual(cell(section, 28, dq.SUM, "Varianten je Fall: smallVariants")[0], 16)
        self.assertEqual(cell(section, 28, "Maximum", "Varianten je Fall: copyNumberVariants")[0], 1)
        self.assertEqual(cell(section, 28, dq.AT_LEAST_ONE, "Varianten je Fall: structuralVariants"), (0, 5, 0.0))
        # without any unit
        self.assertEqual(cell(section, 41, "Median"), (None, 0, None))

    def test_distributions_per_recommendation_and_follow_up(self):
        plan = {"carePlanRd": {"studyRecommended": True},
                "recommendedStudies": [{"variants": ["v1", "v2"]}, {"variants": []}, {}],
                "recommendedTherapies": [{"type": "causal"}]}
        follow_ups = {"followUpRds": [{"followUpDate": "2026-05-01", "phenotypes": [{"change": "improved"}, {"change": "odd"}]},
                                      {"followUpDate": "2026-08-01", "phenotypes": []}]}
        section = evaluate([row(submission("t1", plan=plan, followUp=follow_ups)), row(submission("t2"), patient="p2")])
        self.assertEqual(cell(section, 37, dq.SUM), (3, 1, None))        # recommendations per case: of the cases with a plan
        self.assertEqual(cell(section, 41, "Maximum"), (1, 1, None))
        self.assertEqual(cell(section, 40, dq.AT_LEAST_ONE, level="Empfehlung"), (1, 3, 33.3))
        self.assertEqual(cell(section, 40, "Maximum", level="Empfehlung"), (2, 3, None))
        self.assertEqual(line(section, 40, "Maximum")["base_label"], "Studienempfehlungen")
        self.assertEqual(cell(section, 40, dq.PRESENT), (1, 3, 33.3))
        self.assertEqual(cell(section, 44, dq.AT_LEAST_ONE), (1, 2, 50.0))    # follow-ups per case: of all cases
        self.assertEqual(cell(section, 44, dq.SUM)[0], 2)
        self.assertEqual(cell(section, 45, "Mittelwert"), (1, 2, None))     # HPO terms per follow-up entry
        self.assertEqual(line(section, 45, "Mittelwert")["level"], "Follow-up-Eintrag")
        self.assertEqual(cell(section, 46, "improved"), (1, 2, 50.0))
        self.assertEqual(cell(section, 46, dq.OTHER), (1, 2, 50.0))      # "odd": a value of one case isn't listed

    def test_fill_rate_per_variant_and_per_case(self):
        def variants(*genes):
            return {"smallVariants": [{"genes": g, "cdnaChange": "c.1A>T"} for g in genes[:-1]],
                    "structuralVariants": [{"genes": genes[-1], "description": "46,XX"}]}
        rows = [
            row(submission("t1", molecular=variants([{"code": "HGNC:1"}], [], [{"code": "HGNC:2"}])), patient="p1"),
            row(submission("t2", molecular=variants([], None)), patient="p2"),
            row(submission("t3", molecular={"smallVariants": []}), patient="p3"),      # without variants: in no base
        ]
        section = evaluate(rows)
        self.assertEqual(cell(section, 29, dq.PRESENT, level="Variante"), (2, 5, 40.0))
        self.assertEqual(cell(section, 29, dq.PRESENT_ANY, level="Fall"), (1, 2, 50.0))
        self.assertEqual(line(section, 29, dq.PRESENT_ANY)["base_label"], "Fälle, die Varianten haben")
        self.assertEqual(cell(section, 30, dq.PRESENT), (3, 5, 60.0))
        self.assertEqual(cell(section, 30, dq.PRESENT_ANY), (2, 2, 100.0))
        # ISCN description: of the structural variants
        self.assertEqual(cell(section, 36, dq.PRESENT), (2, 2, 100.0))
        # enum fields of the variants: the values and the fill rate
        self.assertEqual(cell(section, 33, dq.MISSING), (5, 5, 100.0))
        self.assertEqual(cell(section, 33, dq.PRESENT_ANY), (0, 2, 0.0))

    def test_complex_biomarkers_per_case(self):
        rows = [
            row(onco("t1", molecular={"smallVariants": [{}, {}, {}], "complexBiomarkers": [{"tmb": 0, "hrdHigh": False}, {"ploidy": 2}]}),
                patient="p1"),
            row(onco("t2", molecular={"smallVariants": [{}]}), patient="p2"),
            row(onco("t3"), patient="p3"),        # without molecular: not in the base
        ]
        section = evaluate(rows)
        for sheet_row, n in ((83, 1), (84, 1), (85, 1), (86, 0), (87, 0)):
            self.assertEqual(cell(section, sheet_row, dq.PRESENT), (n, 2, n * 50.0), sheet_row)
            self.assertEqual(line(section, sheet_row, dq.PRESENT)["level"], "Fall")
        self.assertEqual(line(section, 84, dq.PRESENT)["base_label"], "Onkologie-Fälle mit Erstmeldung im Zeitraum und molecular")
        self.assertEqual(cell(section, 74, dq.PRESENT), (2, 3, 66.7))

    def test_research_consents_of_the_initial_submission(self):
        def consents(*entries):
            return {"researchConsents": list(entries)}
        scope = {"schemaVersion": "2026.0.1", "presentationDate": "2026-01-05", "scope": {"resourceType": "Consent"}}
        rows = [
            row(submission("t1", **consents(scope)), patient="p1"),
            # corrected later: the state of the initial submission counts
            row(submission("t2", "correction", date="2026-04-01", **consents()), patient="p1"),
            row(submission("t3", **consents({"presentationDate": "2026-01-05",
                                             "noScopeJustification": "patient refuses to sign consent"})), patient="p2"),
            row(submission("t4", **consents({"schemaVersion": "0.9", "noScopeJustification": "other"}, {})), patient="p3"),
            row(submission("t5"), patient="p4"),
        ]
        section = evaluate(rows)
        per_initial = "researchConsents[].presentationDate"
        self.assertEqual(cell(section, 11, dq.PRESENT, per_initial), (2, 4, 50.0))
        self.assertEqual(line(section, 11, dq.PRESENT, per_initial)["base_label"],
                         "Fälle mit Erstmeldung im Zeitraum (Stand der Erstmeldung)")
        # and at its own level: of the consent entries, and of the initial submissions that have entries
        self.assertEqual(cell(section, 11, dq.PRESENT, per_initial + " je Eintrag"), (2, 4, 50.0))
        self.assertEqual(cell(section, 11, dq.PRESENT_ANY), (2, 3, 66.7))
        self.assertEqual(cell(section, 12, "2026.0.1"), (1, 4, 25.0))
        self.assertEqual(cell(section, 12, dq.OTHER), (1, 4, 25.0))
        self.assertEqual(cell(section, 12, dq.MISSING), (2, 4, 50.0))
        self.assertEqual([cell(section, 13, v) for v in (dq.SCOPE, dq.JUSTIFIED, dq.NEITHER)],
                         [(1, 4, 25.0), (2, 4, 50.0), (1, 4, 25.0)])
        self.assertEqual(cell(section, 14, "patient refuses to sign consent"), (1, 3, 33.3))
        self.assertEqual(cell(section, 14, dq.OTHER), (1, 3, 33.3))
        self.assertEqual(cell(section, 14, dq.MISSING), (1, 3, 33.3))
        self.assertEqual(line(section, 14, dq.OTHER)["base_label"], "researchConsents-Einträge ohne scope (Stand der Erstmeldung)")

    def test_board_dates_and_the_span_between_them(self):
        def case(tan, patient, first, second, disease="rare"):
            plan = {"carePlanRd" if disease == "rare" else "carePlanOd": {"molecularBoardDecisionDate": second}} if second else None
            parts = {"plan": plan} if plan else {}
            return row(submission(tan, disease=disease, molecularBoardDecisionDate=first, **parts), patient=patient)
        rows = [case("t1", "p1", "2026-01-10", "2026-01-10"), case("t2", "p2", "2026-01-10", "2026-02-09", "oncological"),
                case("t3", "p3", "2026-01-10", "2026-07-10"), case("t4", "p4", "2026-01-10", "2026-01-01"),
                case("t5", "p5", "2026-01-10", None), case("t6", "p6", None, "2026-01-01"), case("t7", "p7", "x", None)]
        section = evaluate(rows)
        self.assertEqual([cell(section, 15, v)[0] for v in dq.BOARDS], [4, 1, 1, 1])
        self.assertEqual(cell(section, 15, dq.BOARDS[0]), (4, 7, 57.1))
        classes = {v: cell(section, 15, v) for v in [name for _, name in dq.SPANS] + [dq.SPAN_LONG]}
        self.assertEqual([n for n, _, _ in classes.values()], [1, 1, 0, 1, 0, 0, 1])
        self.assertEqual(classes[dq.SPAN_LONG], (1, 4, 25.0))
        days = "Zeitspanne Board 1 bis Board 2 (Tage)"
        self.assertEqual([cell(section, 15, v, days)[0] for v in ("Minimum", "Median", "Maximum")], [-9, 15, 181])
        self.assertEqual(cell(section, 15, "Median", days)[1], 4)
        self.assertFalse([r for r in section["rows"] if r["name"] == days and r["item"] in (dq.SUM, dq.AT_LEAST_ONE)])

    def test_rd_diagnosis_fields(self):
        orpha = {"system": dq.ORPHANET, "code": "ORPHA:1"}
        icd, alpha = {"system": "icd", "code": "G12"}, {"system": "alpha", "code": "I1"}
        rows = [
            row(submission("t1", case=rd_case(symptomOnsetDate="2019-04", diagnoses=[orpha, icd, alpha])), patient="p1"),
            row(submission("t2", case=rd_case(symptomOnsetDate="1800-01", diagnoses=[icd, alpha], noMatchingCodeExists=True)), patient="p2"),
            row(submission("t3", case=rd_case(symptomOnsetDate="April 2019", diagnoses=[icd], noMatchingCodeExists=False)), patient="p3"),
            row(submission("t4", case=rd_case(diagnoses=[icd, {"system": dq.ORPHANET}])), patient="p4"),
        ]
        section = evaluate(rows)
        self.assertEqual([cell(section, 18, v)[0] for v in dq.ONSET + (dq.MISSING,)], [1, 1, 1, 1])
        self.assertEqual(cell(section, 23, "true", "no matching code exists"), (1, 4, 25.0))
        without = "no matching code exists, ohne Orpha-Code"
        self.assertEqual([cell(section, 23, v, without) for v in ("true", "false", dq.MISSING)],
                         [(1, 3, 33.3), (1, 3, 33.3), (1, 3, 33.3)])
        self.assertEqual(cell(section, 23, "true", "no matching code exists, weniger als drei Codesysteme"), (1, 3, 33.3))

    def test_death_date_against_vital_status_per_entry_and_per_case(self):
        def follow_ups(*entries):
            return {"followUpRds": [{"followUpDate": f"2026-0{i + 1}-01", **e} for i, e in enumerate(entries)]}
        living, dead = {"vitalStatus": "living"}, {"vitalStatus": "deceased", "deathDate": "2026-05"}
        rows = [
            row(submission("t1", followUp=follow_ups(living, dead)), patient="p1"),
            row(submission("t2", followUp=follow_ups(living, {"vitalStatus": "deceased"})), patient="p2"),
            row(submission("t3", followUp=follow_ups({"vitalStatus": "living", "deathDate": "2026-05"}, {})), patient="p3"),
            row(submission("t4"), patient="p4"),
        ]
        section = evaluate(rows)
        self.assertEqual([cell(section, 48, v)[0] for v in dq.DEATH], [1, 2, 1, 1, 1])
        self.assertEqual(cell(section, 48, dq.DEATH[0]), (1, 6, 16.7))
        self.assertEqual([cell(section, 48, v) for v in dq.DEATH_CASE], [(1, 3, 33.3), (2, 3, 66.7)])
        self.assertEqual(line(section, 48, dq.DEATH_CASE[0])["level"], "Fall")
        # oncology: the same for followUpOds
        entries = {"followUpOds": [{"vitalStatus": "deceased", "deathDate": "2026-05-02", "lastContactDate": "2026-05-01"}]}
        section = evaluate([row(onco("t1", followUp=entries))])
        self.assertEqual(cell(section, 103, dq.DEATH[0]), (1, 1, 100.0))
        self.assertEqual(cell(section, 103, dq.DEATH_CASE[0]), (1, 1, 100.0))
        self.assertEqual(cell(section, 103, dq.PRESENT, "deathDate"), (1, 1, 100.0))
        self.assertEqual(cell(section, 102, dq.PRESENT), (1, 1, 100.0))

    def test_tnm_triad_and_additional_classification(self):
        def diagnosis(tnm=None, key=None):
            d = {}
            if tnm is not None:
                d["tnmClassifications"] = [{"code": "1", "display": f"{t} (UICC)"} for t in tnm]
            if key:
                d["additionalClassification"] = [{"system": "FIGO", "key": key}]
            return {"diagnosisOd": d}
        cases = [diagnosis(("cT2", "cN1", "cM0"), "IIb"), diagnosis(("pTis", "pNX", "cM1a")), diagnosis(("cT2", "cN1")),
                 diagnosis((), "III"), diagnosis()]
        section = evaluate([row(onco(f"t{i}", case=c), patient=f"p{i}") for i, c in enumerate(cases)])
        self.assertEqual([cell(section, 59, v) for v in dq.TNM], [(2, 5, 40.0), (1, 5, 20.0), (2, 5, 40.0)])
        self.assertEqual([cell(section, 60, v)[0] for v in dq.TNM_OR_KEY], [1, 2, 1, 1])
        # text or code instead of display
        tnm = [{"text": "ypT1a"}, {"code": "N0"}, {"display": "M1 (Fernmetastasen)"}]
        section = evaluate([row(onco("t1", case={"diagnosisOd": {"tnmClassifications": tnm}}))])
        self.assertEqual(cell(section, 59, dq.TNM[0]), (1, 1, 100.0))

    def test_oncology_variants_by_type(self):
        molecular = {"smallVariants": [{"genomicSource": "somatic"}, {"genomicSource": "germline"}],
                     "copyNumberVariants": [{"genomicSource": "somatic"}],
                     "structuralVariants": [{"genomicSource": "somatic", "description": "t(9;22)"}, {}],
                     "expressionVariants": [{}, {}, {}], "complexBiomarkers": [{}], "sbsSignatures": [{"name": ["SBS1"]}, {}]}
        prior = [{"type": "panel", "simpleVariants": [{}, {}], "complexVariants": ["x"]}, {"type": "exome"}]
        section = evaluate([row(onco("t1", molecular=molecular, case={"diagnosisOd": {}, "priorDiagnostics": prior}))])
        self.assertEqual(cell(section, 72, dq.SUM)[0], 8)        # the four lists of variants
        sums = {v: cell(section, 73, dq.SUM, f"Einträge je Fall: {v}")[0]
                for v in dq.ONCO_VARIANTS + ("complexBiomarkers", "sbsSignatures")}
        self.assertEqual(list(sums.values()), [2, 1, 2, 3, 1, 2])
        self.assertEqual(cell(section, 75, "germline", "genomicSource: smallVariants"), (1, 2, 50.0))
        self.assertEqual(cell(section, 75, dq.MISSING, "genomicSource: structuralVariants"), (1, 2, 50.0))
        self.assertEqual(cell(section, 82, dq.PRESENT), (1, 2, 50.0))
        self.assertEqual(cell(section, 64, dq.SUM)[0], 3)
        self.assertEqual(cell(section, 63, "panel"), (1, 2, 50.0))

    def test_oncology_fields_of_the_schema_formerly_listed_as_not_in_the_datenkranz(self):
        follow_ups = {"followUpOds": [
            {"followUpDate": "2026-06-01", "phenotypes": [{"code": "HP:1", "change": "improved"}, {"change": "newlyAdded"}],
             "preventiveMeasures": [{"preventiveMeasureResult": "noFindings"}, {"preventiveMeasureResult": "benign"}, {}]},
            {"followUpDate": "2026-09-01"}]}
        rows = [
            row(onco("t1", case={"diagnosisOd": {"diagnosticAssessment": "confirmedGeneticDiagnosis"}},
                     plan={"preventiveMeasures": [{"type": "a"}, {"type": "b"}]}, followUp=follow_ups), patient="p1"),
            row(onco("t2", case={"diagnosisOd": {}}), patient="p2"),
        ]
        section = evaluate(rows)
        # case.diagnosisOd.diagnosticAssessment: a case of an export without the field is missing
        self.assertEqual(cell(section, 62, "confirmedGeneticDiagnosis"), (1, 2, 50.0))
        self.assertEqual(cell(section, 62, dq.MISSING), (1, 2, 50.0))
        # preventiveMeasures of the plan and of the follow-ups
        self.assertEqual(cell(section, 109, dq.SUM)[:2], (2, 1))
        self.assertEqual([cell(section, 109, v) for v in ("noFindings", "malignoma", dq.OTHER, dq.MISSING)],
                         [(1, 3, 33.3), (0, 3, 0.0), (1, 3, 33.3), (1, 3, 33.3)])
        # followUpOds[].phenotypes
        self.assertEqual(cell(section, 99, dq.PRESENT, "phenotypes"), (1, 2, 50.0))
        self.assertEqual(cell(section, 99, dq.PRESENT, "phenotypes[].code"), (1, 2, 50.0))
        self.assertEqual(cell(section, 100, "improved"), (1, 2, 50.0))
        self.assertFalse([r for r in section["rows"] if r["sheet_row"] in (62, 109) and r["kind"] == dq.NOT_AVAILABLE])

    def test_lines_for_what_the_datenkranz_cannot_answer(self):
        section = evaluate([row(onco("t1", case={"diagnosisOd": {"topography": {"code": "C34.1"}, "mainDiagnosis": {"code": "C34"}}}))])
        unavailable = [r for r in section["rows"] if r["kind"] == dq.NOT_AVAILABLE]
        self.assertEqual([r["sheet_row"] for r in unavailable], [52, 58])
        self.assertTrue(all(r["values"] is None and r["note"].startswith("nicht berechenbar") for r in unavailable))
        self.assertEqual(cell(section, 58, dq.TOPOGRAPHY[0]), (1, 1, 100.0))
        self.assertEqual(cell(section, 52, dq.PRESENT, "mainDiagnosis.code"), (1, 1, 100.0))
        self.assertEqual(cell(section, 52, dq.PRESENT, "mainDiagnosis.version"), (0, 1, 0.0))


class MarkTests(unittest.TestCase):
    """What a line is, for programs: query_id, fields, special, stat, per_case, in_schema"""

    def section(self):
        molecular = {"smallVariants": [{"zygosity": "hemi", "genes": [{"code": "HGNC:1"}]}, {"zygosity": ["x"]}, {}]}
        plan = {"recommendedStudies": [{"evidenceLevelDetails": []}]}
        rows = [row(submission(f"t{i}", case=rd_case("quadGenome"), molecular=molecular), patient=f"p{i}", site=("LE-A", "LE-B")[i % 2]) for i in range(3)]
        rows += [row(submission("t5", case=rd_case("octoGenome")), patient="p5"), row(submission("t4"), patient="p4"),
                 row(submission("t8", case=rd_case("octoGenome")), patient="p8"),
                 row(submission("t9", "correction", case=rd_case("octoGenome")), patient="p8"),
                 row(submission("t6", "correction", case=rd_case("duoGenome")), patient="p8"),
                 row(onco("t7", plan=plan), patient="p7")]
        return evaluate(rows)

    def test_every_line_has_the_marks(self):
        section = self.section()
        self.assertEqual(section["format"], 2)
        for r in section["rows"]:
            self.assertTrue({"query_id", "special", "stat", "per_case", "in_schema"} <= set(r), r)
            self.assertIsInstance(r["fields"], list)
            self.assertEqual(r["key"], f"{r['query_id']}|{r['level']}|{r['item']}")
            self.assertLessEqual(sum(x is not None for x in (r["special"], r["stat"], r["in_schema"])), 1 + (r["special"] == "other"), r)
        self.assertEqual(len({r["key"] for r in section["rows"]}), len(section["rows"]))
        self.assertEqual(line(section, 29, dq.PRESENT)["fields"], ["molecular.smallVariants[].genes[].code",
                         "molecular.copyNumberVariants[].genes[].code", "molecular.structuralVariants[].genes[].code"])

    def test_special_lines_and_values_of_the_schema(self):
        section = self.section()

        def marks(sheet_row, item, name=None):
            r = line(section, sheet_row, item, name)
            return r["special"], r["in_schema"]
        self.assertEqual(marks(19, "trioGenome"), (None, True))
        self.assertEqual(marks(19, "quadGenome"), (None, False))                # in three cases: a value the schema hasn't
        self.assertEqual(marks(19, dq.OTHER), ("other", False))                  # rare values, pooled
        self.assertEqual(marks(19, dq.MISSING), ("missing", None))
        self.assertEqual(marks(33, dq.NOT_SIMPLE), ("not_simple", None))
        self.assertEqual(marks(95, dq.EMPTY_LIST), ("empty_list", None))
        self.assertEqual(marks(7, dq.NO_CHANGE), ("no_change", None))
        self.assertEqual(marks(7, "case.diagnosisRd.diagnosticExtent"), (None, None))     # a field without a list of values
        self.assertEqual(marks(6, "initial"), (None, True))
        self.assertEqual(marks(52, "nicht verfügbar"), ("not_available", None))
        self.assertEqual(marks(5, dq.WHOLE), (None, None))
        empty = evaluate([row(submission("t1"))])
        self.assertEqual(line(empty, 7, dq.NO_CHANGES)["special"], "no_changes")
        # a field that can't be read
        original = dq.onset
        self.addCleanup(setattr, dq, "onset", original)
        dq.onset = lambda state: 1 / 0
        self.assertEqual(line(evaluate([row(submission("t1"))]), 18, dq.NOT_READABLE)["special"], "not_readable")

    def test_statistics_and_fill_rate_lines(self):
        section = self.section()
        stats = [(r["item"], r["stat"]) for r in section["rows"] if r["sheet_row"] == 27]
        self.assertEqual(stats, [(dq.AT_LEAST_ONE, "at_least_one"), (dq.SUM, "sum"), ("Mittelwert", "mean"), ("Median", "median"),
                                 ("1. Quartil", "q1"), ("3. Quartil", "q3"), ("Minimum", "min"), ("Maximum", "max")])
        days = [r["stat"] for r in section["rows"] if r["name"] == "Zeitspanne Board 1 bis Board 2 (Tage)"]
        self.assertEqual(days, ["mean", "median", "q1", "q3", "min", "max"])
        fill = [(r["level"], r["per_case"], r["stat"], r["special"]) for r in section["rows"] if r["sheet_row"] == 29]
        self.assertEqual(fill, [("Variante", False, None, None), ("Fall", True, None, None)])
        self.assertFalse([r for r in section["rows"] if r["kind"] != dq.FILL and r["per_case"]])
        self.assertFalse([r for r in section["rows"] if r["kind"] != dq.DIST and r["stat"]])

    def test_query_ids_are_stable_and_the_same_in_every_use_case(self):
        ids = [f.id for f in dq.fields()]
        self.assertEqual(len(set(ids)), len(ids))
        self.assertEqual([f.id for f in dq.fields() if f.row == 23], [
            "23.enum.case.diagnosisRd.noMatchingCodeExists", "23.enum.case.diagnosisRd.noMatchingCodeExists#2",
            "23.enum.case.diagnosisRd.noMatchingCodeExists#3"])
        self.assertEqual([f.id for f in dq.fields() if f.row in (5, 7, 29)], [
            "5.period.metaData.submission.date", "7.changes.-", "29.fill.molecular.smallVariants[].genes[].code"])
        by_use_case = [{f.name: f.id for f in dq.Evaluation(diseases=d).fields if f.section == "Metadaten"} for d in (dq.RARE, dq.ONCO, None)]
        self.assertEqual(by_use_case[0], by_use_case[1])
        self.assertEqual(by_use_case[0], by_use_case[2])
        # the id of a line doesn't depend on the other queries of the result, as its index did
        rare, both = dq.Evaluation(diseases=dq.RARE).section(), dq.Evaluation().section()
        self.assertTrue({r["key"] for r in rare["rows"]} <= {r["key"] for r in both["rows"]})


class RobustnessTests(unittest.TestCase):
    """Malformed submissions are counted as far as they can be read; they never stop the evaluation of the others"""

    def test_objects_and_lists_of_another_type(self):
        good = row(onco("t0", case={"diagnosisOd": {"grading": "1"}}), patient="p0")
        bad = [
            onco("t1", case={"diagnosisOd": "unknown"}),
            onco("t2", case="x", molecular="y", plan=[1], followUp="z"),
            onco("t3", case={"diagnosisOd": {"tnmClassifications": "T1", "additionalClassification": [None, "x"]}},
                 followUp={"followUpOds": [None, "x", {"vitalStatus": "living"}]}),
            submission("t4", case={"diagnosisRd": "unknown"}),
            submission("t5", case={"diagnosisRd": {"diagnoses": [{"system": {"a": 1}, "code": "1"}, "x", None]}}),
            {"metaData": {"submission": "broken"}},
            {"metaData": "broken"},
            "broken",
        ]
        rows = [good] + [{"site": "LE-A", "useCase": "MTB", "patient": f"p{i + 1}", "episodeOfCare": "e", "submittedAt": None,
                          "content": c} for i, c in enumerate(bad)]
        section = evaluate(rows)
        self.assertEqual(cell(section, 4, dq.WITH_INITIAL)[0], 6)
        self.assertEqual(cell(section, 4, dq.WITHOUT_INITIAL)[0], 3)
        self.assertEqual(cell(section, 57, "1"), (1, 4, 25.0))
        self.assertEqual(cell(section, 60, dq.TNM_OR_KEY[3]), (4, 4, 100.0))
        # every element of a list is a unit, also one that is no object: the lines of a list agree on its base
        self.assertEqual(cell(section, 97, dq.SUM)[0], 3)
        self.assertEqual(cell(section, 101, dq.MISSING), (2, 3, 66.7))
        self.assertEqual(cell(section, 103, dq.DEATH[4]), (2, 3, 66.7))
        self.assertEqual(cell(section, 23, dq.MISSING, "no matching code exists, ohne Orpha-Code"), (2, 2, 100.0))

    def test_a_field_that_cannot_be_read_does_not_stop_the_run(self):
        original = dq.onset
        self.addCleanup(setattr, dq, "onset", original)
        dq.onset = lambda state: 1 / 0
        section = evaluate([row(submission("t1", case=rd_case())), row(submission("t2", case=rd_case()), patient="p2")])
        self.assertEqual(cell(section, 18, dq.NOT_READABLE), (2, 2, 100.0))
        self.assertEqual(cell(section, 19, "trioGenome"), (2, 2, 100.0))

    def test_a_value_of_the_export_cannot_be_taken_for_the_base(self):
        rows = [row(submission("t1", case=rd_case("trioGenome"))), row(submission("t2", case=rd_case("(Basis)")), patient="p2")]
        self.assertEqual(cell(evaluate(rows), 19, "trioGenome"), (1, 2, 50.0))

    def test_without_site_the_submitter_belongs_to_the_episode(self):
        # the same patient and episode ids at two LEs of an export without site: two cases, not one
        rows = [row(submission("t1", submitter="ID-A", case=rd_case("singleGenome")), site=None),
                row(submission("t2", submitter="ID-B", case=rd_case("duoGenome")), site=None)]
        section = evaluate(rows)
        self.assertEqual(cell(section, 4, dq.WITH_INITIAL), (2, 2, 100.0))
        self.assertEqual(cell(section, 19, "singleGenome", entity="ID-A"), (1, 1, 100.0))
        self.assertEqual(cell(section, 19, "duoGenome", entity="ID-B"), (1, 1, 100.0))


class NamedFieldTests(unittest.TestCase):
    """A fill rate counts the field the line names, not the list that would hold it"""

    def test_an_empty_element_does_not_fill_the_field(self):
        molecular = {"smallVariants": [{"genes": [{}], "acmgCriteria": [{"modifier": "pm"}]},
                                       {"genes": [{}, {"code": "HGNC:1"}], "acmgCriteria": [{"value": "PM2"}]}]}
        plan = {"recommendedStudies": [{"variants": [""]}, {"variants": ["v1"]}]}
        section = evaluate([row(submission("t1", molecular=molecular, plan=plan))])
        self.assertEqual(cell(section, 29, dq.PRESENT), (1, 2, 50.0))
        self.assertEqual(cell(section, 32, dq.PRESENT, "ACMG Class criteria: acmgCriteria"), (1, 2, 50.0))
        self.assertEqual(cell(section, 40, dq.PRESENT), (1, 2, 50.0))
        self.assertEqual(line(section, 29, dq.PRESENT)["fields"][0], "molecular.smallVariants[].genes[].code")
        therapies = [{"substances": [{}]}, {"substances": [{"code": {"system": "atc"}, "name": "A"}]},
                     {"substances": [{"code": {"code": "L01"}}]}]
        follow_ups = {"followUpOds": [{"therapies": therapies, "additionalDiagnoses": [{}], "phenotypes": [{}]},
                                      {"additionalDiagnoses": [{"code": "C34"}], "phenotypes": [{"change": "improved"}]}]}
        case = {"diagnosisOd": {"additionalClassification": [{}], "tnmClassifications": [{}]},
                "priorProcedures": [{"substances": [{"code": {}}, {"code": {"code": "L01"}, "name": "A"}]}]}
        plan = {"recommendedSystemicTherapies": [{"evidenceLevelDetails": [""]}, {"evidenceLevelDetails": ["R"]}]}
        section = evaluate([row(onco("t1", case=case, followUp=follow_ups, plan=plan))])
        self.assertEqual(cell(section, 105, dq.PRESENT, "substances[].code"), (1, 3, 33.3))
        self.assertEqual(cell(section, 105, dq.PRESENT, "substances[].name"), (1, 3, 33.3))
        self.assertEqual(cell(section, 98, dq.PRESENT), (1, 2, 50.0))
        self.assertEqual(cell(section, 99, dq.PRESENT, "phenotypes"), (1, 2, 50.0))
        self.assertEqual(cell(section, 90, dq.PRESENT), (1, 2, 50.0))
        self.assertEqual(cell(section, 68, dq.SUM)[0], 1)
        self.assertEqual(cell(section, 69, dq.SUM)[0], 1)
        self.assertEqual(cell(section, 60, dq.TNM_OR_KEY[3]), (1, 1, 100.0))      # an empty entry is neither TNM nor a key

    def test_the_orpha_code_as_the_matrix_reads_it(self):
        def case(*codings):
            return rd_case(diagnoses=[{"system": "icd", "code": "G12"}, *codings])
        rows = [row(submission("t1", case=case({"system": dq.ORPHANET, "code": "ORPHA:558"})), patient="p1"),
                row(submission("t2", case=case({"system": dq.ORPHANET, "code": "unknown"})), patient="p2"),
                row(submission("t3", case=case()), patient="p3")]
        section = evaluate(rows)
        self.assertEqual(cell(section, 23, dq.MISSING, "no matching code exists, ohne Orpha-Code"), (2, 2, 100.0))


class ChangeTests(unittest.TestCase):

    def test_changes_of_corrections_and_additions(self):
        rows = [
            row(submission("t1", case=rd_case("trioGenome", libraryType="wgs"), date="2025-01-01")),
            # the test is no baseline
            row(submission("t2", "test", case=rd_case("duoGenome"))),
            row(submission("t3", "correction", case=rd_case("singleGenome", libraryType="wgs"))),
            row(submission("t4", "addition", date="2026-03-02", case=rd_case("singleGenome", libraryType="wgs"))),
            row(submission("t5", "correction", case=rd_case()), patient="p2"),
        ]
        section = evaluate(rows, "2026-01-01")
        self.assertEqual(cell(section, 7, "case.diagnosisRd.diagnosticExtent"), (1, 3, 33.3))
        self.assertEqual(cell(section, 7, dq.NO_CHANGE), (1, 3, 33.3))
        self.assertEqual(cell(section, 7, dq.NO_PREVIOUS), (1, 3, 33.3))
        self.assertFalse([r for r in section["rows"] if r["item"] == "metaData.tanC"])

    def test_changes_within_lists(self):
        before = {"smallVariants": [{"zygosity": "hemi", "gene": "A"}, {"zygosity": "homozygous", "gene": "B"}]}
        reordered = {"smallVariants": [{"zygosity": "homozygous", "gene": "B"}, {"zygosity": "hemi", "gene": "A"}]}
        changed = {"smallVariants": [{"zygosity": "homozygous", "gene": "B"}, {"zygosity": "homozygous", "gene": "A"}]}
        rows = [row(submission("t1", molecular=before)), row(submission("t2", "correction", date="2026-03-02", molecular=reordered)),
                row(submission("t3", "correction", date="2026-03-03", molecular=changed))]
        section = evaluate(rows)
        self.assertEqual(cell(section, 7, dq.NO_CHANGE)[0], 1)
        self.assertEqual(cell(section, 7, "molecular.smallVariants[].zygosity")[0], 1)
        self.assertFalse([r for r in section["rows"] if r["item"] == "molecular.smallVariants[].gene"])

    def test_no_corrections(self):
        self.assertEqual(cell(evaluate([row(submission("t1"))]), 7, dq.NO_CHANGES), (0, 0, None))


class OutputTests(unittest.TestCase):

    def run_main(self, rows, *args):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        export = os.path.join(d.name, "export.json")
        with open(export, "w", encoding="utf-8") as f:
            json.dump({"tables": [{"name": "datenkranz", "rows": rows}, {"name": "failures", "rows": [{"tan": "t"}]}]}, f)
        self.assertEqual(dq.main([export, "--output", os.path.join(d.name, "out.csv"), *args]), 0)
        files = {}
        for name in sorted(os.listdir(d.name)):
            if name != "export.json":
                with open(os.path.join(d.name, name), encoding="utf-8-sig", newline="") as f:
                    files[name] = list(csv.reader(f, delimiter=";"))
        return files

    rows = [row(submission("t1", date="2026-03-31", case=rd_case("=1+1"))),
            row(submission("t2", date="2026-04-01", submitter="ID-B", case=rd_case()), site="LE B/1", patient="p2"),
            row(submission("t3", date="2026-04-02", case=rd_case()), patient="p3")]

    def test_main_writes_csv_for_excel(self):
        lines = self.run_main(self.rows)["out.csv"]
        self.assertEqual(lines[0], ["Bereich", "Zeile", "Inhalt", "Datenkranz-Feldname", "Ausleitung an BfArM", "ausgewertetes Feld",
                                    "Ebene", "Bezug", "Wert", "Gesamt", "Gesamt: Basis", "Gesamt: Anteil (%)",
                                    "LE B/1 (ID-B)", "LE B/1 (ID-B): Basis", "LE B/1 (ID-B): Anteil (%)",
                                    "LE-A (ID-A)", "LE-A (ID-A): Basis", "LE-A (ID-A): Anteil (%)", "Bemerkung"])
        self.assertIn(["RD Case", "19", "diagnosisRd", "Diagnostic Extent", "Auswertung (Enum)", "case.diagnosisRd.diagnosticExtent",
                       "Fall", "RD-Fälle mit Erstmeldung im Zeitraum", "trioGenome", "2", "3", "66,7", "1", "1", "100,0",
                       "1", "2", "50,0", ""], lines)
        self.assertEqual(next(l[9:12] for l in lines if l[1] == "19" and l[8] == dq.OTHER), ["1", "3", "33,3"])
        self.assertTrue(lines[-1][-1].startswith("1 Submissions des gesamten Exports konnten nicht"))
        # the rows of the sheet that stay in, and the RD variant fields (29 to 36)
        dropped = {8, 9, 17, 22, 38, 76, 77, 78, 79, 80, 81}
        headings = {1, 2, 3, 16, 49, 50, 51}
        self.assertEqual({int(l[1]) for l in lines[1:] if l[1]}, set(range(1, 110)) - dropped - headings)

    def test_no_output_has_a_case_identifier(self):
        rows = [row(submission(f"TAN-SECRET-{i}", date=f"2026-0{1 + i}-01", case=rd_case()), patient=f"PATIENT-SECRET-{i}",
                    episode=f"EPISODE-SECRET-{i}") for i in range(4)]
        rows += [row(onco(f"TAN-SECRET-{i}", date="2026-05-01"), patient=f"PATIENT-SECRET-{i}", episode=f"EPISODE-SECRET-{i}")
                 for i in range(4, 8)]
        rows.append(row(submission("TAN-SECRET-9", "followup", date="2026-05-02", case=rd_case()), patient="PATIENT-SECRET-9",
                        episode="EPISODE-SECRET-9"))       # an episode without initial submission
        files = self.run_main(rows, "--per-quarter", "--per-le")
        self.assertEqual(list(files), ["out.csv", "out_2026-Q1.csv", "out_2026-Q1_LE-A.csv", "out_2026-Q2.csv",
                                       "out_2026-Q2_LE-A.csv", "out_LE-A.csv"])
        self.assertFalse([s for s in ("PATIENT-SECRET", "EPISODE-SECRET", "TAN-SECRET") if s in json.dumps(files)])

    def test_per_quarter_and_per_le(self):
        files = self.run_main(self.rows, "--per-quarter", "--per-le")
        self.assertEqual(list(files), ["out.csv", "out_2026-Q1.csv", "out_2026-Q1_LE-A.csv", "out_2026-Q2.csv",
                                       "out_2026-Q2_LE-A.csv", "out_2026-Q2_LE_B_1.csv", "out_LE-A.csv", "out_LE_B_1.csv"])

        def trio(name):
            return next(l[9:-1] for l in files[name] if l[1] == "19" and l[8] == "trioGenome")
        self.assertEqual(trio("out_2026-Q2.csv"), ["2", "2", "100,0", "1", "1", "100,0", "1", "1", "100,0"])
        self.assertEqual(trio("out_2026-Q1.csv"), ["0", "1", "0,0", "0", "1", "0,0"])
        # the file of an LE: its columns and those of all LEs
        self.assertEqual(files["out_LE_B_1.csv"][0][9:-1], ["Gesamt", "Gesamt: Basis", "Gesamt: Anteil (%)",
                                                            "LE B/1 (ID-B)", "LE B/1 (ID-B): Basis", "LE B/1 (ID-B): Anteil (%)"])
        self.assertEqual(trio("out_LE_B_1.csv"), ["2", "3", "66,7", "1", "1", "100,0"])
        self.assertEqual(trio("out_2026-Q2_LE-A.csv"), ["2", "2", "100,0", "1", "1", "100,0"])
        self.assertEqual(next(l[8] for l in files["out_2026-Q2.csv"] if l[1] == "5"), "2026-Q2")

    def test_a_text_of_the_export_is_not_read_as_a_formula(self):
        values = ["=1+1", TAB_FORMULA, " -2+3"]
        rows = [row(submission(f"t{i}", case=rd_case(v)), site=("@LE", "LE-B")[i // 3 % 2], patient=f"p{i}") for i, v in enumerate(values * 3)]
        lines = self.run_main(rows)["out.csv"]
        self.assertEqual([l[8] for l in lines if l[1] == "19" and l[9] == "3"], ["'" + TAB_FORMULA, "' -2+3", "'=1+1"])
        self.assertEqual(lines[0][12], "'@LE (ID-A)")
        self.assertEqual(dq.text_cell(""), "")
        self.assertEqual(dq.text_cell("a-b"), "a-b")

    def test_csv_of_a_section_of_the_first_format(self):
        # its paths are one text, not a list
        section = evaluate([row(submission("t1", case=rd_case()))])
        for r in section["rows"]:
            r["fields"] = ", ".join(r["fields"])
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "out.csv")
            dq.write_csv(path, section)
            with open(path, encoding="utf-8-sig", newline="") as f:
                lines = list(csv.reader(f, delimiter=";"))
        self.assertIn("case.diagnosisRd.diagnosticExtent", [l[5] for l in lines])
        self.assertIn("metaData.researchConsents[].scope, metaData.researchConsents[].noScopeJustification", [l[5] for l in lines])

    def test_refuses_two_les_with_the_same_file(self):
        rows = [row(submission("t1"), site="LE/1"), row(submission("t2"), site="LE_1", patient="p2")]
        with self.assertRaises(ValueError):
            dq.output_paths("out.csv", dq.run(Rows(rows)), per_le=True)

    def test_refuses_an_le_named_like_a_period(self):
        # out_2026-Q1.csv would be the file of the LE "2026-Q1" and the file of all LEs for the quarter
        rows = [row(submission("t1", date="2026-02-01"), site="2026-Q1"), row(submission("t2", date="2026-02-01"), patient="p2")]
        evaluation = dq.run(Rows(rows), resolution=dq.QUARTER)
        with self.assertRaises(ValueError):
            dq.output_paths("out.csv", evaluation, per_le=True)
        self.assertEqual(len(dq.output_paths("out.csv", evaluation, per_le=False)), 2)
        paths = [p for p, _, _ in dq.output_paths("out.csv", dq.run(Rows(rows[1:]), resolution=dq.QUARTER), per_le=True)]
        self.assertEqual(paths, ["out.csv", "out_LE-A.csv", "out_2026-Q1.csv", "out_2026-Q1_LE-A.csv"])

    def test_a_changed_export_is_refused(self):
        class Shrinking(Rows):
            def rows(self):
                rows, self._rows = self._rows, self._rows[:1]
                return iter(rows)
        with self.assertRaises(ValueError):
            dq.run(Shrinking([row(submission("t1")), row(submission("t2", "correction"))]))

        class Growing(Rows):       # the second pass has an episode twice: each copy would be a case
            def rows(self):
                rows, self._rows = self._rows, self._rows * 2
                return iter(rows)
        with self.assertRaises(ValueError):
            dq.run(Growing([row(submission("t1"))]))

        class Vanishing(Rows):     # an episode of the first pass is missing in the second
            def rows(self):
                rows, self._rows = self._rows, self._rows[1:]
                return iter(rows)
        with self.assertRaises(ValueError):
            dq.run(Vanishing([row(submission("t1")), row(submission("t2"), patient="p2")]))


if __name__ == "__main__":
    unittest.main()
