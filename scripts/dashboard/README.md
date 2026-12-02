# Offline dashboard

`build_dashboard.py` turns the JSON outputs of the evaluation scripts, or Datenkranz submissions directly, into **one
self-contained HTML file**: it opens by double click (`file://`), needs no server and no network, and contains only
aggregates per Leistungserbringer (LE). The user interface is German, like the matrices. Standard library only,
Python 3.9 or later.

```sh
# RD: one or more matrices of rd_evaluation_matrix.py, optionally its time series
python3 build_dashboard.py --mode rd matrix.json --time-series time-series.json --output RD-Dashboard.html

# Oncology: matrices of dnpm_evaluation_matrix.py (their time_series is used)
python3 build_dashboard.py --mode onko onko-matrix.json --output Onko-Dashboard.html

# Datenkranz: the export-datenkranz result or a JSON list of {case, submittedAt, content}
python3 build_dashboard.py --mode datenkranz export-datenkranz_2026-11-01.json --output Datenkranz-Dashboard.html
```

Without `--mode` the kind is detected (matrix or submissions; RD or oncology from the section names). Each source is
checked on its own: an RD and an oncology result on one page, or a `--mode` against the kind of a source, are refused.
A matrix or time series is read only as the scripts write it: the entities declared (no LE named like `Gesamt`),
labels and notes as texts, cells with a number, null or `<N` as value and base and a number or null as share; anything
else is refused. Each LE gets a unique, never empty page address (`#le/…`, column `route` of table `le`), also for
names such as `Site A` and `Site-A` or the unresolved `?`. A `--time-series` source is checked against its own domain
(a matrix given there is validated and detected like a source); a label that the CSV writers escaped (`'=LE`) is read
as its entity.

## Sources, periods and data states

Each `SOURCE` is `file.json`, `name=file.json` or `name@YYYY-MM-DD=file.json`.

- **Period** (`Zeitraum`, first switch): the name, else derived from `period` of the matrix: `Gesamt` for the whole
  export, `bis 31.12.2025`, `ab 01.01.2026` or `von – bis`. `Gesamt` comes first.
- **Data state** (`Datenstand`, second switch): the date, else `reference_date`, `cutoff`, `Stichtag YYYY-MM-DD` in
  the notes, the end of a whole-export period, the file's modification date. In mode `datenkranz`: the latest
  submission. Several files of one period with different data states give the history view: changes per LE,
  dumbbells, "now suppressed".

```sh
python3 build_dashboard.py \
  Gesamt@2026-11-12=matrix_2026-11-12.json Gesamt@2026-11-19=matrix_2026-11-19.json \
  "bis 2025=matrix_until2025.json" "ab 2026=matrix_from2026.json" \
  --time-series time-series.csv --output RD-Dashboard.html
```

`--time-series` (repeatable) takes the output of `rd_time_series.py` (JSON or CSV), a matrix JSON with
`time_series`, or the `*_zeitreihe.csv` of `dnpm_evaluation_matrix.py`. The page shows, per block, the source given
last; blocks are the partitions found in the data (categories that add up to their base, in the sections declared
mutually exclusive in `DOMAINS`, "exclusive": a section, or a group of rows of a section with the same item prefix,
such as the DIP reasons of a missing consent) and the case count. The same holds for the stacked distributions: rows
that only happen to add up to their base (two consent rows) are shown each on its own. In mode `datenkranz` with
several use cases on one page there is no monthly series (limitation: one series would show one use case's months for
all).

## What the page shows

Navigation: **Übersicht** (case count, five key figures, largest changes between
data states), **Kennzahlen** (mode `datenkranz`: **Felder**; a tree by section, each figure across all LEs, a
distribution per section, history: data states, periods, months), **LE** (table of key figures, profile of one LE,
its history). Every detail view has the tabs **Stand** and **Verlauf**. Values link to "figure × LE".

- **rd**: key figures Diagnose, Diagnoserate (closed cases), Broad Consent, GFK2, Trio, without Orphacode. LEs
  without any documented GFK2 are flagged "GFK1=GFK2" at the diagnostic rate over closed cases.
- **onko**: sequenced, GFK2 (MTB), therapy or study recommendation, recommendation started, Broad Consent, follow-up.
- **datenkranz**: per LE and use case (RD, MTB; the switch "Zeitraum" selects the use case; `Alle` only when no use
  case is suppressed, so never next to RD or an unknown use case, see Privacy): submissions by type and
  month, cases (episodes with an initial submission, state of the latest non-test submission), episodes without
  initial submission, submissions that could not be converted; for every path of the Datenkranz (generic walk,
  arrays as `[]`) the share of cases where it is filled, for the enum fields of the schema, true/false and the
  diagnosis codes the distribution of values, for dates the months. Months are those of the initial submission (submissions: of the
  submission itself).

Everything domain specific is a pattern on section and item names in `DOMAINS`; names, sections, distributions and
time series blocks come from the data. Unknown matrices get generic key figures.

### Datenqualität (modes `rd` and `onko`)

Results of `rd_evaluation_matrix.py` and `dnpm_evaluation_matrix.py` that carry the section `data_quality` (the
queries of `../data_quality_mvh/data_quality_mvh.py`, see its docstring for what is counted) get a fourth navigation
entry, **Datenqualität**:

- **Abfragen**: the notes of the section, the LEs of the source, and every query of the sheet by section and content
  with its sheet row, the Datenkranz paths it reads, the level (what is counted) and the base label, and a summary
  over all LEs. A query opens its values for Gesamt and each LE: per value the share with count/base (values of the
  schema, then values not in the schema, flagged "nicht im Schema", among them the pooled rare ones, then the special
  lines: empty list, no simple value, not readable, `(fehlt)`); the fields changed by corrections and additions, the
  episodes and the submission types the same way; fill rates with the second line per case for fields in lists;
  counts per unit as a table per LE with n, "mindestens 1", sum, mean, median, quartiles, minimum, maximum (durations:
  the statistics only); lines without numbers (period, not available) with their note.
- **Füllgrad je LE**: the fill-rate lines × LE as a heat table (switch: the share of `(fehlt)` of the value
  distributions instead), with CSV export.

The section is read by its keys, not by its German texts. Format 2 (`"format": 2`) says what a line is: `query_id`
(the query, stable across periods and data states; the view groups by it), `fields` (a list of paths), `stat` (a
statistic of a distribution), `special` (a line that is no value: `missing`, `other`, `empty_list`, `not_simple`,
`not_readable`, `no_change`, `no_previous`, `no_changes`, `not_available`), `per_case` (the second fill-rate line),
`in_schema`. A query's address in the page is `#dq/<query_id>` (URL-encoded), the same for every period, data state
and rebuild; the numbers of earlier pages (`#dq/17`) are still accepted. Format 1 (no `format`: results written before these keys existed) is still read: `normalise_quality`
in the builder brings it into the shape of format 2 once (marks from the item texts of that version of the script,
`fields` split, `query_id` built from sheet row, kind and first path as the script builds it), so the page and the
database (`dq_abfrage.kennung`, `dq_zeile.sonderfall`, `statistik`, `je_fall`, `im_schema`) know one shape only, and the
same data in both formats gives the same embedded data. Sources of both formats can be mixed in one page.

Numbers are those of the file (count, base, share; nothing is recomputed or rounded again). A cell with base 0 is
"keine Daten", never 0 %. In an RD result the lines marked `by_diagnosis_code` can have `"<5"` as an LE's count or
base: such a cell is shown hatched with the text of the file, without a share, and is never computed with; an
oncology result with such a cell is refused. Any other non-numeric cell is refused as well.

Only what `data_quality_mvh.py` writes is embedded: the cells of the declared LEs (`entities`) and texts. A section
with a cell under another name, a note or label that is no text, a line that is no object, or two different queries
under one `query_id` stops the build with the file and the reason. In the graphic of a distribution a suppressed cell
is no number (no marker, no part of the scale), and the axis reaches below 0 for negative values (days between the
boards). The CSV export and "Tabelle kopieren" of every view write a text so that a spreadsheet doesn't read it as a
formula (a leading `'` before `=`, `+`, `-`, `@`, tab or line break; a number written as text, such as `-7`, stays
as it is) and quote a text with a line break of any kind.

Each source (period and data state) keeps its own section; the switches "Zeitraum" and "Datenstand" select which one
is shown. A source without the section (a result of an older version of the scripts) shows "nicht verfügbar" for
that selection and links the sources that have it; if no source has it, the page has no such entry. Only the
aggregates of the section are embedded (tables `dq_*` of the database); every text of it reaches the page as a text
node.

Texts never become markup: the database is embedded as base64; the few values the builder hands the page as
JavaScript (notes of the result, titles of the key figures, names of the sources) are JSON with `<`, `>` and `&`
written as `\u` escapes (`script_json`), so no `</script>`, `<!--`, `<script`, `-->` or `]]>` of a text can end or
re-interpret the block, and parsing gives back the texts unchanged; title and file names are escaped where the
builder writes them into the markup and the leading comment.

## Privacy

- Only aggregates per LE. `problems[]` (case keys, TANs) of result JSONs of versions before 12/2026 is never read.
  A case list (`*_faelle_mit_auffaelligkeiten_*.csv` of `--export-case-ids-with-issues`, `*_rueckfragen*.csv` of
  earlier versions, or any CSV with the columns `Fall` or `Einreichung (tanC)`) is refused as source and as time
  series. The plausibility checks are shown as counts only (section
  "Plausibilitätsprüfungen (Anzahl Fälle)", in older results "Rückfragen an LE (…)").
- Mode `datenkranz` never outputs case keys, patient or episode ids, TANs, local case ids, free text or identifier-like
  fields: paths with a segment like `id`, `*Id`, `tan*`, `tanC`, `patient`, `identifier`, `address*`, `*name`,
  `comment`, `note`, `*text`, `description`, `*remark`, `freeText`, `Freitext`, `Bemerkung` are skipped. Values are
  shown only for an allow-list: the enum fields of the schema (the value lists of `data_quality_mvh.py` and a few
  more, `ENUM_VALUES`), true/false and the diagnosis codes in the format of their coding system (`CODE_FORMATS`:
  ORPHA, ICD-10-GM, Alpha-ID, HPO; any other as `(Code nicht im Format seines Codesystems)`). Every value outside its
  field's list is pooled as `(Wert nicht im Schema)`, a submission type outside the schema as `(anderer Wert)`; every
  other field (references, identifiers, codes, free text) shows its fill rate only, so no identifier becomes a value
  label. A path with a key outside the schema (`SCHEMA_KEYS` of `data_quality_mvh.py`) is `(Feld nicht im Schema)`.
  An episode is keyed by use case, resolved LE (site, else submitterId), patient and episode (an object as key
  independent of the order of its fields); its state is composed as in the matrices (an omitted `molecular`/`plan`
  unchanged, follow-ups by date). Submissions and failures are dated as in the matrices (`metaData.submission.date`,
  else the UTC date of `submittedAt`). Data-quality sections of older results are pooled the same way on reading. The skipped paths are listed by name in the notes of the page; the case count
  in the notes is the one shown (suppressed where the cell is).
- **Suppression applies to rare diseases (SE/RD) only.** Since 02.12.2026 the RD matrix is exact by default (`min_cell` 0): an RD result is treated as suppressed only if it says so (`min_cell` 2 or more, or no `min_cell` in older files); one that says it isn't but has `<5` cells is refused. By decision of the data holders (26.11.2026) oncology data
  is not suppressed: mode `onko` and the use case MTB of mode `datenkranz` show every value exactly, also below 5, and
  the page then says so instead of explaining suppression (footer, legends, month charts). An oncology matrix or time
  series that still contains suppressed cells (`<5`, from an older `dnpm_evaluation_matrix.py`) is refused.
- RD: only the rows that tell which disease a case has are suppressed (decision of the data holders, 26.11.2026:
  the diagnosis codes). In mode `rd` the matrix decides (`rd_evaluation_matrix.py --suppress-scope codes`, the
  default: Orphacode and the disease groups; the diagnosis status and every other row exact); the page takes its
  cells as they are. Since 27.11.2026 the matrix suppresses only counts of 1 to 4 of an LE (no complementary
  suppression, `"suppressed": {"complementary": 0}`), so the page shows the bounds 1–4 (at most the base); older files with
  complementary suppression ("<5" also 0 or 5 and more) are shown as "unterdrückt" without bounds. The page never
  shows a suppressed cell as 0 and never computes a value back. Changes are "n. b." (not computable) as soon as one side is suppressed.
  A suppressed base is kept as `nenner_text` (`<5`), apart from a missing one, in the views and on the page. Only for older files with complementary
  suppression, a month that would follow from the whole period minus the others is hidden too in the month charts;
  files of primary suppression show their cells as they are (decided per series by its own metadata).
- By default (`--min-cell 0`, decision of 02.12.2026) mode `datenkranz` suppresses nothing. With `--min-cell N`, N ≥ 2,
  it suppresses the use case RD (and submissions without a known use case) like the RD matrix, only
  in the rows of the diagnosis codes: the values of `…diagnoses[].code` (`DIAGNOSIS_CODE_PATH`; not their fill
  rate). A code of fewer than `--min-cell` cases in the use case gets no row of its own (its name would show that it
  occurs): such codes are counted together in the row `andere Codes (je unter 5 Fällen)` (`OTHER_CODES`). There an LE's
  counts from 1 to N − 1 are suppressed, nothing else (no complementary suppression: a value
  can follow from Gesamt or the months). Gesamt and every other row (submissions, cases, fill rates, other values)
  are exact, also below 5. The use case MTB is exact. There
  is no use case `Alle` next to a suppressed use case: all use cases minus the exact MTB, or minus a separately
  suppressed unknown use case, would give the suppressed RD cells away. With several use cases the page has no
  time series (it would show the months of one use case for all).
- The file is labelled "Synthetische Daten" when the LE names look synthetic (`LE-A`, `SYN-…`), `--synthetic` /
  `--real` override. The header names the source files, data states and build time; the footer says
  "Aggregate je LE, nur intern". The tables are meant for the data nodes and the LEs, not for publication.

## Third-party files

sql.js and the fonts are not in the repository. On the first run the script downloads the pinned versions and checks
their SHA-256 (`VENDOR_PINS`) into `--vendor` (default `.vendor/` next to the script, ignored by git); later runs
work offline (`--offline` never downloads). A directory with the files under their names (or Google's file names
under `fonts/`) can be given with `--vendor`.

| File | Source | Licence |
|---|---|---|
| `sql-asm.js` | sql.js 1.10.3 (asm.js build), cdnjs | MIT; contains SQLite (public domain) |
| `asap-*.woff2` | Asap (Google Fonts, latin and latin-ext) | SIL Open Font License 1.1 |
| `nunito-*.woff2` | Nunito (Google Fonts, latin and latin-ext) | SIL Open Font License 1.1 |

The embedded copies keep their licence notes; the page footer names them.

## Files and tests

- `build_dashboard.py`: the builder (inputs, Datenkranz aggregation and RD suppression, SQLite database for the page,
  page assembly).
- `template.html`: the page (HTML, CSS, JavaScript; sql.js reads the embedded database). Placeholders `{{TITEL}}`,
  `{{TEXT}}`, `{{NAV_A}}`, `{{NAV_DQ}}` (the navigation entry "Datenqualität", empty without the section).
- `test_build_dashboard.py`: synthetic data only, no network (fake third-party files):
  `python3 -m unittest discover -s scripts/dashboard`.

The page was tested in headless Chrome (file://, network blocked, light and dark, 1440 and 400 px wide): every view,
period and data state, no console messages, no network requests. Safari and Firefox were not tested automatically.
The view "Datenqualität" was tested with Playwright (the script is not part of the repository) on pages built from
synthetic results of both formats: in Chromium every number of every query, the period and data-state switches, the
LE comparison with its CSV, the search, hostile texts, 400 and 1440 px, light and dark; in Firefox and WebKit
rendering and numbers of one query per kind of line, navigation, hostile texts and the layout.
