#!/usr/bin/env python3
"""
The result of rd_evaluation_matrix.py or dnpm_evaluation_matrix.py as a workbook (xlsx), written without
a template and with the standard library only (an xlsx is a zip of XML files), so that the extraction
scripts write it in the same run as the JSON, also where no openpyxl is installed.

Sheets: "Anzahl" (the matrix as counts and values), "Basis" (the base of each count), "Anteil %" (the
matrix as shares), "Datenqualität" (the section "data_quality" of the result, see data_quality_mvh.py;
left out for a result without it) and "Hinweise" (the notes). One line per row of the matrix, one column
per LE. The numbers are those of the result JSON, also a suppressed "<5".

Only the matrix, the data-quality section and the notes are written, never a case key: a "problems" list (case
keys, TANs) in a result JSON of a version before 12/2026 is left out.

Also a command, for a result JSON written earlier:
  python3 result_xlsx.py rd-evaluation-matrix.json [--output rd-evaluation-matrix.xlsx]
"""

import argparse
import json
import re
import zipfile
from xml.sax.saxutils import escape

COUNTS, BASES, PERCENTS, QUALITY, NOTES = "Anzahl", "Basis", "Anteil %", "Datenqualität", "Hinweise"

NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006"
HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
STYLES = (
    f'<styleSheet xmlns="{NS}"><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
    '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
    '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
    '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
    '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs>'
    '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'
)
# not allowed in XML 1.0 (control characters, lone surrogates, U+FFFE and U+FFFF)
ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
MAX_TEXT = 32767            # characters of a cell


def column(n):
    """A, B, ..., Z, AA, ... of the column with index n (from 0)"""
    name = ""
    while n >= 0:
        name = chr(ord("A") + n % 26) + name
        n = n // 26 - 1
    return name


def cell(ref, value, bold):
    style = ' s="1"' if bold else ""
    if value is None or value == "":
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value and abs(value) != float("inf"):
        return f'<c r="{ref}"{style}><v>{value!r}</v></c>'
    # a text, as inline string: never read as a formula
    text = escape(ILLEGAL.sub("", str(value))[:MAX_TEXT])
    return f'<c r="{ref}"{style} t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>'


def sheet_xml(rows, widths):
    """A sheet from rows of texts and numbers; the first row is the header: bold and kept in view"""
    cols = "".join(f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>' for i, w in enumerate(widths))
    data = "".join(f'<row r="{r + 1}">' + "".join(cell(f"{column(c)}{r + 1}", v, r == 0) for c, v in enumerate(row)) + "</row>"
                   for r, row in enumerate(rows))
    return (f'{HEAD}<worksheet xmlns="{NS}"><sheetViews><sheetView workbookViewId="0">'
            '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
            + (f"<cols>{cols}</cols>" if cols else "") + f"<sheetData>{data}</sheetData></worksheet>")


def write_xlsx(path, sheets):
    """A workbook of [(sheet name, rows, column widths)]"""
    names = [name for name, _, _ in sheets]
    if len({n.lower() for n in names}) != len(names) or any(
            not n or len(n) > 31 or re.search(r"[\[\]:*?/\\]", n) or ILLEGAL.search(n) or n != n.strip("'") for n in names):
        raise ValueError("sheet names must be unique (whatever the case), 1 to 31 characters, without []:*?/\\ and "
                         f"control characters, and not start or end with an apostrophe: {names!r}")
    numbers = range(1, len(sheets) + 1)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", (
            f'{HEAD}<Types xmlns="{PKG}/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            + "".join(f'<Override PartName="/xl/worksheets/sheet{n}.xml" '
                      'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for n in numbers)
            + "</Types>"))
        z.writestr("_rels/.rels", (
            f'{HEAD}<Relationships xmlns="{PKG}/relationships">'
            f'<Relationship Id="rId1" Type="{REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>'))
        z.writestr("xl/workbook.xml", (
            f'{HEAD}<workbook xmlns="{NS}" xmlns:r="{REL}"><sheets>'
            + "".join(f'<sheet name="{escape(name, {chr(34): "&quot;"})}" sheetId="{n}" r:id="rId{n}"/>' for n, name in zip(numbers, names))
            + "</sheets></workbook>"))
        z.writestr("xl/_rels/workbook.xml.rels", (
            f'{HEAD}<Relationships xmlns="{PKG}/relationships">'
            + "".join(f'<Relationship Id="rId{n}" Type="{REL}/worksheet" Target="worksheets/sheet{n}.xml"/>' for n in numbers)
            + f'<Relationship Id="rId{len(sheets) + 1}" Type="{REL}/styles" Target="styles.xml"/></Relationships>'))
        z.writestr("xl/styles.xml", HEAD + STYLES)
        for n, (_, rows, widths) in zip(numbers, sheets):
            z.writestr(f"xl/worksheets/sheet{n}.xml", sheet_xml(rows, widths))


def result_sheets(result):
    """The sheets of a result of one of the matrix scripts"""
    entities = result["entities"]
    labels = [result["labels"].get(e, e) for e in entities]

    def matrix(field):
        return [["Abschnitt", "Kategorie", "Einheit", "Bezug", *labels]] + [
            [r["section"], r["item"], r["unit"], r.get("base_label") or "", *(r["values"][e][field] for e in entities)]
            for r in result["rows"]]

    widths = [44, 60, 14, 30] + [16] * len(entities)
    sheets = [(COUNTS, matrix("value"), widths), (BASES, matrix("base"), widths), (PERCENTS, matrix("percent"), widths)]
    notes = [["Hinweise"], [result.get("title", "")], *([n] for n in result.get("notes", []))]
    quality = result.get("data_quality")
    if quality:
        rows = [["Zeile", "Bereich", "Inhalt", "Datenkranz-Feldname", "Ausleitung an BfArM", "ausgewertetes Feld", "Ebene",
                 "Bezug", "Wert", *(h for n in labels for h in (n, f"{n}: Basis", f"{n}: Anteil (%)")), "Bemerkung"]]
        for r in quality["rows"]:
            cells = [r["values"][e][k] if r["values"] else None for e in entities for k in ("value", "base", "percent")]
            fields = ", ".join(r["fields"]) if isinstance(r["fields"], list) else r["fields"]    # a list since format 2
            rows.append([r["sheet_row"], r["section"], r["content"], r["name"], r["query"], fields, r["level"],
                         r["base_label"], r["item"], *cells, r["note"]])
        sheets.append((QUALITY, rows, [7, 14, 24, 36, 36, 40, 16, 40, 34] + [12] * 3 * len(entities) + [60]))
        notes += [[""], [QUALITY], *([n] for n in quality.get("notes", []))]
    return sheets + [(NOTES, notes, [160])]


def write_result(path, result):
    write_xlsx(path, result_sheets(result))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    parser.add_argument("result", help="result JSON of rd_evaluation_matrix.py or dnpm_evaluation_matrix.py")
    parser.add_argument("--output", help="default: the result with the extension .xlsx")
    args = parser.parse_args(argv)
    with open(args.result, encoding="utf-8") as f:
        result = json.load(f)
    write_result(args.output or re.sub(r"\.json$", "", args.result) + ".xlsx", result)


if __name__ == "__main__":
    main()
