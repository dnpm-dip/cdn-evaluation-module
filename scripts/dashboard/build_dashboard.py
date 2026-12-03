#!/usr/bin/env python3
"""
Offline HTML dashboard from the JSON outputs of the evaluation scripts, or straight from Datenkranz submissions.
One self-contained HTML file (German UI) that opens by double click (file://), without network. Standard library
only, Python 3.9 or later. Details: README.md next to this script.

Modes
  rd          result JSON(s) of rd_evaluation_matrix.py, optionally --time-series (rd_time_series.py, JSON or CSV)
  onko        result JSON(s) of dnpm_evaluation_matrix.py (their time_series is used)
  datenkranz  the result JSON of export-datenkranz or a JSON list of {case, submittedAt, content}: per LE and use
              case submissions, cases, fill rate of every Datenkranz path, value distributions of enum-like fields,
              months of date fields; use case RD suppressed like the RD matrix, oncology (MTB) exact

Usage
  python3 build_dashboard.py [--mode rd|onko|datenkranz] SOURCE [SOURCE ...] [--time-series FILE ...] --output dashboard.html

SOURCE is  file.json,  name=file.json  or  name@YYYY-MM-DD=file.json. The name is the period ("Zeitraum") of the
switch; without it, it is derived from "period" of the file. The date is the data state ("Datenstand"); without
it: reference_date, cutoff, "Stichtag YYYY-MM-DD" in the notes, the end of a whole-export period, the file's mtime
(in mode datenkranz: the latest submission). Several sources of one period with different data states give the
history view ("Verlauf").

Results of rd_evaluation_matrix.py and dnpm_evaluation_matrix.py that carry the section "data_quality" (the queries
of data_quality_mvh.py) get the view "Datenqualität": every query of the sheet with Gesamt and each LE, the fill
rates of the LEs side by side. Each source (period, data state) shows its own section; results without it (older
ones) have no such view. Sections of format 2 ("format": 2: query_id, stat, special, per_case, fields as a list) are
read by these keys; format 1 (no "format") is brought into the same shape first (normalise_quality: there, and only
there, the marks are derived from the German item texts). The cells are taken as they are: in an RD result the lines that depend on the diagnosis
codes ("by_diagnosis_code") can have "<5" as an LE's count or base, shown as suppressed without a share and never
computed with; an oncology result with such a cell is refused.

Suppression applies to rare diseases (SE/RD) only: by decision of the data holders (26.11.2026) oncology data
(mode onko, use case MTB in mode datenkranz) is not suppressed, every value is exact; an oncology matrix or time
series with suppressed cells ("<5") is refused. RD: only the rows that tell which disease a case has are suppressed
(decision of 26.11.2026: the diagnosis codes; the RD matrix decides for its rows, mode datenkranz suppresses the values
of diagnoses[].code only), and since 02.12.2026 only if the file says so (min_cell 2 or more; the RD matrix and mode datenkranz
are exact by default, --min-cell 0), primary only since 27.11.2026: "<5" means 1 to 4 cases, and the file says so
("suppressed": {"complementary": 0}), then the page shows the bounds 1-4; in older files "<5" could also be a cell
hidden to protect a neighbouring one (then "unterdrückt" without bounds). Never shown as 0, never computed back. problems[] (case keys, TANs) is never read.

Third-party files (sql.js, Nunito, Asap) are not part of the repository: they are downloaded once from the pinned
URLs into --vendor (default: .vendor next to this script), checked against SHA-256 pins, and embedded.
"""
import argparse
import base64
import csv
import datetime
import hashlib
import html
import json
import os
import re
import sqlite3
import sys
import tempfile
import unicodedata
import urllib.request
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "data_quality_mvh"))
import data_quality_mvh as dq   # noqa: E402  (the value lists of the schema, the identifier guard)

TEMPLATE = HERE / "template.html"
TOTAL = "Gesamt"
# the counts of the plausibility checks: no distribution, no key figure; "Rückfragen an LE (…)" in results before 12/2026
CHECK_SECTIONS = ("Plausibilitätsprüfungen", "Rückfragen")
# case lists with case identifiers (--export-case-ids-with-issues; the Rückfragen of versions before 12/2026): refused
CASE_LIST_NAME = re.compile(r"_(faelle_mit_auffaelligkeiten|rueckfragen)(_|\.)", re.I)
CASE_LIST_COLUMNS = {"Fall", "Einreichung (tanC)"}


def refuse_case_list(path, columns=()):
    if CASE_LIST_NAME.search(path.name) or CASE_LIST_COLUMNS & set(columns or ()):
        raise SystemExit(f"{path}: a case list with case identifiers, for its LE only; the dashboard never reads it")

# ===================================================================== third-party files (pinned)
VENDOR_PINS = {
    "sql-asm.js": ("https://cdnjs.cloudflare.com/ajax/libs/sql.js/1.10.3/sql-asm.js",
                   "be591a3c6b7677b4a3db8ea1e0fe4629bc99ce80fa30ef5bdfbe9c6b707b7db8"),
    "asap-latin.woff2": ("https://fonts.gstatic.com/s/asap/v34/KFO9CniXp96a4Tc2DaTeuDAoKsE615hJW36eA1Ef.woff2",
                         "1ea4e924903959a46a4a625f0b26aef715b3bfc3e4b42da1fb3fa030a8cb5e2c"),
    "asap-latin-ext.woff2": ("https://fonts.gstatic.com/s/asap/v34/KFO9CniXp96a4Tc2DaTeuDAoKsE615hHW36eA1EfWzU.woff2",
                             "865f4df4228a6ed1f477bbee5faddb1c97bba8d80ab35e6e1f62602f4c59cd70"),
    "nunito-latin.woff2": ("https://fonts.gstatic.com/s/nunito/v32/XRXV3I6Li01BKofINeaBTMnFcQ.woff2",
                           "20fc9b6fc618e7c3c68d3ac750a2a5dfbceb8521675458d2cea580b5693e4798"),
    "nunito-latin-ext.woff2": ("https://fonts.gstatic.com/s/nunito/v32/XRXV3I6Li01BKofIO-aBTMnFcQIG.woff2",
                               "511ce967375fd2d924483d798f1086a533259fc675181f62944ec1176fe8786d"),
}
UNICODE = {
    "latin": "U+0000-00FF, U+0131, U+0152-0153, U+02BB-02BC, U+02C6, U+02DA, U+02DC, U+0304, U+0308, U+0329, U+2000-206F, U+20AC, U+2122, "
             "U+2191, U+2193, U+2212, U+2215, U+FEFF, U+FFFD",
    "latin-ext": "U+0100-02BA, U+02BD-02C5, U+02C7-02CC, U+02CE-02D7, U+02DD-02FF, U+0304, U+0308, U+0329, U+1D00-1DBF, U+1E00-1E9F, "
                 "U+1EF2-1EFF, U+2020, U+20A0-20AB, U+20AD-20C4, U+2113, U+2C60-2C7F, U+A720-A7FF",
}


def vendor_file(directory, name, pins=VENDOR_PINS, download=True):
    """Bytes of a pinned file: from the directory (also the layout fonts/<family>-<google name>), else downloaded into it"""
    url, sha = pins[name]
    family = name.split("-")[0]
    for path in (directory / name, directory / "fonts" / f"{family}-{url.rsplit('/', 1)[-1]}"):
        if path.is_file():
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != sha:
                raise SystemExit(f"{path}: SHA-256 does not match the pin for {url}")
            return data
    if not download:
        raise SystemExit(f"{name} missing in {directory} (and --offline given)")
    print(f"downloading {url}", file=sys.stderr)
    req = urllib.request.Request(url, headers={"User-Agent": "cdn-evaluation-module dashboard builder"})
    with urllib.request.urlopen(req, timeout=60) as r:
        data = r.read()
    if hashlib.sha256(data).hexdigest() != sha:
        raise SystemExit(f"{url}: downloaded file does not match its SHA-256 pin")
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_bytes(data)
    return data


# ===================================================================== domain settings
# Only patterns on section and item; names always come from the data. kern: columns of the LE table and tiles of the
# overview (the first five), (key, section pattern, item pattern, title); "{bezug}" is replaced by the row's base.
# gfk: rows that together are exactly 0 mean "no GFK2 documented"; diagnostic rates over closed cases are then
# flagged "GFK1=GFK2" on the page. suppressed: small-cell suppression applies (None: per use case, see ONCOLOGY_USE_CASES).
DOMAINS = {
    "rd": {
        "title": "RD-Auswertematrix", "text": "Seltene Erkrankungen, Modellvorhaben Genomsequenzierung", "nav": "Kennzahlen",
        "script": "rd_evaluation_matrix.py", "detect": r"^Diagnosestatus|^Diagnoserate|^Orphacode|^Vorbefunde",
        "kern": [
            ("diagnose", r"^Diagnosestatus \(", r"^Diagnose$", "Diagnose ({bezug})"),
            ("diagnoserate_abgeschlossen", r"^Diagnoserate \(abgeschlossene", r"^Diagnose$", "Diagnoserate, abgeschl. Fälle", True),
            ("einwilligung", r"^Einwilligung$", r"^Broad Consent gültig zum Stichtag", "Broad Consent gültig"),
            ("mit_gfk2", r"^Bearbeitungsdauer medizinisch", r"^Dauer berechenbar", "GFK2 dokumentiert"),
            ("trio", r"^WGS-Seq\. Art", r"^Trio", "Trio (von WGS/lrWGS)"),
            ("ohne_orphacode", r"^Orphacode", r"ohne Orphacode \(", "ohne Orphacode"),
        ],
        "gfk": [(r"^Bearbeitungsdauer medizinisch", r"^Dauer berechenbar"), (r"^Bearbeitungsdauer medizinisch", r"unmögliches Datum")],
        "suppressed": True,
        # sections whose categories are mutually exclusive: only these are stacked distributions (rows that merely add up to
        # their base, such as two consent rows, are shown each on its own)
        # groups of rows (section, and the item prefix before ": " where only those rows are exclusive) whose categories are
        # mutually exclusive: only these are stacked distributions (rows that merely add up to their base, such as two
        # consent rows, are shown each on its own)
        "exclusive": [(r"^(Geschlecht|Alter bei Einschluss|Versicherung|Sequenzierung \(libraryType\)|WGS-Seq\. Art|Diagnosestatus|"
                       r"Diagnoserate|Broad Consent nicht übermittelt|Erkrankungsgruppen)", None),
                      (r"^Forschungseinwilligung$", r"^(nicht übermittelt, Grund laut DIP|nicht übermittelt|übermittelt, nicht gültig)$")],
    },
    "onko": {
        "title": "Onko-Auswertematrix", "text": "Onkologie, Modellvorhaben Genomsequenzierung", "nav": "Kennzahlen",
        "script": "dnpm_evaluation_matrix.py", "detect": r"MTB|^Tumor|^ECOG|^Molekulare Befunde|^Systemische Therapieempfehlungen",
        "kern": [
            ("sequenziert", r"^Fälle$", r"^davon sequenziert", "sequenziert"),
            ("mtb", r"Ergebnis \(sequenzierte Fälle\)$", r"^GFK2 dokumentiert", "GFK2 (MTB) dokumentiert"),
            ("empfehlung", r"Ergebnis \(sequenzierte Fälle\)$", r"^mindestens eine Therapie- oder Studienempfehlung", "Therapie- oder Studienempfehlung"),
            ("umsetzung", r"^Umsetzung", r"^mindestens eine Empfehlung begonnen(?!,)", "Empfehlung begonnen"),
            ("einwilligung", r"^Einwilligung$", r"^Broad Consent gültig zum Stichtag", "Broad Consent gültig"),
            ("followup", r"^Fälle$", r"^Fälle mit mindestens einer Folgemeldung", "mit Folgemeldung"),
        ],
        "gfk": [], "suppressed": False,
        "exclusive": [(r"^(Geschlecht|Alter bei Einschluss|Versicherung|Sequenzierung \(libraryType|Tumorentität|Sequenzierung nach Tumorentität|"
                       r"Broad Consent \(Stand|Tumorstadium|ECOG bei Einschluss$|Grading|Vortherapien \(priorProcedures\))", None)],
    },
    "datenkranz": {
        "title": "Datenkranz", "text": "Einreichungen und Füllgrad je Leistungserbringer", "nav": "Felder",
        "script": "build_dashboard.py --mode datenkranz", "detect": None,
        "kern": [
            ("initial", r"^Einreichungen$", r"^Typ: initial$", "Erstmeldungen (von Einreichungen)"),
            ("followup", r"^Einreichungen$", r"^Typ: followup$", "Folgemeldungen"),
            ("correction", r"^Einreichungen$", r"^Typ: correction$", "Korrekturen"),
            ("addition", r"^Einreichungen$", r"^Typ: addition$", "Nachmeldungen"),
            ("consent", r"^metaData$", r"^metaData\.researchConsents\[\]\.[^:]*$", "Broad Consent übermittelt (Fälle)"),
            ("plan", r"^plan$", r"^plan\.[^:]*$", "Versorgungsplan (erstes Feld)"),
        ],
        "gfk": [], "suppressed": None,
        "exclusive": "datenkranz",      # the submission types, and the values of a field outside a list (exclusive_row)
    },
    "allgemein": {"title": "Auswertematrix", "text": "Aggregate je Leistungserbringer", "nav": "Kennzahlen",
                  "script": "evaluation script", "detect": None, "kern": [], "gfk": [], "suppressed": True, "exclusive": None},
}
CASES_ROW = (r"^Fälle$", r"^Fallzahl")                     # case count; else the first count without base
SYNTHETIC = re.compile(r"(^|[\s(])(LE-[A-Z]{1,2}\b|SYN-)")   # LE-A … (generators of the scripts' tests), SYN-… (make_synthetic.py)
DATE = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})")


# ===================================================================== inputs
def number(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def parse_source(arg):
    m = re.match(r"^([^=/@]*)(?:@(\d{4}-\d{2}-\d{2}))?=(.+)$", arg)
    return (m.group(1) or None, m.group(2), Path(m.group(3))) if m else (None, None, Path(arg))


def iso(t):
    m = DATE.fullmatch(t.strip()) if t else None
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else None


def period_name(period):
    if re.search(r"gesamt", period, re.I):
        return "Gesamt"
    m = re.search(r"(\S+)\s+-\s+(\S+)\s*$", period)
    if not m:
        return period
    start, end = (None if x == "…" else x for x in m.groups())
    return f"bis {end}" if start is None and end else f"ab {start}" if end is None and start else f"{start} – {end}"


def data_state(d, path, given):
    if given:
        return given, "given"
    for k in ("reference_date", "cutoff"):
        if isinstance(d.get(k), str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", d[k]):
            return d[k], k
    for n in d.get("notes") or []:
        m = re.search(r"Stichtag (\d{4}-\d{2}-\d{2})", str(n))
        if m:
            return m.group(1), "Stichtag in notes"
    m = re.search(r"gesamt.*?-\s*(\d{2}\.\d{2}\.\d{4})\)?\s*$", d.get("period", ""))
    if m:
        return iso(m.group(1)), "end of the whole export in period"
    return datetime.date.fromtimestamp(path.stat().st_mtime).isoformat(), "file modification date"


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise SystemExit(f"{path}: not readable ({e})")


def is_matrix(d):
    return isinstance(d, dict) and all(k in d for k in ("rows", "entities", "labels", "period"))


def no_complementary(d):
    """Only if the file says so itself: no complementary suppression (then "<5" is at most min_cell - 1)"""
    s = d.get("suppressed")
    return isinstance(s, dict) and s.get("complementary") == 0


def cell(v, unit, bounds_allowed, min_cell):
    """JSON cell -> (wert_text, wert, unterdrueckt, wert_min, wert_max, anteil, anteil_min, anteil_max, nenner, nenner_text);
    nenner_text: a suppressed base ("<5"), kept apart from a missing one (nenner NULL). Refuses anything but a number, null or
    "<N" as value or base and a number or null as share: no text of a file reaches the page as a value"""
    v = v if isinstance(v, dict) else {} if v is None else None
    if v is None:
        raise SystemExit(f"a cell is no object: {v!r}")
    value, base, percent = v.get("value"), v.get("base"), v.get("percent")
    for x in (value, base):
        if x is not None and number(x) is None and not (isinstance(x, str) and SUPPRESSED_CELL.fullmatch(x)):
            raise SystemExit(f"value and base of a cell must be a number, null or \"<N\"; found {x!r}")
    if percent is not None and number(percent) is None:
        raise SystemExit(f"the share of a cell must be a number or null; found {percent!r}")
    denom, base_text = number(base), base if isinstance(base, str) else None
    if isinstance(value, str):        # "<5": no bounds, unless the file has no complementary suppression
        lo = hi = plo = phi = None
        if bounds_allowed and unit == "Anzahl" and min_cell > 1:
            lo = 1                    # primary only: a suppressed count is 1 to min_cell - 1, never 0
            hi = min(min_cell - 1, int(denom)) if denom is not None else min_cell - 1
            if denom:
                plo, phi = round(100 * lo / denom, 1), round(100 * hi / denom, 1)
        return value, None, 1, lo, hi, None, plo, phi, denom, base_text
    w, p = number(value), number(percent)
    return ("" if w is None else str(w)), w, 0, w, w, p, p, p, denom, base_text


SUPPRESSED_CELL = re.compile(r"<\d+")      # "<5": a count or base of 1 to 4, in the lines by diagnosis code of an RD result


def validate_matrix(d, path):
    """A result of the matrix scripts as the dashboard reads it: distinct entity names (the total first, no LE named like
    it), labels and notes as texts, rows with the cells of declared entities only (the cells themselves: cell)"""
    bad = lambda what: SystemExit(f"{path}: {what} (not an output of rd_evaluation_matrix.py or dnpm_evaluation_matrix.py)")
    entities = d["entities"]
    if not (isinstance(entities, list) and entities and all(isinstance(e, str) for e in entities) and len(set(entities)) == len(entities)):
        raise bad("entities must be distinct texts")
    if TOTAL in entities[1:] or any(e.casefold() == TOTAL.casefold() for e in entities if e != TOTAL):
        raise bad(f"an LE named like the total ({TOTAL})")
    if not isinstance(d["labels"], dict) or not all(isinstance(x, str) for x in d["labels"].values()):
        raise bad("labels must be texts")
    if not isinstance(d.get("notes", []), list) or not all(isinstance(n, str) for n in d.get("notes", [])):
        raise bad("notes must be a list of texts")
    if not isinstance(d["rows"], list):
        raise bad("rows must be a list")
    series = (d.get("time_series") or {}).get("rows") or []
    for n, r in enumerate(d["rows"] + series, 1):
        if not (isinstance(r, dict) and all(isinstance(r.get(k), str) for k in ("section", "item", "unit"))
                and (r.get("base_label") is None or isinstance(r.get("base_label"), str)) and isinstance(r.get("values"), dict)):
            raise bad(f"row {n} must have the texts section, item, unit and the object values")
        other = set(r["values"]) - set(entities)
        if other:
            raise bad(f"row {n}: cells of {len(other)} columns that aren't among its entities")


def n_suppressed(cells):
    """Cells {value, base, percent} with a suppressed value or base ("<5")"""
    return sum(1 for v in cells if isinstance(v, dict) and any(isinstance(v.get(k), str) and v[k].startswith("<") for k in ("value", "base")))


# ===================================================================== distributions (detected in the data)
def stem(item):
    return item.split(": ")[0] if ": " in item else item.split(" ")[0]


def exclusive_row(domain, r):
    """The group of mutually exclusive categories a row belongs to (DOMAINS "exclusive": a section, or the rows of a
    section with an item prefix), None if none"""
    declared = DOMAINS[domain].get("exclusive")
    prefix = r["item"].split(": ")[0] if ": " in r["item"] else None
    if declared == "datenkranz":
        return "Einreichungen" if r["section"] == "Einreichungen" else prefix if prefix and "[]" not in prefix else None
    for section, item in declared or ():
        if re.search(section, r["section"]) and (item is None or (prefix and re.search(item, prefix))):
            return r["section"] if item is None else f"{r['section']} | {prefix}"
    return None


def facets(rows, nr, domain="allgemein"):
    """Distributions per section, from the Gesamt column: in a section whose categories are mutually exclusive
    (exclusive_row), consecutive count rows with the same base that split the base exactly form a partition (one stacked
    bar), zero rows that fit are added; every other count row with a base is binary (share and rest)."""
    out, per = [], {}
    for r in rows:
        per.setdefault(r["section"], []).append(r)
    for section, rs in per.items():
        if section.startswith(CHECK_SECTIONS):
            continue
        cand = [r for r in rs if r["unit"] == "Anzahl" and r["base_label"] and "Mehrfachnennung" not in r["item"] + section
                and not section.startswith("Füllgrad") and exclusive_row(domain, r)]
        g = lambda r: r["values"].get(TOTAL) or {}
        parts, run = [], []
        for r in cand:
            if run and (r["base_label"] != run[0]["base_label"] or rs.index(r) != rs.index(run[-1]) + 1
                        or exclusive_row(domain, r) != exclusive_row(domain, run[0])):
                run = []
            if parts and parts[-1]["done"] and not run:
                t = parts[-1]["rows"]
                stems = {stem(x["item"]) for x in t}
                if (g(r).get("value") == 0 and r["base_label"] == t[-1]["base_label"] and rs.index(r) == rs.index(t[-1]) + 1
                        and (len(stems) > 1 or stem(r["item"]) in stems)):
                    t.append(r)
                    continue
                parts[-1]["done"] = False
            run.append(r)
            base = g(r).get("base")
            if not isinstance(base, (int, float)) or base <= 0:
                run = []
                continue
            value = lambda x: g(x).get("value") if isinstance(g(x).get("value"), (int, float)) else None
            while run and None not in map(value, run) and sum(map(value, run)) > base:
                run.pop(0)
            if sum(1 for x in run if value(x)) >= 2 and None not in map(value, run) and sum(map(value, run)) == base:
                parts.append({"rows": run, "done": True})
                run = []
        in_part = {r["key"] for t in parts for r in t["rows"]}
        n = 0
        for t in parts:
            stems = {stem(x["item"]) for x in t["rows"]}
            common = stems.pop() if len(stems) == 1 and len(t["rows"]) > 1 else None
            kats = [{"zeile": nr[x["key"]], "label": x["item"][len(common):].lstrip(": ").strip() if common else x["item"]} for x in t["rows"]]
            n += 1
            out.append((section, n, common if common and (len(parts) > 1 or ":" in t["rows"][0]["item"]) else None, "teilung", kats))
        for r in cand + [r for r in rs if r["unit"] == "Anzahl" and r["base_label"] and r not in cand]:
            if r["key"] in in_part:
                continue
            n += 1
            yes, no = ("befüllt", "nicht befüllt") if section.startswith("Füllgrad") else ("ja", "nein")
            out.append((section, n, r["item"], "binaer", [{"zeile": nr[r["key"]], "label": yes}, {"zeile": nr[r["key"]], "label": no, "rest": True}]))
    return out


# ===================================================================== time series
def series_from_matrix(d, main_values):
    """time_series of a matrix JSON -> (resolution, periods, series); series = (block, item, unit, base, {(le, period): cell})"""
    ts = d.get("time_series") or {}
    series = []
    for r in ts.get("rows") or []:
        cells = {(le, per): v for le, pers in r["values"].items() for per, v in pers.items()}
        for le, v in (main_values.get((r["section"], r["item"])) or {}).items():   # whole run as period "gesamt" (protects the months)
            cells.setdefault((le, "gesamt"), v)
        series.append((r["section"], r["item"], r["unit"], r["base_label"], cells))
    return ts.get("resolution") or "", ts.get("periods") or [], series


CSV_COLUMNS = {"le": ("LE",), "period": ("Zeitraum", "Periode"), "block": ("Block", "Abschnitt"), "item": ("Kennzahl", "Kategorie"),
               "value": ("Wert",), "base_label": ("Bezug",), "base": ("Nenner", "Basis"), "percent": ("Anteil_%", "Anteil (%)"),
               "median": ("Median",), "unit": ("Einheit",)}


def series_from_lines(lines, labels_back, main_values):
    """Lines of rd_time_series.py (JSON rows or CSV) -> like series_from_matrix"""
    per, periods = {}, []
    for z in lines:
        le = labels_back.get(z["le"], re.sub(r"\s*\([^()]*\)$", "", z["le"]))
        if z["period"] not in periods:
            periods.append(z["period"])
        unit = z.get("unit") or ("Tage" if z.get("median") is not None else "Anzahl")
        s = per.setdefault((z["block"], z["item"]), [z["block"], z["item"], unit, z.get("base_label"), {}])
        s[4][(le, z["period"])] = {"value": z.get("value"), "base": z.get("base"), "percent": z.get("percent")}
    series = []
    for (block, item), s in per.items():
        for le, v in (main_values.get((block, item)) or {}).items():
            s[4].setdefault((le, "gesamt"), v)
        series.append(tuple(s))
    return [p for p in periods if p != "gesamt"], series


def csv_number(t):
    t = (t or "").strip()
    if t == "" or t.startswith("<"):
        return t or None
    try:
        f = float(t.replace(",", "."))
        return int(f) if f.is_integer() and "," not in t and "." not in t else f
    except ValueError:
        return t


def read_time_series(path, labels_back, main_values):
    """-> (run, resolution, date, periods, series)"""
    if path.suffix.lower() == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as f:
            first = f.readline()
            f.seek(0)
            reader = csv.DictReader(f, delimiter=";" if first.count(";") >= first.count(",") else ",")
            refuse_case_list(path, reader.fieldnames)
            col = {k: next((n for n in names if n in (reader.fieldnames or [])), None) for k, names in CSV_COLUMNS.items()}
            if not all(col[k] for k in ("le", "period", "block", "item", "value")):
                raise SystemExit(f"{path}: unknown CSV columns {reader.fieldnames}")
            get = lambda r, k, conv=lambda x: x: conv(r.get(col[k])) if col[k] else None
            lines = [{"le": r[col["le"]], "period": r[col["period"]], "block": r[col["block"]], "item": r[col["item"]], "unit": get(r, "unit"),
                      "base_label": get(r, "base_label") or None, "value": csv_number(r[col["value"]]), "base": get(r, "base", csv_number),
                      "percent": get(r, "percent", csv_number), "median": get(r, "median", csv_number)} for r in reader]
        periods, series = series_from_lines(lines, labels_back, main_values)
        res = "quarter" if any(re.fullmatch(r"\d{4}-Q\d", p, re.I) for p in periods) else "month"
        return path.stem, res, None, periods, series
    d = read_json(path)
    if isinstance(d, dict) and "time_series" in d:
        res, periods, series = series_from_matrix(d, main_values)
        return path.stem, res, d.get("reference_date"), periods, series
    if isinstance(d, dict) and d.get("rows") and "period" in d["rows"][0]:
        periods, series = series_from_lines(d["rows"], labels_back, main_values)
        return path.stem, d.get("resolution") or "month", d.get("reference_date"), periods, series
    raise SystemExit(f"{path}: no time series (neither time_series nor rows with period)")


def series_blocks(series, cases_item, domain="allgemein"):
    """Stackable blocks: partitions (detected like the distributions) and the case count"""
    rows = [{"key": f"{b}|{i}", "section": b, "item": i, "unit": u, "base_label": bl, "values": {TOTAL: c.get((TOTAL, "gesamt")) or {}}}
            for b, i, u, bl, c in series]
    nr = {r["key"]: n for n, r in enumerate(rows)}
    per = {}
    for f in facets(rows, nr, domain):
        if f[3] == "teilung":
            per.setdefault(f[0], []).append(f)
    blocks, names = [], set()
    for section, fs in per.items():
        for f in fs:
            name = section if len(fs) == 1 else f"{section} · {f[2] or f[4][0]['label']}"
            names.add(name)
            blocks.append((name, [series[k["zeile"]] for k in f[4]]))
    s = next((x for x in series if x[:2] == cases_item), None)
    if s and not any(s in b for _, b in blocks):
        blocks.insert(0, (s[0] if s[0] not in names else f"{s[0]} · {s[1]}", [s]))
    return blocks


# ===================================================================== mode datenkranz
ID_LIKE = re.compile(r"(^id|Id(?=[A-Z]|$)|ID|_id|^tan|Tan(?=[A-Z]|$)|tanC|^patient|identifier|[Aa]ddress|[Nn]ame$|[Cc]omment|[Nn]ote|[Tt]ext$|[Dd]escription)")
DATE_VALUE = re.compile(r"^\d{4}-\d{2}(-\d{2})?([T ][0-9:.]+(Z|[+-]\d{2}:?\d{2})?)?$")
# values are published only for the enum fields of the schema (the value lists of data_quality_mvh.py, a few more
# below), true/false, and the diagnosis codes in the format of their coding system; any value outside the field's list
# is pooled (OTHER_VALUES, decision of 02.12.2026). Every other field (codes, references, identifiers, free text) is
# counted as filled only.
ENUM_VALUES = {}
for _f in dq.fields():
    if _f.kind in (dq.ENUM, dq.TYPES) and not _f.get:
        for _p in _f.paths:
            ENUM_VALUES.setdefault(_p, set()).update(_f.known)
for _p, _known in (("metaData.gender", ("male", "female", "other", "unknown")), ("metaData.coverageType", ("GKV", "PKV")),
                   ("metaData.researchConsents[].noScopeJustification", dq.JUSTIFICATIONS),
                   ("metaData.mvConsent.scope[].type", ("permit", "deny")), ("metaData.mvConsent.scope[].domain", ())):
    ENUM_VALUES.setdefault(_p, set()).update(_known)
OTHER_VALUES = dq.OTHER      # "(Wert nicht im Schema)"
OTHER_TYPE = "(anderer Wert)"            # metaData.submission.type outside the schema
# the format of a code of a coding system (diagnoses[].code); a code in another format is pooled (OTHER_CODE)
CODE_FORMATS = {
    "https://www.orpha.net": r"(ORPHA:)?\d{1,6}",
    "http://fhir.de/CodeSystem/bfarm/icd-10-gm": r"[A-Z]\d{2}(\.[0-9A-Z]{1,4})?[+*!†]?",
    "http://fhir.de/CodeSystem/bfarm/alpha-id": r"I?\d{1,6}",
    "http://purl.obolibrary.org/obo/hp": r"HP:\d{7}", "https://hpo.jax.org": r"HP:\d{7}",
}
OTHER_CODE = "(Code nicht im Format seines Codesystems)"
FREE_TEXT_NAME = re.compile(r"[Rr]emark|[Ff]ree[Tt]ext|[Ff]reitext|[Cc]omment|[Nn]otes?$|[Bb]emerkung")
MAX_DISTINCT = 30
USE_CASE = {"rare": "RD", "oncological": "MTB", "hereditary": "MTB"}
# Oncology is not suppressed (decision of the data holders, 26.11.2026); RD and unknown use cases are, like the RD matrix,
# and like it only in the rows that tell which disease a case has: the values of the diagnosis codes
# (case.diagnosisRd.diagnoses[].code); every other row (fill rates, other values, cases, submissions) is exact.
ONCOLOGY_USE_CASES = {"MTB"}
DIAGNOSIS_CODE_PATH = re.compile(r"(^|\.)diagnoses\[\]\.code$")
# the row of the diagnosis codes of fewer than min_cell cases (mode datenkranz, suppressed use cases)
OTHER_CODES = "andere Codes (je unter {min_cell} Fällen)"


def is_code_row(r):
    """A row of mode datenkranz that the suppression covers: a value of a diagnosis code (not its fill rate)"""
    return r["base_key"] is not None and ": " in r["item"] and bool(DIAGNOSIS_CODE_PATH.search(r["item"].split(": ", 1)[0]))


def load_submissions(path):
    """export-datenkranz result (table "datenkranz", failures) or a list of {case, submittedAt, content}
    -> (submissions, failures per (le, use case)); case keys stay internal"""
    d = read_json(path)
    subs, failed = [], defaultdict(int)
    if isinstance(d, dict) and "tables" in d:
        tables = d["tables"] if isinstance(d["tables"], list) else [dict(v, name=k) for k, v in d["tables"].items()]
        names = [t.get("name") for t in tables]
        if len(set(map(str, names))) != len(names):        # which of them would count?
            raise SystemExit(f"{path}: a table name more than once, not an export-datenkranz result")
        for t in tables:
            for r in t.get("rows") or []:
                if t.get("name") == "failures" or r.get("content") is None:
                    failed[(r.get("site") or "?", r.get("useCase") or "?", utc_month(r.get("submittedAt")))] += 1
                    continue
                subs.append(([r.get("patient"), r.get("episodeOfCare")], r.get("site"), r.get("useCase"), r.get("submittedAt"), r["content"]))
    elif isinstance(d, list):
        for r in d:
            if r.get("content") is None:
                failed[(r.get("site") or "?", r.get("useCase") or "?", utc_month(r.get("submittedAt")))] += 1
                continue
            subs.append(([r.get("case")], r.get("site"), r.get("useCase"), r.get("submittedAt"), r["content"]))
    else:
        raise SystemExit(f"{path}: neither an export-datenkranz result nor a list of submissions")
    out = []
    for key, site, use_case, at, content in subs:
        meta = (content.get("metaData") or {}).get("submission") or {}
        le = str(site or meta.get("submitterId") or "?")
        if le.casefold() == TOTAL.casefold():
            raise SystemExit(f"{path}: LE {le!r}: the name of the column of all LEs is reserved")
        uc = use_case or USE_CASE.get(meta.get("diseaseType"), "unbekannt")
        # the use case and the resolved LE belong to the episode, also without site; an object as case key independent of
        # the order of its fields
        key = json.dumps([uc, le] + key, sort_keys=True)
        # dated and ordered as the matrix scripts do: the date of a submission is metaData.submission.date, else the UTC
        # date of submittedAt; the order that of submittedAt parsed to UTC (else the submission's date)
        order = dq.submitted_order(at, content)
        day = dq.parse_date(meta.get("date")) or (order[1].date() if order[0] == 0 else None)
        kind = meta.get("type") if meta.get("type") in dq.SUBMISSION_TYPES else OTHER_TYPE
        out.append({"key": key, "le": le, "uc": uc, "at": day.isoformat() if day else "", "order": order, "type": kind, "content": content})
    return out, failed


def utc_month(submitted_at):
    """YYYY-MM of a submittedAt in UTC, "" if it can't be read"""
    kind, t, _ = dq.submitted_order(submitted_at)
    return t.strftime("%Y-%m") if kind == 0 else ""


def walk(x, path=""):
    """(path, value) of every scalar; arrays as [], objects descended; a diagnosis code not in the format of its coding
    system (CODE_FORMATS) as OTHER_CODE"""
    if isinstance(x, dict) and path.endswith("diagnoses[]") and "code" in x and not re.fullmatch(
            CODE_FORMATS.get(x.get("system"), r"(?!)"), str(x.get("code"))):
        x = {**x, "code": OTHER_CODE}
    if isinstance(x, dict):
        for k, v in x.items():
            yield from walk(v, f"{path}.{k}" if path else k)
    elif isinstance(x, list):
        for v in x:
            yield from walk(v, path + "[]")
    elif x is not None and x != "":
        yield dq.schema_path(path), x       # a path with a key outside the schema (an identifier?) as "(Feld nicht im Schema)"


def skipped_name(path):
    return any(ID_LIKE.search(seg.replace("[]", "")) or FREE_TEXT_NAME.search(seg.replace("[]", "")) for seg in path.split("."))


class Counter2:
    """Counts per row, entity and period ("gesamt" = whole run)"""

    def __init__(self):
        self.c = defaultdict(int)

    def add(self, row, le, month):
        for e in (le, TOTAL):
            for p in {"gesamt", month}:
                self.c[(row, e, p)] += 1


def suppress(cells, groups, min_cell, hidden=None, scope=None):
    """Primary (1 to min_cell - 1) and complementary suppression: in every group (total first, then its parts) with
    exactly one suppressed cell the smallest other nonzero cell is suppressed too, until none is left. scope: the cells
    that may be suppressed (None: all). -> (suppressed cells, number of primary ones)"""
    allowed = (lambda k: True) if scope is None else (lambda k: k in scope)
    hidden = set(hidden or ()) | {k for k, v in cells.items() if 0 < v < min_cell and allowed(k)}
    primary = len(hidden)
    changed = True
    while changed:
        changed = False
        for g in groups:
            g = [k for k in g if k in cells]
            if len(g) < 2 or sum(1 for k in g if k in hidden) != 1:
                continue
            rest = ([k for k in g[1:] if k not in hidden and cells[k] > 0 and allowed(k)]
                    or [k for k in g if k not in hidden and cells[k] > 0 and allowed(k)])
            if rest:
                hidden.add(min(rest, key=lambda k: cells[k]))
                changed = True
    return hidden, primary


def datenkranz_results(subs, failed, min_cell, use_cases):
    """One matrix-like result (keys of the matrix JSON) per use case selection (name, use cases, suppressed)
    -> list of (name, result), skipped paths"""
    # value catalogue over all submissions: kind of each path
    values = defaultdict(set)
    skipped = set()
    for s in subs:
        for p, v in walk(s["content"]):
            if skipped_name(p):
                skipped.add(p)
            elif len(values[p]) <= MAX_DISTINCT + 1:
                values[p].add(v if isinstance(v, (bool, int, float)) else str(v))
    kind = {}
    for p, vs in values.items():
        if p in skipped:
            continue
        if all(isinstance(v, str) and DATE_VALUE.match(v) for v in vs):
            kind[p] = "date"
        elif p in ENUM_VALUES or DIAGNOSIS_CODE_PATH.search(p) or all(isinstance(v, bool) for v in vs):
            kind[p] = "enum"                                # values of the schema's enum fields, true/false, codes
        elif all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vs):
            kind[p] = "number"
        else:
            kind[p] = "filled"                              # any other field: fill rate only, no values
    results = []
    for name, ucs, suppressed in use_cases:
        rows, cnt, groups = [], Counter2(), []
        row_index = {}

        def row(section, item, base_key=None, base_label=None):
            key = f"{section} | {item}"
            if key not in row_index:
                row_index[key] = len(rows)
                rows.append({"key": key, "section": section, "item": item, "unit": "Anzahl", "base_key": base_key, "base_label": base_label})
            return key

        mine = [s for s in subs if s["uc"] in ucs]
        les = sorted({s["le"] for s in mine} | {le for (le, uc, _) in failed if uc in ucs})
        # submissions by type and month of the submission
        total_sub = row("Einreichungen", "Einreichungen gesamt")
        type_rows = [row("Einreichungen", f"Typ: {ty}", total_sub, "Einreichungen") for ty in sorted({s["type"] for s in mine})]
        for s in mine:
            month = s["at"][:7]
            cnt.add(total_sub, s["le"], month)
            cnt.add(row("Einreichungen", f"Typ: {s['type']}"), s["le"], month)
        groups.append((total_sub, type_rows))
        nc = row("Einreichungen", "Einreichungen nicht konvertierbar")
        for (le, uc, month), n in failed.items():     # by the month of their submittedAt
            if uc in ucs:
                for _ in range(n):
                    cnt.add(nc, le, month or "gesamt")
        # cases: episodes with an initial submission, state from the latest non-test submission
        per_case = defaultdict(list)
        for s in mine:
            if s["type"] != "test":
                per_case[s["key"]].append(s)
        cases_key = row("Fälle", "Fallzahl (Episoden mit Erstmeldung)")
        no_initial = row("Fälle", "Episoden ohne Erstmeldung (nicht in den Fällen)")
        cases = []        # (le, month of the initial submission, {path: values}) of the latest non-test submission
        for key, ss in per_case.items():
            ss.sort(key=lambda s: s["order"])
            initial = [s for s in ss if s["type"] == "initial"]
            if not initial:
                cnt.add(no_initial, ss[0]["le"], ss[0]["at"][:7])      # by its first submission, as the matrices
                continue
            # the case's month: RD the initial submission received first, oncology the earliest one (as the matrices)
            if ss[-1]["uc"] in ONCOLOGY_USE_CASES:
                initial = sorted(initial, key=lambda s: (s["at"] or "9999", s["order"]))
            fields = defaultdict(set)
            # the episode's state as the matrices compose it: an omitted molecular or plan unchanged, follow-ups by date
            for p, v in walk(dq.last_state([s["content"] for s in ss])):
                if p in kind:
                    fields[p].add(v if isinstance(v, (bool, int, float)) else str(v))
            cases.append((ss[-1]["le"], initial[0]["at"][:7], fields))
            cnt.add(cases_key, ss[-1]["le"], initial[0]["at"][:7])
        # fields: fill rate per path, values of enum-like fields, months of dates (cases by month of their initial submission)
        paths = sorted({p for _, _, f in cases for p in f}, key=lambda p: (p.split(".")[0], p))
        for p in paths:
            section = p.split(".")[0].split("[")[0]
            filled = row(section, p, cases_key, "Fälle")
            parts = []
            label = (lambda v: v)
            if kind[p] == "enum":
                total = defaultdict(int)
                for le, _, f in cases:
                    for v in f.get(p, ()):
                        total[v] += 1
                if DIAGNOSIS_CODE_PATH.search(p):
                    # a row per code would show by its name alone that the code occurs: codes of fewer than min_cell
                    # cases in the whole selection are counted together in one row
                    rare, other = {v for v, n in total.items() if suppressed and n < min_cell}, OTHER_CODES.format(min_cell=min_cell)
                else:
                    known = ENUM_VALUES.get(p, ())
                    rare = {v for v in total if not isinstance(v, bool) and str(v) not in known}
                    other = OTHER_VALUES
                label = (lambda v, rare=rare, other=other: other if v in rare else v)
            if kind[p] in ("enum", "date"):                  # value rows in sorted order (months ascending)
                seen = sorted({(v[:7] if kind[p] == "date" else label(v)) for _, _, f in cases for v in f.get(p, ())}, key=lambda v: (str(type(v)), str(v)))
                for v in seen:
                    row(section, f"{p}: {json.dumps(v) if isinstance(v, bool) else v}", filled, f"Fälle mit {p}")
            for le, month, f in cases:
                vs = f.get(p)
                if not vs:
                    continue
                cnt.add(filled, le, month)
                if kind[p] == "enum":
                    for v in sorted({label(v) for v in vs}, key=str):
                        k = row(section, f"{p}: {json.dumps(v) if isinstance(v, bool) else v}", filled, f"Fälle mit {p}")
                        cnt.add(k, le, month)
                        parts.append(k)
                elif kind[p] == "date":
                    for m in sorted({v[:7] for v in vs}):
                        k = row(section, f"{p}: {m}", filled, f"Fälle mit {p}")
                        cnt.add(k, le, month)
                        parts.append(k)
            if "[]" not in p and parts:
                groups.append((filled, list(dict.fromkeys(parts))))
        months = sorted({k[2] for k in cnt.c if k[2] != "gesamt" and re.fullmatch(r"\d{4}-\d{2}", k[2])})
        ents = [TOTAL] + les
        # every cell (0 where nothing was counted)
        cells = {}
        for r in rows:
            for e in ents:
                for p in ["gesamt"] + months:
                    cells[(r["key"], e, p)] = cnt.c.get((r["key"], e, p), 0)
        hidden = set()
        if suppressed:          # RD: as the matrix, only the counts 1 to min_cell - 1 of an LE in the code rows
            code_rows = [r for r in rows if is_code_row(r)]
            scope = {(r["key"], e, p) for r in code_rows for e in les for p in ["gesamt"] + months}
            hidden, primary = suppress(cells, [], min_cell, (), scope)

        def out(k):
            r = rows[row_index[k[0]]]
            if k in hidden:
                return {"value": f"<{min_cell}", "base": None, "percent": None}
            v = cells[k]
            if not r["base_key"]:
                return {"value": v, "base": None, "percent": None}
            bk = (r["base_key"], k[1], k[2])
            if bk in hidden:
                return {"value": v, "base": f"<{min_cell}", "percent": None}
            b = cells[bk]
            return {"value": v, "base": b, "percent": round(100 * v / b, 1) if b else None}

        res_rows = [{"key": r["key"], "section": r["section"], "item": r["item"], "unit": "Anzahl", "base_label": r["base_label"],
                     "values": {e: out((r["key"], e, "gesamt")) for e in ents}} for r in rows]
        ts_rows = [{"key": r["key"], "section": r["section"], "item": r["item"], "unit": "Anzahl", "base_label": r["base_label"],
                    "values": {e: {p: out((r["key"], e, p)) for p in months} for e in ents}} for r in rows]
        last = max((s["at"][:10] for s in mine), default="")
        first = min((m for m in months), default="")
        result = {
            "title": f"DATENKRANZ {name}", "period": f"gesamter Export ({name}, Einreichungen {first} - {months[-1] if months else ''})",
            "reference_date": last if re.fullmatch(r"\d{4}-\d{2}-\d{2}", last) else None, "entities": ents, "labels": {e: e for e in ents},
            "rows": res_rows, "time_series": {"resolution": "month", "periods": months, "rows": ts_rows},
            "notes": [f"{out((cases_key, TOTAL, 'gesamt'))['value']} Fälle (Episoden mit Erstmeldung, Use Case {name}), Stand je Fall aus der letzten Nicht-Test-Einreichung; "
                      "Füllgrad und Werte je Fall (ein Fall zählt je Wert einmal), Monat = Monat der Erstmeldung, bei Einreichungen der Monat der Einreichung.",
                      (f"Unterdrückt werden wie in der RD-Matrix nur die Zeilen, die zeigen, welche Erkrankung ein Fall hat: die Werte der Diagnosecodes "
                       f"(diagnoses[].code; Codes mit weniger als {min_cell} Fällen zusammen in der Zeile 'andere Codes'). Dort sind Fallzahlen von 1 bis {min_cell - 1} "
                       f"eines LE unterdrückt (<{min_cell}); keine Sekundärunterdrückung, einzelne Werte können sich aus Summen ergeben (Gesamt, die Monate). "
                       "Alle anderen Zahlen (Gesamt, Einreichungen, Fälle, Füllgrade, andere Werte) sind exakt, auch unter 5." if suppressed else
                       "Keine Unterdrückung (" + ("Onkologie, Entscheidung der Datenhalter vom 26.11.2026" if ucs <= ONCOLOGY_USE_CASES else
                                                  "ohne --min-cell, Entscheidung der Datenhalter vom 02.12.2026") + "): alle Werte exakt, auch unter 5."),
                      "Werte nur bei den Wertelisten-Feldern des Schemas, true/false und den Diagnosecodes im Format ihres Codesystems; "
                      f"jeder Wert außerhalb der Werteliste unter '{OTHER_VALUES}', ein Code in anderem Format unter '{OTHER_CODE}', ein "
                      f"Einreichungstyp außerhalb des Schemas als '{OTHER_TYPE}'. Datumsfelder als Monate; alle anderen Felder nur als Füllgrad; "
                      f"ein Pfad mit einem Schlüssel außerhalb des Schemas als '{dq.UNKNOWN_FIELD}'. Stand je Fall wie in den Matrizen (fehlende "
                      "molecular/plan unverändert, Follow-ups je Datum). Nicht ausgewertet (Kennungen, Freitext): " + (", ".join(sorted(skipped)) or "keine") + "."],
        }
        if suppressed:
            result.update(min_cell=min_cell, suppressed={"primary": primary, "complementary": 0})
        results.append((name, result))
    return results, sorted(skipped)


# ===================================================================== database (schema the page reads)
SCHEMA = """
CREATE TABLE meta (schluessel TEXT PRIMARY KEY, wert TEXT NOT NULL) WITHOUT ROWID;
CREATE TABLE zeitraum (zeitraum TEXT PRIMARY KEY COLLATE NOCASE, reihenfolge INTEGER NOT NULL, bezeichnung TEXT NOT NULL, kurz TEXT NOT NULL,
  erstmeldung_von TEXT, erstmeldung_bis TEXT, titel_matrix TEXT, datei TEXT NOT NULL, hinweis TEXT) WITHOUT ROWID;
CREATE TABLE le (kuerzel TEXT PRIMARY KEY COLLATE NOCASE, ik TEXT, name TEXT, name_kurz TEXT, ort TEXT, zulassung TEXT, grz TEXT, grz_kennung TEXT,
  netzwerk TEXT, kdk TEXT, bezeichnung_matrix TEXT, route TEXT NOT NULL UNIQUE) WITHOUT ROWID;
CREATE TABLE kennzahl (zeile INTEGER PRIMARY KEY, schluessel TEXT NOT NULL UNIQUE, block TEXT NOT NULL, abschnitt TEXT NOT NULL, kategorie TEXT NOT NULL,
  merkmal TEXT, untermerkmal TEXT, status TEXT, teilmenge TEXT, einheit TEXT NOT NULL, bezug TEXT, bezug_zeilen TEXT, teil_von INTEGER,
  mehrfachnennung INTEGER NOT NULL DEFAULT 0, zeitraum_unabhaengig INTEGER NOT NULL DEFAULT 0, bedeutung TEXT NOT NULL, bedeutung_quelle TEXT NOT NULL,
  datenkranz_feld TEXT);
CREATE TABLE datenstand (datenstand TEXT PRIMARY KEY, reihenfolge INTEGER NOT NULL, faelle INTEGER, ergaenzende_unterdrueckung INTEGER NOT NULL,
  skript TEXT, ist_neuester INTEGER NOT NULL, hinweis TEXT) WITHOUT ROWID;
CREATE TABLE datenstand_zeitraum (datenstand TEXT NOT NULL, zeitraum TEXT NOT NULL COLLATE NOCASE, erstmeldung_von TEXT, erstmeldung_bis TEXT,
  titel_matrix TEXT, datei TEXT NOT NULL, PRIMARY KEY (datenstand, zeitraum)) WITHOUT ROWID;
CREATE TABLE kennzahl_stand (datenstand TEXT NOT NULL, zeile INTEGER NOT NULL, matrixzeile INTEGER NOT NULL, bezug TEXT, bezug_zeilen TEXT,
  PRIMARY KEY (datenstand, zeile)) WITHOUT ROWID;
CREATE TABLE wert_stand (datenstand TEXT NOT NULL, zeitraum TEXT NOT NULL COLLATE NOCASE, le TEXT NOT NULL COLLATE NOCASE, zeile INTEGER NOT NULL,
  wert_text TEXT NOT NULL, wert NUMERIC, unterdrueckt INTEGER NOT NULL, wert_min NUMERIC, wert_max NUMERIC, anteil_prozent REAL,
  anteil_prozent_min REAL, anteil_prozent_max REAL, nenner NUMERIC, spalte TEXT, nenner_text TEXT, PRIMARY KEY (datenstand, zeitraum, le, zeile),
  CHECK (unterdrueckt = 0 OR wert IS NULL)) WITHOUT ROWID;
CREATE TABLE wert_stand_alle_le (datenstand TEXT NOT NULL, zeitraum TEXT NOT NULL COLLATE NOCASE, zeile INTEGER NOT NULL, wert_text TEXT NOT NULL,
  wert NUMERIC, unterdrueckt INTEGER NOT NULL, wert_min NUMERIC, wert_max NUMERIC, anteil_prozent REAL, anteil_prozent_min REAL,
  anteil_prozent_max REAL, nenner NUMERIC, spalte TEXT, nenner_text TEXT, PRIMARY KEY (datenstand, zeitraum, zeile), CHECK (unterdrueckt = 0 OR wert IS NULL)) WITHOUT ROWID;
CREATE TABLE zeitreihe (lauf TEXT NOT NULL, geladen_am TEXT NOT NULL, le TEXT NOT NULL COLLATE NOCASE, periode TEXT NOT NULL, aufloesung TEXT NOT NULL,
  block TEXT NOT NULL, kennzahl TEXT NOT NULL, wert_text TEXT NOT NULL, wert NUMERIC, unterdrueckt INTEGER NOT NULL, wert_min NUMERIC, wert_max NUMERIC,
  bezug TEXT, nenner_text TEXT, nenner NUMERIC, anteil_prozent REAL, median REAL, q1 REAL, q3 REAL, n_text TEXT, n NUMERIC,
  PRIMARY KEY (lauf, le, periode, block, kennzahl), CHECK (unterdrueckt = 0 OR wert IS NULL)) WITHOUT ROWID;
CREATE TABLE zeitreihe_alle_le (lauf TEXT NOT NULL, geladen_am TEXT NOT NULL, periode TEXT NOT NULL, aufloesung TEXT NOT NULL, block TEXT NOT NULL,
  kennzahl TEXT NOT NULL, wert_text TEXT NOT NULL, wert NUMERIC, unterdrueckt INTEGER NOT NULL, wert_min NUMERIC, wert_max NUMERIC, bezug TEXT,
  nenner_text TEXT, nenner NUMERIC, anteil_prozent REAL, median REAL, q1 REAL, q3 REAL, n_text TEXT, n NUMERIC,
  PRIMARY KEY (lauf, periode, block, kennzahl), CHECK (unterdrueckt = 0 OR wert IS NULL)) WITHOUT ROWID;
CREATE TABLE facette (abschnitt TEXT NOT NULL, nr INTEGER NOT NULL, name TEXT, art TEXT NOT NULL, kategorien TEXT NOT NULL, PRIMARY KEY (abschnitt, nr)) WITHOUT ROWID;
CREATE TABLE kennzahl_notiz (zeile INTEGER, notiz_id INTEGER, stelle TEXT);
CREATE TABLE notiz (id INTEGER PRIMARY KEY, titel TEXT, abschnitt TEXT, text TEXT);
CREATE TABLE rueckfrage (nr INTEGER PRIMARY KEY, thema TEXT, prioritaet TEXT);
CREATE TABLE rueckfrage_le (le TEXT, nr INTEGER, teil TEXT DEFAULT '', thema TEXT, prioritaet TEXT, quelle TEXT);
CREATE TABLE beschreibung (objekt TEXT NOT NULL, spalte TEXT NOT NULL DEFAULT '', text TEXT NOT NULL, PRIMARY KEY (objekt, spalte)) WITHOUT ROWID;
CREATE TABLE dq_quelle (datenstand TEXT NOT NULL, zeitraum TEXT NOT NULL COLLATE NOCASE, blatt TEXT NOT NULL, hinweise TEXT NOT NULL,
  PRIMARY KEY (datenstand, zeitraum)) WITHOUT ROWID;
CREATE TABLE dq_le (datenstand TEXT NOT NULL, zeitraum TEXT NOT NULL COLLATE NOCASE, spalte INTEGER NOT NULL, le TEXT NOT NULL, bezeichnung TEXT NOT NULL,
  PRIMARY KEY (datenstand, zeitraum, spalte)) WITHOUT ROWID;
CREATE TABLE dq_abfrage (abfrage INTEGER PRIMARY KEY, kennung TEXT NOT NULL, blattzeile, bereich TEXT NOT NULL, inhalt TEXT NOT NULL, name TEXT NOT NULL,
  abfrage_text TEXT NOT NULL, felder TEXT NOT NULL, art TEXT NOT NULL);
CREATE TABLE dq_zeile (datenstand TEXT NOT NULL, zeitraum TEXT NOT NULL COLLATE NOCASE, nr INTEGER NOT NULL, abfrage INTEGER NOT NULL, schluessel TEXT NOT NULL,
  ebene TEXT NOT NULL, bezug TEXT NOT NULL, auspraegung TEXT NOT NULL, einheit TEXT NOT NULL, im_schema INTEGER, sonderfall TEXT, statistik TEXT,
  je_fall INTEGER NOT NULL, nach_diagnosecode INTEGER NOT NULL, hinweis TEXT NOT NULL, PRIMARY KEY (datenstand, zeitraum, nr)) WITHOUT ROWID;
CREATE TABLE dq_wert (datenstand TEXT NOT NULL, zeitraum TEXT NOT NULL COLLATE NOCASE, nr INTEGER NOT NULL, spalte INTEGER NOT NULL, wert NUMERIC, nenner NUMERIC,
  anteil_prozent REAL, wert_text TEXT, nenner_text TEXT, PRIMARY KEY (datenstand, zeitraum, nr, spalte),
  CHECK ((wert_text IS NULL OR wert IS NULL) AND (nenner_text IS NULL OR nenner IS NULL)
         AND ((wert_text IS NULL AND nenner_text IS NULL) OR anteil_prozent IS NULL))) WITHOUT ROWID;
CREATE VIEW zeitraum_aktuell AS SELECT zeitraum, MAX(datenstand) AS datenstand FROM datenstand_zeitraum GROUP BY zeitraum;
CREATE VIEW wert AS SELECT w.zeitraum, w.le, w.zeile, w.wert_text, w.wert, w.unterdrueckt, w.wert_min, w.wert_max, w.anteil_prozent, w.anteil_prozent_min,
  w.anteil_prozent_max, w.nenner, w.spalte, w.datenstand, w.nenner_text
FROM wert_stand w JOIN zeitraum_aktuell a ON a.zeitraum = w.zeitraum AND a.datenstand = w.datenstand;
CREATE VIEW wert_alle_le AS SELECT w.zeitraum, w.zeile, w.wert_text, w.wert, w.unterdrueckt, w.wert_min, w.wert_max, w.anteil_prozent, w.anteil_prozent_min,
  w.anteil_prozent_max, w.nenner, w.spalte, w.datenstand, w.nenner_text
FROM wert_stand_alle_le w JOIN zeitraum_aktuell a ON a.zeitraum = w.zeitraum AND a.datenstand = w.datenstand;
"""
DISPLAY = ("CASE WHEN {t}.unterdrueckt = 1 AND k.einheit <> 'Anzahl' THEN 'unterdrückt (unter 5 Werte)' "
           "WHEN {t}.unterdrueckt = 1 AND {t}.wert_max IS NOT NULL THEN {t}.wert_min || '–' || {t}.wert_max "
           "WHEN {t}.unterdrueckt = 1 THEN 'unterdrückt' WHEN {t}.wert IS NULL THEN NULL ELSE CAST({t}.wert AS TEXT) END")
COMPARISON = """CREATE VIEW {v} AS
SELECT n.zeitraum, {le}n.zeile, k.block, k.kategorie, k.einheit, v.vorher AS datenstand_vorher, n.datenstand, a.wert AS wert_vorher, n.wert,
  n.wert - a.wert AS differenz, ROUND(n.anteil_prozent - a.anteil_prozent, 1) AS differenz_prozentpunkte,
  CASE WHEN a.zeile IS NULL THEN 'neue Kennzahl' WHEN a.unterdrueckt = 0 AND n.unterdrueckt = 1 AND a.wert >= 5 THEN 'jetzt unterdrückt (vorher ' || CAST(a.wert AS TEXT) || ')'
       WHEN a.unterdrueckt = 1 AND n.unterdrueckt = 0 THEN 'vorher unterdrückt' ELSE '' END AS hinweis
FROM {new} n
JOIN (SELECT d.zeitraum, (SELECT MAX(d2.datenstand) FROM datenstand_zeitraum d2 WHERE d2.zeitraum = d.zeitraum AND d2.datenstand < d.datenstand) AS vorher
      FROM zeitraum_aktuell d) v ON v.zeitraum = n.zeitraum AND v.vorher IS NOT NULL
JOIN kennzahl k ON k.zeile = n.zeile
LEFT JOIN {old} a ON a.datenstand = v.vorher AND a.zeitraum = n.zeitraum AND a.zeile = n.zeile{le_join}"""


def route(le):
    """The page's address of an LE, as slug() of template.html: accents dropped, lower case, other characters as "-" """
    text = "".join(c for c in unicodedata.normalize("NFD", str(le)) if not "\u0300" <= c <= "\u036f").lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def find(rows, sa, sk):
    return next((r for r in rows if re.search(sa, r["section"]) and re.search(sk, r["item"])), None)


def period_dates(period):
    found = [f"{a}.{b}.{c}" for a, b, c in DATE.findall(period)]
    return (iso(found[0]), iso(found[-1])) if found else (None, None)




def quality_section(d, path):
    """The section data_quality of a result (data_quality_mvh.py: aggregates per LE); None without it (older results)"""
    s = d.get("data_quality")
    if s is None or s == {}:
        return None
    if not isinstance(s, dict) or not isinstance(s.get("rows"), list) or not isinstance(s.get("entities"), list):
        raise SystemExit(f"{path}: data_quality without the lists rows and entities (not a section of data_quality_mvh.py)")
    # only what the script writes: lines with the cells of the declared LEs, and notes that are texts. Anything else
    # (a cell under another name, an object where a text belongs) isn't an aggregate per LE and must not reach the page
    bad = lambda what: SystemExit(f"{path}: data_quality: {what} (not a section of data_quality_mvh.py)")
    entities = s["entities"]
    if not all(isinstance(e, str) for e in entities) or len(set(entities)) != len(entities):
        raise bad("entities must be distinct texts")
    if not isinstance(s.get("notes", []), list) or not all(isinstance(n, str) for n in s.get("notes", [])):
        raise bad("notes must be a list of texts")
    if not isinstance(s.get("labels", {}), dict) or not all(isinstance(v, str) for v in s.get("labels", {}).values()):
        raise bad("labels must be texts")
    texts = ("key", "query_id", "section", "content", "name", "query", "kind", "level", "base_label", "item", "unit", "special", "stat", "note")
    for n, r in enumerate(s["rows"], 1):
        if not isinstance(r, dict):
            raise bad(f"line {n} is no object")
        fields = r.get("fields")
        if (not all(r.get(k) is None or isinstance(r[k], str) for k in texts) or isinstance(r.get("sheet_row"), (dict, list))
                or not (fields is None or isinstance(fields, str) or (isinstance(fields, list) and all(isinstance(p, str) for p in fields)))):
            raise bad(f"line {n}: its texts (name, item, note, fields ...) must be texts")
        values = r.get("values")
        if values is not None and not (isinstance(values, dict) and all(isinstance(v, dict) for v in values.values())):
            raise bad(f"line {n}: values must be null or an object of cells")
        other = sorted(set(values or ()) - set(entities))
        if other:
            raise bad(f"line {n}: cells of {len(other)} columns that aren't among its entities")
    return s if s["rows"] else None


# Format 1 of the section (no "format"; data_quality_mvh.py before it wrote "format": 2) says what a line is only by its
# German item text. These are the texts of that script; they are used here and nowhere else (normalise_quality).
QUALITY_STATS = {"mindestens 1": "at_least_one", "Summe": "sum", "Mittelwert": "mean", "Median": "median", "1. Quartil": "q1", "3. Quartil": "q3",
                 "Minimum": "min", "Maximum": "max"}
QUALITY_SPECIALS = {"(fehlt)": "missing", "(leere Liste)": "empty_list", "(kein einfacher Wert)": "not_simple", "(nicht auswertbar)": "not_readable",
                    "(keine Änderung)": "no_change", "(keine vorherige Submission im Export)": "no_previous",
                    "(keine Korrekturen/Ergänzungen im Zeitraum)": "no_changes"}
QUALITY_OTHER = re.compile(r"\(andere Werte, jeweils weniger als \d+-mal\)|\(Wert nicht im Schema\)")
# the values of the schema per query (query_id as data_quality_mvh.py builds it), to pool the values of older sections
QUALITY_KNOWN = {f.id: set(f.known) for f in dq.fields() if f.kind in (dq.ENUM, dq.TYPES)}
QUALITY_PER_CASE = "Eingabe in mindestens einem Eintrag"
QUALITY_VALUE_KINDS = ("enum", "types", "episodes", "changes")       # kinds whose lines are values of a field


def normalise_quality(s):
    """
    The lines of a section in one shape, that of format 2: key, query_id, sheet_row, section, content, name, query,
    fields (list of paths), kind, level, base_label, item, unit, in_schema (True, False: a value the schema has or
    not; None: no value, or no list of values), special (None: a value; else missing, other, empty_list, not_simple,
    not_readable, no_change, no_previous, no_changes, not_available), stat (None, or at_least_one, sum, mean, median,
    q1, q3, min, max), per_case (the second fill-rate line of a field in a list), by_diagnosis_code, values, note.
    Format 2 has these keys. Format 1: stat, special and per_case from the item text, fields split, query_id built
    as the script builds it (sheet row, kind, first path; "#n" for a further query with the same three) per
    (sheet row, name, kind), and the key from it.
    """
    old = s.get("format") in (None, 1)
    text = lambda v: "" if v is None else str(v)
    mark = lambda v: None if v is None or v == "" else str(v)
    rows, ids, seen = [], {}, defaultdict(int)
    for r in s["rows"]:
        kind, item, level, row = text(r.get("kind")), text(r.get("item")), text(r.get("level")), r.get("sheet_row")
        row = row if number(row) is not None else text(row)
        fields = r.get("fields")
        fields = [text(p) for p in fields] if isinstance(fields, list) else [p for p in text(fields).split(", ") if p]
        known = r.get("in_schema") if isinstance(r.get("in_schema"), bool) else None
        query = (row, text(r.get("name")), kind)
        if query not in ids:
            ids[query] = f"{row}.{kind}.{fields[0] if fields else '-'}"
            seen[ids[query]] += 1
            ids[query] += f"#{seen[ids[query]]}" if seen[ids[query]] > 1 else ""
        if old:
            stat = QUALITY_STATS.get(item) if kind == "distribution" else None
            special = ("not_available" if kind == "not-available" else None if kind not in QUALITY_VALUE_KINDS
                       else "other" if QUALITY_OTHER.fullmatch(item) else QUALITY_SPECIALS.get(item))
            known = False if special == "other" else None if special else known
            query_id, per_case = ids[query], kind == "fill" and item == QUALITY_PER_CASE
            key = f"{query_id}|{level}|{item}"
        else:
            stat, special, per_case = mark(r.get("stat")), mark(r.get("special")), r.get("per_case") is True
            query_id = text(r.get("query_id")) or ids[query]
            key = text(r.get("key")) or f"{query_id}|{level}|{item}"
        rows.append({"key": key, "query_id": query_id, "sheet_row": row, "section": text(r.get("section")), "content": text(r.get("content")),
                     "name": text(r.get("name")), "query": text(r.get("query")), "fields": fields, "kind": kind, "level": level,
                     "base_label": text(r.get("base_label")), "item": item, "unit": text(r.get("unit")), "in_schema": known, "special": special,
                     "stat": stat, "per_case": per_case, "by_diagnosis_code": r.get("by_diagnosis_code") is True,
                     "values": r.get("values") if isinstance(r.get("values"), dict) else None, "note": text(r.get("note"))})
    return repool(rows)


def repool(rows):
    """
    The lines of a section with every value the schema doesn't have pooled, as data_quality_mvh.py does since 02.12.2026:
    a section of an older version can name such a value (also an identifier). An enum or type line whose value isn't one
    of the schema (not in the list of its query, whatever the file says; for a query unknown here in_schema false; the
    pooled line of older versions) goes into the line
    "(Wert nicht im Schema)", a changed field (row 7) with a key outside the schema into "(Feld nicht im Schema)"; the
    counts of the same column are added, the share computed again from the base.
    """
    out, pools = [], {}
    for r in rows:
        if r["kind"] == "changes" and r["special"] is None and dq.schema_path(r["item"]) != r["item"]:
            item, special = dq.UNKNOWN_FIELD, "unknown_field"
        elif r["kind"] in ("enum", "types") and r["special"] in (None, "other") and (
                r["special"] == "other" or (r["item"] not in QUALITY_KNOWN[r["query_id"]] if r["query_id"] in QUALITY_KNOWN
                                            else r["in_schema"] is False)):
            item, special = dq.OTHER, "other"
        else:
            out.append(r)
            continue
        pool = pools.get((r["query_id"], r["level"], item))
        if pool is None:
            pool = pools[(r["query_id"], r["level"], item)] = dict(r, item=item, special=special, key=f"{r['query_id']}|{r['level']}|{item}",
                                                                in_schema=False if special == "other" else None, values={})
            out.append(pool)
        for e, v in (r["values"] or {}).items():
            v = v if isinstance(v, dict) else {}
            had = pool["values"].get(e)
            if had is None:
                pool["values"][e] = dict(v)
                continue
            value = (had.get("value") + v.get("value") if number(had.get("value")) is not None and number(v.get("value")) is not None
                     else next((x for x in (had.get("value"), v.get("value")) if isinstance(x, str)), had.get("value")))
            base = had.get("base") if had.get("base") == v.get("base") else None
            pool["values"][e] = {"value": value, "base": base,
                                 "percent": round(100 * value / base, 1) if number(value) is not None and number(base) else None}
    return out


def insert_quality(db, run, s, queries):
    """
    The section of one source (period, data state) as it is: count, base and share of the file, nothing recomputed.
    dq_abfrage: a query of the sheet (query_id, sheet row, section, content, name, query, paths, kind), shared by the
    sources that agree in all of them, one per query_id within a source (kennung: the page's address of the query,
    #dq/<query_id>); dq_zeile: the lines of this source (normalise_quality); dq_wert: their cells per
    column of dq_le (column 0: Gesamt). Only these keys of the section are read. A suppressed count or base ("<5",
    RD only) is kept as text (wert_text, nenner_text) without a number and without a share.
    """
    where = (run["ds"], run["zr"])
    text = lambda v: "" if v is None else str(v)
    lines = normalise_quality(s)
    columns = list(dict.fromkeys([TOTAL] + s["entities"]))       # the declared LEs (quality_section refuses cells of others)
    labels = s.get("labels") if isinstance(s.get("labels"), dict) else {}
    db.execute("INSERT INTO dq_quelle VALUES (?,?,?,?)", where + (text(s.get("sheet")), json.dumps([text(n) for n in s.get("notes") or []], ensure_ascii=False)))
    db.executemany("INSERT INTO dq_le VALUES (?,?,?,?,?)", [where + (i, e, text(labels.get(e, e))) for i, e in enumerate(columns)])
    own = {}        # within a source a query is its query_id (the page addresses it by that); its texts are those of its first line
    for nr, r in enumerate(lines, 1):
        query = own.setdefault(r["query_id"], (r["query_id"], r["sheet_row"], r["section"], r["content"], r["name"], r["query"],
                                               json.dumps(r["fields"], ensure_ascii=False), r["kind"]))
        if query[1:5] + query[6:] != (r["sheet_row"], r["section"], r["content"], r["name"], json.dumps(r["fields"], ensure_ascii=False), r["kind"]):
            # two queries under one id would be shown as one, the cells of the second under the heading of the first
            raise SystemExit(f"{run['path']}: data_quality: the query_id {r['query_id']!r} is used for two queries "
                             f"({query[7]} {query[4]!r}, sheet row {query[1]} and {r['kind']} {r['name']!r}, sheet row {r['sheet_row']})")
        if query not in queries:
            queries[query] = len(queries) + 1
            db.execute("INSERT INTO dq_abfrage VALUES (?,?,?,?,?,?,?,?,?)", (queries[query],) + query)
        db.execute("INSERT INTO dq_zeile VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", where + (
            nr, queries[query], r["key"], r["level"], r["base_label"], r["item"], r["unit"], None if r["in_schema"] is None else int(r["in_schema"]),
            r["special"], r["stat"], int(r["per_case"]), int(r["by_diagnosis_code"]), r["note"]))
        for e, v in (r["values"] or {}).items():
            value, base, percent = ((v or {}).get(k) for k in ("value", "base", "percent"))
            hidden = [x if isinstance(x, str) and SUPPRESSED_CELL.fullmatch(x) else None for x in (value, base)]
            if any(hidden) and not run.get("suppressed", True):
                raise SystemExit(f"{run['path']}: data_quality, line {r['key']!r}, {e}: suppressed cell, but oncology is not suppressed "
                                 "(decision of the data holders, 26.11.2026)")
            if (run.get("suppressed", True) and r["by_diagnosis_code"] and e != TOTAL
                    and any(number(x) is not None and 0 < x < run.get("min_cell", 5) for x in (value, base))):
                # RD: a line that depends on the diagnosis codes has an LE's count or base of 1 to 4 unsuppressed (as
                # data_quality_mvh.py writes it standalone): not a section of an RD result, refused
                raise SystemExit(f"{run['path']}: data_quality, line {r['key']!r}, {e}: a count or base of 1 to 4 in a line by diagnosis "
                                 "code, not suppressed (RD suppresses these lines as its Orphacode rows)")
            if any(x is not None and number(x) is None and not h for x, h in ((value, hidden[0]), (base, hidden[1]), (percent, None))):
                raise SystemExit(f"{run['path']}: data_quality, line {r['key']!r}, {e}: value and base must be a number, null or \"<N\", "
                                 f"percent a number or null; found {(value, base, percent)}")
            db.execute("INSERT INTO dq_wert VALUES (?,?,?,?,?,?,?,?,?)", where + (
                nr, columns.index(e), None if hidden[0] else value, None if hidden[1] else base, None if any(hidden) else percent, *hidden))


def build_database(runs, series_sources, domain, synthetic, extra_files=()):
    """runs: list of dict(zr, zr_name, ds, ds_source, path, d, bounds), main run first; sets "quality" (has the section
    data_quality) in each. -> (sqlite bytes, settings for the page)"""
    cfg = DOMAINS[domain]
    main = runs[0]
    fd, tmp = tempfile.mkstemp(suffix=".sqlite")
    os.close(fd)
    db = sqlite3.connect(tmp)
    try:
        db.executescript(SCHEMA)
        # rows: union over the runs (main run first, then the newest), grouped by section in order of first appearance
        per_section, seen = {}, set()
        for run in [main] + sorted(runs[1:], key=lambda l: l["ds"], reverse=True):
            for r in run["d"]["rows"]:
                if r["key"] not in seen:
                    seen.add(r["key"])
                    per_section.setdefault(r["section"], []).append(r)
        if domain == "datenkranz":     # field sections of several sources: by path, the fill row before its values
            for s, rs in per_section.items():
                if s not in ("Einreichungen", "Fälle"):
                    rs.sort(key=lambda r: (r["item"].split(": ")[0], ": " in r["item"], r["item"]))
        rows = [r for rs in per_section.values() for r in rs]
        nr = {r["key"]: i for i, r in enumerate(rows, 1)}
        last = {}
        for i, r in enumerate(rows, 1):
            item, section, unit = r["item"], r["section"], r["unit"]
            part_of = last.get(section) if item.startswith("davon ") else None
            if not item.startswith("davon "):
                last[section] = i
            field = re.findall(r"\(([A-Za-z][\w\[\]\.]*(?:[\.\[][\w\[\]\.]*)+)\)", item)
            if domain == "datenkranz":
                field = [item.split(": ")[0]]
            meaning = f"{section}: {item}. " + (f"Anzahl; Anteil bezogen auf {r['base_label']}." if unit == "Anzahl" and r["base_label"]
                                                else "Anzahl, ohne Anteil." if unit == "Anzahl" else f"Statistik in {unit}.")
            db.execute("INSERT INTO kennzahl VALUES (?,?,?,?,?,NULL,NULL,NULL,NULL,?,?,NULL,?,?,0,?,?,?)", (
                i, r["key"], section, section, item, unit, r["base_label"], part_of,
                int("Mehrfachnennung" in item or "Mehrfachnennung" in section), meaning, f"JSON-Ausgabe von {cfg['script']}", field[0] if field else None))
        for section, n, name, art, kats in facets(main["d"]["rows"], nr, domain):
            db.execute("INSERT INTO facette VALUES (?,?,?,?,?)", (section, n, name, art, json.dumps(kats, ensure_ascii=False)))

        order = list(dict.fromkeys(l["zr"] for l in runs))
        for i, zr in enumerate(order, 1):
            l = max((x for x in runs if x["zr"] == zr), key=lambda x: x["ds"])
            db.execute("INSERT INTO zeitraum VALUES (?,?,?,?,?,?,?,?,?)", (zr, i, l["d"]["period"], l["zr_name"], *period_dates(l["d"]["period"]),
                                                                            l["d"].get("title"), l["path"].name, "\n".join(map(str, l["d"].get("notes") or []))))
        states = sorted({l["ds"] for l in runs})
        cases_r = find(rows, *CASES_ROW) or next((r for r in rows if r["unit"] == "Anzahl" and not r["base_label"]), rows[0])
        for i, ds in enumerate(states, 1):
            ls = [l for l in runs if l["ds"] == ds]
            n_cases = next((number(r["values"].get(TOTAL, {}).get("value")) for l in ls if l["zr"] == "gesamt" for r in l["d"]["rows"] if r["key"] == cases_r["key"]), None)
            db.execute("INSERT INTO datenstand VALUES (?,?,?,?,?,?,?)", (ds, i, n_cases, int(any(l["suppressed"] and not l["bounds"] for l in ls)), cfg["script"], int(ds == states[-1]),
                                                                         "; ".join(f"{l['path'].name}: {l['d'].get('title') or l['d']['period']} (Datenstand: {l['ds_source']})" for l in ls)))
            for l in ls:
                for r in l["d"]["rows"]:      # matrixzeile: position in the union, so every data state lists the rows in one order
                    db.execute("INSERT OR IGNORE INTO kennzahl_stand VALUES (?,?,?,?,NULL)", (ds, nr[r["key"]], nr[r["key"]], r["base_label"]))
        labels = {}
        for l in runs:
            db.execute("INSERT INTO datenstand_zeitraum VALUES (?,?,?,?,?,?)", (l["ds"], l["zr"], *period_dates(l["d"]["period"]), l["d"].get("title"), l["path"].name))
            labels.update({e: l["d"]["labels"].get(e, e) for e in l["d"]["entities"] if e != TOTAL})
        routes, used = {}, set()
        for le in sorted(labels):       # the page's address of an LE (#le/<route>): unique and never empty, whatever the names
            base = route(le) or "le"
            routes[le] = next(r for r in [base] + [f"{base}-{n}" for n in range(2, len(labels) + 2)] if r not in used)
            used.add(routes[le])
        for le, label in sorted(labels.items()):
            m = re.search(r"\(([^()]*)\)\s*$", label)
            db.execute("INSERT INTO le (kuerzel, ik, name, name_kurz, bezeichnung_matrix, route) VALUES (?,?,?,?,?,?)",
                       (le, m.group(1) if m else None, label, label, label, routes[le]))

        for l in runs:
            min_cell = l["d"].get("min_cell") or 5
            for r in l["d"]["rows"]:
                z = nr[r["key"]]
                for ent, v in r["values"].items():
                    c = cell(v, r["unit"], l["bounds"], min_cell)
                    if ent == TOTAL:
                        db.execute("INSERT INTO wert_stand_alle_le VALUES (?,?,?,?,?,?,?,?,?,?,?,?,NULL,?)", (l["ds"], l["zr"], z) + c)
                    else:
                        db.execute("INSERT INTO wert_stand VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,?)", (l["ds"], l["zr"], ent, z) + c)

        # data quality: each source keeps its own section (the page shows the one of the selected period and data state)
        queries = {}
        for l in runs:
            s = quality_section(l["d"], l["path"])
            l["quality"] = bool(s)
            if s:
                insert_quality(db, l, s, queries)

        for v, src, le in (("v_wert", "wert", "w.le, "), ("v_wert_alle_le", "wert_alle_le", "")):
            db.execute(f"""CREATE VIEW {v} AS SELECT w.zeitraum, {le}w.zeile, k.block, k.abschnitt, k.kategorie, k.merkmal, k.untermerkmal, k.status,
  k.teilmenge, k.einheit, w.wert, {DISPLAY.format(t='w')} AS wert_anzeige, w.unterdrueckt, w.wert_min, w.wert_max, w.anteil_prozent,
  w.anteil_prozent_min, w.anteil_prozent_max, k.bezug, w.nenner, w.nenner_text, k.mehrfachnennung, k.teil_von, k.bedeutung, w.datenstand
FROM {src} w JOIN kennzahl k ON k.zeile = w.zeile""")
        db.execute(COMPARISON.format(v="v_datenstandvergleich", le="n.le, ", new="wert", old="wert_stand", le_join=" AND a.le = n.le"))
        db.execute(COMPARISON.format(v="v_datenstandvergleich_alle_le", le="", new="wert_alle_le", old="wert_stand_alle_le", le_join=""))

        # profile: case count and key figures (domain patterns, else per section the first count with a share)
        kern = []
        for e in cfg["kern"]:
            r = find(rows, e[1], e[2])
            if r:
                kern.append({"k": e[0], "t": e[3].replace("{bezug}", r["base_label"] or "Anzahl"), "gfk": len(e) > 4 and e[4], "zeile": nr[r["key"]]})
        if not cfg["kern"]:
            seen = set()
            for r in rows:
                if (r["section"] not in seen and r is not cases_r and r["unit"] == "Anzahl" and r["base_label"] and not r["section"].startswith(CHECK_SECTIONS)
                        and isinstance(r["values"].get(TOTAL, {}).get("percent"), (int, float))):
                    seen.add(r["section"])
                    kern.append({"k": f"k{len(kern) + 1}", "t": r["item"] if len(r["item"]) <= 40 else r["item"][:39] + "…", "gfk": False, "zeile": nr[r["key"]]})
                if len(kern) == 6:
                    break
        profile = {"faelle": nr[cases_r["key"]], **{x["k"]: x["zeile"] for x in kern}}
        cols = []
        for k, z in profile.items():
            cols += [f"MAX(CASE WHEN w.zeile = {z} THEN w.wert END) AS {k}", f"MAX(CASE WHEN w.zeile = {z} THEN w.wert_anzeige END) AS {k}_text"]
            cols += [f"MAX(CASE WHEN w.zeile = {z} THEN w.anteil_prozent{s} END) AS {k}_prozent{s}" for s in ("", "_min", "_max")]
        for v, src, le in (("v_le_profil", "v_wert", "w.le, "), ("v_le_profil_alle_le", "v_wert_alle_le", "")):
            db.execute(f"CREATE VIEW {v} AS SELECT w.zeitraum, {le}{', '.join(cols)} FROM {src} w GROUP BY w.zeitraum{', w.le' if le else ''}")
        db.executemany("INSERT INTO beschreibung VALUES ('v_le_profil', ?, ?)", [(k, f"Matrixzeile {z}") for k, z in profile.items()])
        gfk = [nr[r["key"]] for r in (find(rows, a, b) for a, b in cfg["gfk"]) if r]
        gfk = gfk if len(gfk) == len(cfg["gfk"]) else []

        # time series: time_series of the main run, then --time-series; per block the page shows the last one loaded
        n_series = 0
        for i, (run, res, date, periods, series) in enumerate(series_sources):
            at = f"{date or main['ds']}T00:00:{i:02d}"
            res_text = {"month": "monat", "quarter": "quartal"}.get(res, res or "periode")
            for block, ss in series_blocks(series, (cases_r["section"], cases_r["item"]), domain):
                for b, item, unit, base_label, cells in ss:
                    for (le, per), v in cells.items():
                        if le != TOTAL and le not in labels:
                            continue
                        c = cell(v, unit, False, 5)
                        values = (run, at) + ((le,) if le != TOTAL else ()) + (per, "gesamt" if per == "gesamt" else res_text, block, item, c[0], c[1], c[2],
                                                                               None, None, base_label, None if v.get("base") is None else str(v.get("base")), c[8], c[5])
                        table = "zeitreihe_alle_le" if le == TOTAL else "zeitreihe"
                        db.execute(f"INSERT OR REPLACE INTO {table} VALUES ({','.join('?' * (len(values) + 5))})", values + (None,) * 5)
                        n_series += 1

        now = datetime.datetime.now().replace(microsecond=0)
        meta = {"erstellt_am": now.isoformat(), "erstellt_mit": f"build_dashboard.py, SQLite {sqlite3.sqlite_version}", "domaene": domain,
                "synthetisch": "1" if synthetic else "0"}
        for p in [l["path"] for l in runs] + list(extra_files):
            data = p.read_bytes()
            meta[f"quelle:{p.name}"] = f"bytes={len(data)}; sha256={hashlib.sha256(data).hexdigest()}"
        db.executemany("INSERT OR REPLACE INTO meta VALUES (?, ?)", meta.items())
        db.commit()
        bad = [f"{t}.{c[1]}" for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'") for c in db.execute(f"PRAGMA table_info('{t}')")
               if re.fullmatch(r"(?i)(tan|fall_?id|fall_?schluessel|fallnummer|case_?id|pseudonym|vorgangsnummer|patient)", c[1])]
        if bad:
            raise SystemExit(f"columns that look like case keys: {bad}")
        db.execute("VACUUM")
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise SystemExit("integrity_check failed")
        db.close()
        data = Path(tmp).read_bytes()
    finally:
        db.close()
        os.unlink(tmp)
    return data, {"kern": [{"k": x["k"], "t": x["t"], "gfk": bool(x["gfk"])} for x in kern], "profilZeile": profile, "gfkZeilen": gfk,
                  "states": states, "series_values": n_series, "quality": sum(l["quality"] for l in runs)}


# ===================================================================== page
FRAME = ('<!doctype html><html lang="de"><head><meta charset=utf8><meta name=viewport content="width=device-width,initial-scale=1,viewport-fit=cover">'
         "<title>{title}</title>"
         "<style>:root{{color-scheme:light;padding:env(safe-area-inset-top,0px) 0 env(safe-area-inset-bottom,0px)}}"
         "body{{margin:0;font:14px system-ui,-apple-system,'Segoe UI',sans-serif}}img{{max-width:100%}}[hidden]{{display:none!important}}</style></head><body>")
# stand-in for fetch (embedded database only) and the downloads capability, labelling; __VALUES__ is set by the build
PAGE_JS = r"""
(function () {
  "use strict";
  const W = __VALUES__;
  window.__jsonDash = { kern: W.kern, profilZeile: W.profilZeile, gfkZeilen: W.gfkZeilen, navA: W.navA, unterdrueckung: W.unterdrueckung };
  const b64 = (t) => { const bin = atob(t), out = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i); return out; };
  let bytes = null;
  window.fetch = async function (input) {
    const url = String(typeof input === "string" ? input : input && input.url || "");
    if (url === "rd.sqlite") {
      if (!bytes) { const el = document.getElementById("json-db"); bytes = b64(el.textContent.trim()); el.remove(); }
      return new Response(bytes.slice(), { status: 200, headers: { "content-type": "application/vnd.sqlite3" } });
    }
    throw new TypeError("Datei ohne Netz: " + url);
  };
  const TYP = { csv: "text/csv;charset=utf-8", txt: "text/plain;charset=utf-8", json: "application/json" };
  const downloads = Object.freeze({ save: async (req) => {
    if (!req || typeof req.filename !== "string" || !req.filename || req.filename.length > 512) throw { code: "bad_request", message: "filename" };
    const blob = req.data instanceof Blob ? req.data : new Blob([req.data], { type: TYP[(req.filename.split(".").pop() || "").toLowerCase()] || "application/octet-stream" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob); a.download = req.filename; a.hidden = true;
    document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 60000);
    return { status: "saved" };
  } });
  window.claude = Object.freeze({ use: (name) => Promise.resolve(name === "downloads" ? downloads : null) });
  const el = (tag, attr, ...kids) => { const e = document.createElement(tag); Object.assign(e, attr || {}); e.append(...kids.filter((k) => k != null)); return e; };
  document.querySelector(".marke-titel").append(el("span", { className: "lokal-marke", title: "Quellen: " + W.sources.join(", ") },
    "Aus JSON · Datenstand " + W.state + " · erstellt " + W.built + " · " + W.sourcesShort));
  if (W.synthetic) document.querySelector(".kontext").before(el("p", { className: "synth", role: "status" }, "Synthetische Daten – keine echten Fälle"));
  document.getElementById("fuss").after(el("div", { className: "fuss muted lokal-fuss" },
    el("p", null, el("strong", null, "Aggregate je LE, nur intern. "), "Diese Datei enthält Aggregate je Leistungserbringer (LE) und ist nur für den internen Gebrauch; nicht weitergeben oder veröffentlichen."),
    el("p", null, "Erzeugt mit build_dashboard.py am " + W.built + " aus: " + W.sources.join("; ") + "."),
    W.notes.length ? el("details", null, el("summary", null, "Hinweise der Auswertung (" + W.notes.length + ")"), el("ul", null, ...W.notes.map((t) => el("li", null, t)))) : null,
    el("p", null, "Schriften Nunito und Asap: SIL Open Font License 1.1. Bibliothek: sql.js (MIT, enthält SQLite, gemeinfrei).")));
})();
"""
PAGE_CSS = (".lokal-marke{font-size:12px;color:var(--leiste-muted);border:1px solid var(--leiste-line);padding:2px 8px;border-radius:10px;overflow-wrap:anywhere}"
            ".fuss.lokal-fuss{margin-top:6px;border-top:0;padding-top:0}.lokal-fuss p{margin:0 0 6px}.lokal-fuss ul{margin:4px 0 8px;padding-left:18px}"
            ".synth{margin:10px 0 0;padding:6px 12px;border:2px solid var(--coral-ink);background:var(--warn-soft);color:var(--coral-ink);font-weight:700;text-align:center}")


def fonts_css(vendor, pins, download):
    out = []
    for family, weights in (("Asap", (500, 600, 700)), ("Nunito", (400, 600, 700))):
        for subset in ("latin-ext", "latin"):
            data = base64.b64encode(vendor_file(vendor, f"{family.lower()}-{subset}.woff2", pins, download)).decode("ascii")
            for w in weights:
                out.append(f"@font-face{{font-family:'{family}';font-style:normal;font-weight:{w};font-display:swap;"
                           f"src:url(data:font/woff2;base64,{data}) format('woff2');unicode-range:{UNICODE[subset]}}}")
    return "\n".join(out)


NAV_QUALITY = '<a href="#dq" data-v="dq">Datenqualität</a>'      # only with a source that carries data_quality


def script_json(values):
    """
    JSON for a <script> block: "<", ">" and "&" as \\u escapes inside the strings (they occur nowhere else in JSON), so
    no text of the values can end the block or switch the HTML parser's state ("</script", "<!--", "<script", "-->",
    "]]>"); the line separators U+2028/2029 too. JSON.parse and the JavaScript parser give back the same strings.
    """
    out = json.dumps(values, ensure_ascii=False)
    for c in "<>&\u2028\u2029":
        out = out.replace(c, f"\\u{ord(c):04x}")
    return out


def build_page(template, vendor, db, values, title, text, nav, pins=VENDOR_PINS, download=True, quality=False):
    marks = {"TITEL": html.escape(title), "TEXT": html.escape(text), "NAV_A": html.escape(nav), "NAV_DQ": NAV_QUALITY if quality else ""}
    page = re.sub(r"\{\{(%s)\}\}" % "|".join(marks), lambda m: marks[m.group(1)], template.read_text(encoding="utf-8"))   # texts into the markup: escaped
    head = re.search(r'<link rel="preconnect"[^\n]*\n<link rel="preconnect"[^\n]*\n<link rel="stylesheet" href="https://fonts\.googleapis\.com[^"]*">\n', page)
    scripts = re.search(r'<script src="https://cdnjs[^"]*sql-asm\.js"></script>\n<script src="https://cdnjs[^"]*d3\.min\.js"></script>\n'
                        r'<script src="https://cdn\.jsdelivr\.net[^"]*plot\.umd\.min\.js"></script>\n', page)
    if not head or not scripts:
        raise SystemExit(f"{template}: font links or library scripts not found")
    sqljs = vendor_file(vendor, "sql-asm.js", pins, download).decode("utf-8")
    if "</script" in sqljs.lower():
        raise SystemExit("sql-asm.js contains </script")
    style = ("<style>/* Nunito (Copyright 2014 The Nunito Project Authors) and Asap (Copyright 2018 The Asap Project Authors), "
             "SIL Open Font License 1.1, https://openfontlicense.org */\n" + fonts_css(vendor, pins, download) + "\n" + PAGE_CSS + "</style>\n")
    js_values = script_json(values)
    embedded = (f'<script type="application/octet-stream" id="json-db">{base64.b64encode(db).decode("ascii")}</script>\n'
                "<script>/* sql.js 1.10.3 (asm.js build), MIT licence, https://github.com/sql-js/sql.js; contains SQLite (public domain) */\n" + sqljs + "\n</script>\n"
                + "<script>" + PAGE_JS.replace("__VALUES__", js_values) + "</script>\n")
    page = page[:head.start()] + style + page[head.end():scripts.start()] + embedded + page[scripts.end():]
    left = re.findall(r"(?:src|href)=\"(https?://[^\"]+)\"", page)
    if left:
        raise SystemExit("external addresses left: " + ", ".join(left))
    return FRAME.format(title=html.escape(title)) + page + "</body></html>\n"


# ===================================================================== main
def footer(suppressed):
    """Footer text of the page when not every run is suppressed (None: the template's text on suppression)"""
    if all(suppressed):
        return None
    exact = "nach Entscheidung der Datenhalter (26.11.2026) nicht unterdrückt, alle Werte sind exakt, auch unter 5."
    if not any(suppressed):
        return ("Nur Aggregate je LE. Keine Unterdrückung kleiner Zellen: alle Werte sind exakt, auch unter 5 (Onkologie: Entscheidung der "
                "Datenhalter vom 26.11.2026; Seltene Erkrankungen: ohne --min-cell, 02.12.2026).")
    return ("Nur Aggregate je LE. Unterdrückt wird nur bei Seltenen Erkrankungen (RD), und dort nur in den Zeilen aus den Diagnosecodes; "
            "onkologische Daten (MTB) werden " + exact
            + " RD: Unterdrückte Zellen („<5“, schraffiert) werden nie als 0 gezeigt und nie zurückgerechnet; eine unterdrückte Zelle kann auch"
            " 5 oder mehr Fälle zählen (ergänzende Unterdrückung). Eine Veränderung ist „n. b.“ (nicht berechenbar), sobald eine Seite unterdrückt ist.")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    ap.add_argument("sources", nargs="+", metavar="SOURCE", help="[name][@YYYY-MM-DD]=file.json or file.json")
    ap.add_argument("--mode", choices=("rd", "onko", "datenkranz"), help="input kind (default: detected)")
    ap.add_argument("--title", help="heading (default per mode)")
    ap.add_argument("--time-series", action="append", default=[], type=Path, metavar="FILE",
                    help="monthly/quarterly values: rd_time_series.py output (JSON or CSV), a matrix JSON with time_series, or *_zeitreihe.csv")
    ap.add_argument("--min-cell", type=int, default=0,
                    help="mode datenkranz, use case RD: suppress an LE's counts of 1 to N - 1 of the diagnosis codes, from N = 2 on; "
                         "default 0: nothing suppressed (decision of the data holders, 02.12.2026)")
    ap.add_argument("--output", required=True, type=Path, help="HTML file to write")
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--synthetic", action="store_true", help="label as synthetic data")
    g.add_argument("--real", action="store_true", help="do not label as synthetic (default: detected from LE names LE-A…, SYN-…)")
    ap.add_argument("--vendor", type=Path, default=HERE / ".vendor", help="cache of the pinned third-party files (default: %(default)s)")
    ap.add_argument("--offline", action="store_true", help="never download; the files must be in --vendor")
    ap.add_argument("--template", type=Path, default=TEMPLATE, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    for path in [parse_source(a)[2] for a in args.sources] + args.time_series:
        refuse_case_list(path)

    parsed = [(name, date, path, read_json(path)) for name, date, path in map(parse_source, args.sources)]
    mode = args.mode or ("datenkranz" if not any(is_matrix(d) for *_, d in parsed) else None)
    runs, extra = [], []
    if mode == "datenkranz":
        if args.time_series:
            raise SystemExit("--time-series is not used in mode datenkranz (the months come from the submissions)")
        for name, date, path, _ in parsed:
            subs, failed = load_submissions(path)
            ucs = sorted({s["uc"] for s in subs} | {uc for _, uc, _ in failed})
            sup = {uc: uc not in ONCOLOGY_USE_CASES and args.min_cell >= 2 for uc in ucs}
            # no "Alle" next to a suppressed use case: Alle minus an exact (MTB) or separately suppressed use case
            # (unknown) would give the RD cells away; the use cases are never added up
            alle = len(ucs) > 1 and not any(sup.values())
            if len(ucs) > 1 and not alle:
                print(f"{path.name}: no use case 'Alle' (RD and unknown use cases are suppressed, each on its own)", file=sys.stderr)
            sel = ([("Alle", set(ucs), sup[ucs[0]])] if alle else []) + [(uc, {uc}, sup[uc]) for uc in ucs]
            results, skipped = datenkranz_results(subs, failed, args.min_cell, sel)
            for (uc_name, d), (_, _, suppressed) in zip(results, sel):
                ds = date or d.get("reference_date") or datetime.date.fromtimestamp(path.stat().st_mtime).isoformat()
                runs.append({"zr_name": uc_name if not name else f"{name} {uc_name}", "ds": ds, "ds_source": "given" if date else "latest submission",
                             "path": path, "d": d, "bounds": no_complementary(d), "suppressed": suppressed})
            print(f"{path.name}: {len(subs)} submissions, use cases {', '.join(ucs)}; skipped paths (identifiers, free text): {len(skipped)}", file=sys.stderr)
    else:
        for name, date, path, d in parsed:
            if not is_matrix(d):
                raise SystemExit(f"{path}: keys rows/entities/labels/period missing (not an output of rd_evaluation_matrix.py or dnpm_evaluation_matrix.py)")
            validate_matrix(d, path)
            for r in d["rows"]:
                r.setdefault("key", f"{r['section']} | {r['item']}")
            ds, src = data_state(d, path, date)
            runs.append({"zr_name": name or period_name(d["period"]), "ds": ds, "ds_source": src, "path": path, "d": d, "bounds": no_complementary(d)})
        sections = {r["section"] for l in runs for r in l["d"]["rows"]}
        hits = {k: sum(1 for s in sections if re.search(c["detect"], s)) for k, c in DOMAINS.items() if c["detect"]}
        mode = mode or (max(hits, key=hits.get) if max(hits.values()) > 0 else "allgemein")
        for l in runs:
            # each source on its own: an RD and an oncology result together, or a --mode against the source, are refused (the
            # suppression rules differ)
            own = {k: sum(1 for s in {r["section"] for r in l["d"]["rows"]} if re.search(c["detect"], s)) for k, c in DOMAINS.items() if c["detect"]}
            kind = max(own, key=own.get) if max(own.values()) > 0 else None
            if kind and mode in own and kind != mode:
                raise SystemExit(f"{l['path']}: a result of {DOMAINS[kind]['script']}, but the mode is {mode}; one mode per page")
            # RD: suppressed only if the file says so (min_cell 2 or more; older files without min_cell: as before); since
            # 02.12.2026 the RD matrix is exact by default (min_cell 0)
            min_cell = l["d"].get("min_cell")
            l["min_cell"] = min_cell if number(min_cell) is not None else 5
            l["suppressed"] = DOMAINS[mode]["suppressed"] and l["min_cell"] >= 2
            ts_cells = (c for r in (l["d"].get("time_series") or {}).get("rows") or [] for pers in r["values"].values() for c in pers.values())
            if not l["suppressed"] and n_suppressed(list(v for r in l["d"]["rows"] for v in r["values"].values()) + list(ts_cells)):
                raise SystemExit(f"{l['path']}: suppressed cells (\"<5\"), but the file is not suppressed (oncology: decision of the data holders, "
                                 "26.11.2026; RD: min_cell below 2); rebuild it with the current scripts")
    cfg = DOMAINS[mode]

    names = list(dict.fromkeys(l["zr_name"] for l in runs))
    names.sort(key=lambda n: 0 if n.lower() in ("gesamt", "alle") else 1)
    keys = {}
    for i, n in enumerate(names):
        k = "gesamt" if i == 0 else (re.sub(r"[^a-z0-9]+", "-", n.lower()).strip("-") or f"zr{i + 1}")
        while k in keys.values() or (i and k == "gesamt"):
            k += "-2"
        keys[n] = k
    for l in runs:
        l["zr"] = keys[l["zr_name"]]
    pairs = [(l["zr"], l["ds"]) for l in runs]
    dup = {p for p in pairs if pairs.count(p) > 1}
    if dup:
        raise SystemExit(f"period and data state twice: {sorted(dup)}. Give a name or date (name@YYYY-MM-DD=file); a second resolution of "
                         "the same matrix via --time-series")
    main_run = max((l for l in runs if l["zr"] == "gesamt"), key=lambda l: l["ds"])
    runs.sort(key=lambda l: (l is not main_run, names.index(l["zr_name"]), l["ds"]))

    main_values = {(r["section"], r["item"]): r["values"] for r in main_run["d"]["rows"]}
    labels_back = {lab: e for l in runs for e, lab in l["d"]["labels"].items()}
    for l in runs:          # a label as the CSV writers escape it ('=LE): back to its entity, unless that is ambiguous
        for e, lab in l["d"]["labels"].items():
            if labels_back.setdefault(dq.text_cell(lab), e) != e:
                raise SystemExit(f"{l['path']}: the label {lab!r} reads like another one in a CSV ({dq.text_cell(lab)!r})")
    series, suppressed_series = [], []      # suppressed_series: runs ("Lauf") of the time series that are suppressed
    complementary_series = []               # ... that may have complementary suppression (older files): the page masks months
    # mode datenkranz with several use cases and no "Alle": the page shows one time series for every period, it would
    # show the main use case's months next to another use case; left out
    mixed = mode == "datenkranz" and len({l["zr_name"] for l in runs}) > 1
    if mixed:
        print("mode datenkranz, several use cases: no time series (it would show one use case's months for all)", file=sys.stderr)
    if main_run["d"].get("time_series") and not mixed:
        res, periods, ss = series_from_matrix(main_run["d"], main_values)
        series.append((main_run["path"].stem, res, main_run["ds"], periods, ss))
        if main_run["suppressed"]:
            suppressed_series.append(main_run["path"].stem)
            if not main_run["bounds"]:
                complementary_series.append(main_run["path"].stem)
    for p in args.time_series:
        series.append(read_time_series(p, labels_back, main_values))
        extra.append(p)
        hidden = n_suppressed(v for *_, cells in series[-1][4] for v in cells.values())
        # checked against its own domain, detected from its blocks: an oncology series is never suppressed, and isn't
        # read into an RD page (nor the reverse)
        meta = read_json(p) if p.suffix.lower() == ".json" else {}
        blocks = {b for b, *_ in series[-1][4]}
        if is_matrix(meta):         # a matrix given as time series: validated and detected as a source is
            validate_matrix(meta, p)
            blocks |= {r["section"] for r in meta["rows"]}
        own = {k: sum(1 for b in blocks if re.search(c["detect"], b)) for k, c in DOMAINS.items() if c["detect"]}
        kind = max(own, key=own.get) if max(own.values()) > 0 else mode
        if kind != mode and mode in own:
            raise SystemExit(f"{p}: a time series of {DOMAINS[kind]['script']}, but the mode is {mode}")
        if hidden and DOMAINS[kind]["suppressed"]:
            suppressed_series.append(series[-1][0])
            if not no_complementary(meta if isinstance(meta, dict) else {}):
                complementary_series.append(series[-1][0])
        elif hidden:
            raise SystemExit(f"{p}: suppressed cells (\"<5\"), but oncology is not suppressed (decision of the data holders, 26.11.2026); "
                             "rebuild it with the current dnpm_evaluation_matrix.py")

    label_texts = [lab for l in runs for e, lab in l["d"]["labels"].items() if e != TOTAL] + [e for l in runs for e in l["d"]["entities"] if e != TOTAL]
    synthetic = args.synthetic or (not args.real and any(SYNTHETIC.search(x) for x in label_texts))
    db, info = build_database(runs, series, mode, synthetic, extra)
    built = datetime.datetime.now()
    files = list(dict.fromkeys([l["path"].name for l in runs] + [p.name for p in extra]))
    sources = [f"{l['path'].name} ({l['zr_name']}, Datenstand {l['ds']})" for l in runs] + [f"{p.name} (Zeitreihe)" for p in extra]
    values = {
        "kern": info["kern"], "profilZeile": info["profilZeile"], "gfkZeilen": info["gfkZeilen"], "navA": cfg["nav"], "synthetic": synthetic,
        "state": ", ".join(datetime.date.fromisoformat(s).strftime("%d.%m.%Y") for s in info["states"]),
        "built": built.strftime("%d.%m.%Y %H:%M"), "sources": sources,
        "sourcesShort": ", ".join(files) if len(", ".join(files)) <= 80 else f"{files[0]} + {len(files) - 1} weitere",
        "notes": [str(n) for n in main_run["d"].get("notes") or []],
        "unterdrueckung": {"aktiv": any(l["suppressed"] for l in runs), "laeufe": suppressed_series, "fuss": footer([l["suppressed"] for l in runs]),
                           # the page's extra masking of months only for the series that may have complementary suppression (older ones)
                           "ergaenzend": complementary_series},
    }
    title = args.title or cfg["title"]
    page = build_page(args.template, args.vendor, db, values, title, cfg["text"], cfg["nav"], download=not args.offline, quality=bool(info["quality"]))
    # the leading comment: no "--", "<" or ">" of a title or file name in it (it could end the comment)
    about = f"{title}: offline dashboard built {built.isoformat(timespec='seconds')} by build_dashboard.py from {', '.join(files)}."
    about = html.escape(re.sub(r"-{2,}", "-", about), quote=False)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(f"<!-- {about} Aggregates per LE, internal use only. -->\n" + page, encoding="utf-8")
    print(f"{args.output}  {args.output.stat().st_size / 1048576:.1f} MiB (database {len(db) / 1048576:.2f} MiB); mode {mode}, "
          f"{len(names)} period(s), {len(info['states'])} data state(s), {info['series_values']} time series values, synthetic={'yes' if synthetic else 'no'}")
    for l in runs:
        print(f"  {l['path'].name}: period '{l['zr_name']}', data state {l['ds']} ({l['ds_source']})"
              + (", not suppressed" if not l["suppressed"] else "" if l["bounds"] else ", complementary suppression: no bounds")
              + ("" if mode == "datenkranz" else ", with data_quality" if l["quality"] else ", no data_quality (view Datenqualität not available)"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
