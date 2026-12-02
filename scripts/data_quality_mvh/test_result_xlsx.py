import json
import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

import data_quality_mvh as dq
import result_xlsx

NS = {"m": result_xlsx.NS}


def read_xlsx(path):
    """{sheet name: {cell reference: value}} of a workbook, read with the standard library; texts as str"""
    with zipfile.ZipFile(path) as z:
        names = [s.get("name") for s in ET.fromstring(z.read("xl/workbook.xml")).find("m:sheets", NS)]
        sheets = {}
        for n, name in enumerate(names, 1):
            cells = {}
            for c in ET.fromstring(z.read(f"xl/worksheets/sheet{n}.xml")).iter(f"{{{result_xlsx.NS}}}c"):
                if c.get("t") == "inlineStr":
                    cells[c.get("r")] = c.find("m:is/m:t", NS).text or ""
                else:
                    text = c.find("m:v", NS).text
                    cells[c.get("r")] = float(text) if "." in text else int(text)
            sheets[name] = cells
        return sheets


def result(quality=True):
    """A small result as the matrix scripts write it, with a suppressed cell and Rückfragen"""
    entities = ["Gesamt", "LE-A", "LE-B"]

    def values(*cells):
        return {e: {"value": v, "base": b, "percent": p} for e, (v, b, p) in zip(entities, cells)}

    r = {
        "title": "AUSWERTUNG 01.01.2026 - 31.03.2026", "entities": entities,
        "labels": {"Gesamt": "Gesamt", "LE-A": "LE-A (ID-A)", "LE-B": "LE-B <ID & B>"},
        "rows": [
            {"key": "Fälle | Fallzahl", "section": "Fälle", "item": "Fallzahl", "unit": "Anzahl", "base_label": None,
             "values": values((12, None, None), (9, None, None), (3, None, None))},
            {"key": "Orphacode | ohne", "section": "Orphacode", "item": "ohne Orphacode", "unit": "Anzahl", "base_label": "Fälle",
             "values": values((6, 12, 50.0), (4, 9, 44.4), ("<5", 3, None))},
            {"key": "Dauer | Median", "section": "Dauer", "item": "Median", "unit": "Tage", "base_label": None,
             "values": values((41.5, None, None), (40, None, None), (None, None, None))},
        ],
        "problems": [{"le": "LE-A", "problem": "Fall nicht auswertbar", "case": "[\"LE-A\", \"case-key-1\"]", "tan": "TAN-1",
                      "detail": "x"}],
        "notes": ["12 Fälle ausgewertet.", "Zellen < 5 unterdrückt."],
    }
    if quality:
        evaluation = dq.Evaluation()
        # a value the schema doesn't know is listed from three cases at two LEs on
        cases = [("LE-A", "trioGenome")] + [("LE-A", "=1+1"), ("LE-B", "=1+1"), ("LE-A", "=1+1")] + [("LE-B", "a<b>&\x01c"), ("LE-A", "a<b>&\x01c"), ("LE-B", "a<b>&\x01c")]
        for tan, (le, extent) in enumerate(cases):
            content = {"metaData": {"tanC": tan, "submission": {"date": "2026-02-01", "type": "initial", "submitterId": "ID",
                                                               "diseaseType": "rare"}},
                       "case": {"diagnosisRd": {"diagnosticExtent": extent}}}
            evaluation.submission(le, content)
            evaluation.episode(le, [content])
        r["data_quality"] = evaluation.section(entities=entities)
    return r


class XlsxTests(unittest.TestCase):

    def write(self, r):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "result.xlsx")
        result_xlsx.write_result(path, r)
        return path

    def test_sheets_and_cells_are_those_of_the_result(self):
        sheets = read_xlsx(self.write(result()))
        self.assertEqual(list(sheets), ["Anzahl", "Basis", "Anteil %", "Datenqualität", "Hinweise"])
        counts, bases, shares = sheets["Anzahl"], sheets["Basis"], sheets["Anteil %"]
        self.assertEqual([counts[c] for c in ("A1", "B1", "C1", "D1", "E1", "F1", "G1")],
                         ["Abschnitt", "Kategorie", "Einheit", "Bezug", "Gesamt", "LE-A (ID-A)", "LE-B <ID & B>"])
        self.assertEqual([counts[c] for c in ("A2", "B2", "C2", "E2", "F2", "G2")], ["Fälle", "Fallzahl", "Anzahl", 12, 9, 3])
        self.assertNotIn("D2", counts)                                   # no base label: an empty cell
        self.assertEqual([counts[c] for c in ("E3", "F3", "G3")], [6, 4, "<5"])      # a suppressed cell stays suppressed
        self.assertEqual([bases[c] for c in ("D3", "E3", "F3", "G3")], ["Fälle", 12, 9, 3])
        self.assertEqual([shares.get(c) for c in ("E3", "F3", "G3")], [50.0, 44.4, None])
        self.assertEqual((counts["E4"], counts["F4"], counts.get("G4")), (41.5, 40, None))
        self.assertEqual([sheets["Hinweise"][c] for c in ("A1", "A2", "A3")], ["Hinweise", "AUSWERTUNG 01.01.2026 - 31.03.2026",
                                                                              "12 Fälle ausgewertet."])
        self.assertIn(dq.NOTES[0], sheets["Hinweise"].values())

    def test_the_data_quality_sheet_has_count_base_and_share_per_entity(self):
        r = result()
        sheet = read_xlsx(self.write(r))["Datenqualität"]
        header = [sheet[f"{result_xlsx.column(c)}1"] for c in range(19)]
        self.assertEqual(header[:9], ["Zeile", "Bereich", "Inhalt", "Datenkranz-Feldname", "Ausleitung an BfArM",
                                      "ausgewertetes Feld", "Ebene", "Bezug", "Wert"])
        self.assertEqual(header[9:], ["Gesamt", "Gesamt: Basis", "Gesamt: Anteil (%)", "LE-A (ID-A)", "LE-A (ID-A): Basis",
                                      "LE-A (ID-A): Anteil (%)", "LE-B <ID & B>", "LE-B <ID & B>: Basis",
                                      "LE-B <ID & B>: Anteil (%)", "Bemerkung"])
        rows = r["data_quality"]["rows"]
        n = next(i for i, x in enumerate(rows) if x["sheet_row"] == 19 and x["item"] == "trioGenome") + 2
        self.assertEqual([sheet.get(f"{result_xlsx.column(c)}{n}") for c in (0, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17)],
                         [19, "Fall", "RD-Fälle mit Erstmeldung im Zeitraum", "trioGenome", 1, 7, 14.3, 1, 4, 25.0, 0, 3, 0.0])
        # every line of the section, and the lines without counts as text only
        self.assertEqual(max(int(ref[1:]) for ref in sheet if ref[0] == "A" and ref[1:].isdigit()), len(rows) + 1)
        n = next(i for i, x in enumerate(rows) if x["kind"] == dq.PERIOD) + 2
        self.assertEqual((sheet[f"I{n}"], sheet.get(f"J{n}")), (dq.WHOLE, None))

    def test_texts_of_the_export_stay_texts(self):
        path = self.write(result())
        sheet = read_xlsx(path)["Datenqualität"]
        values = set(sheet.values())
        self.assertNotIn("=1+1", values)             # values the schema doesn't have are pooled (02.12.2026)
        self.assertIn("LE-B <ID & B>", values)       # a text of the export: an inline string, escaped
        with zipfile.ZipFile(path) as z:
            xml = "".join(z.read(n).decode("utf-8") for n in z.namelist())
        self.assertNotIn("<f>", xml)
        self.assertIn("LE-B &lt;ID &amp; B&gt;", xml)
        self.assertIn('name="Anteil %"', xml)

    def test_never_the_rueckfragen(self):
        with zipfile.ZipFile(self.write(result())) as z:
            xml = "".join(z.read(n).decode("utf-8") for n in z.namelist())
        for secret in ("case-key-1", "TAN-1", "Fall nicht auswertbar"):
            self.assertNotIn(secret, xml)

    def test_a_section_of_the_first_format(self):
        # as written before the lines had "fields" as a list: the paths joined in one text
        r = result()
        for line in r["data_quality"]["rows"]:
            line["fields"] = ", ".join(line["fields"])
            for key in ("query_id", "special", "stat", "per_case"):
                del line[key]
        old = read_xlsx(self.write(r))["Datenqualität"]
        self.assertEqual(old, read_xlsx(self.write(result()))["Datenqualität"])
        self.assertIn("molecular.smallVariants[].zygosity, molecular.copyNumberVariants[].zygosity, "
                      "molecular.structuralVariants[].zygosity", old.values())

    def test_a_result_without_the_section(self):
        self.assertEqual(list(read_xlsx(self.write(result(quality=False)))), ["Anzahl", "Basis", "Anteil %", "Hinweise"])

    def test_texts_no_xml_and_no_cell_can_hold(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "x.xlsx")
        lone = chr(0xD83D)                      # half of a surrogate pair, as an escaped one in a JSON gives it
        result_xlsx.write_xlsx(path, [("a", [["h"], ["x" + lone + "y"], ["z" * 40000], [True], [float("nan")]], [])])
        cells = read_xlsx(path)["a"]
        self.assertEqual(cells["A2"], "xy")
        self.assertEqual(len(cells["A3"]), result_xlsx.MAX_TEXT)
        self.assertEqual((cells["A4"], cells["A5"]), ("True", "nan"))

    def test_refuses_bad_sheet_names(self):
        for names in (["a", "a"], ["x" * 32], ["a/b"], ["Anzahl", "anzahl"], ["a" + chr(1)], [""], ["'a"]):
            with self.assertRaises(ValueError):
                result_xlsx.write_xlsx(os.devnull, [(n, [["h"]], []) for n in names])

    def test_columns(self):
        self.assertEqual([result_xlsx.column(n) for n in (0, 25, 26, 27, 51, 52, 701, 702)],
                         ["A", "Z", "AA", "AB", "AZ", "BA", "ZZ", "AAA"])

    def test_readable_by_openpyxl_and_as_command(self):
        try:
            import openpyxl
        except ImportError:
            self.skipTest("openpyxl not installed")
        r = result()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        source = os.path.join(tmp.name, "matrix.json")
        with open(source, "w", encoding="utf-8") as f:
            json.dump(r, f)
        result_xlsx.main([source])
        wb = openpyxl.load_workbook(os.path.join(tmp.name, "matrix.xlsx"))
        self.assertEqual(wb.sheetnames, ["Anzahl", "Basis", "Anteil %", "Datenqualität", "Hinweise"])
        self.assertEqual([c.value for c in wb["Anzahl"][3]], ["Orphacode", "ohne Orphacode", "Anzahl", "Fälle", 6, 4, "<5"])
        self.assertTrue(wb["Anzahl"]["A1"].font.bold)
        self.assertEqual(wb["Anzahl"].freeze_panes, "A2")
        quality = wb["Datenqualität"]
        self.assertEqual(quality.max_row, len(r["data_quality"]["rows"]) + 1)
        self.assertEqual(quality.max_column, 9 + 3 * 3 + 1)


if __name__ == "__main__":
    unittest.main()
