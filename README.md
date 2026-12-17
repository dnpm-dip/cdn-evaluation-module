# DNPM - Central Data Node Evaluation Module

Computes statistics requested by stakeholders on the backups of the
[Central Clinical Data Node](https://github.com/dnpm-dip/central-data-node) (CCDN): the reports and
submissions in the `backup` collection of its MongoDB. It runs on demand, as a service container of
the central-data-node-deployment, which also provides its Docker configuration.

Each run evaluates one statistic, and needs the RSA private key (and its passphrase) matching the
public key the CCDN encrypts the backups with.

## Architecture

A run consists of two steps:

1. **Data collection** (`collect`, common to all statistics): reads the backup documents matching
   the filter given on the command line, decrypts them (RSA-OAEP-SHA256 + AES-256-CBC, reassembling
   ciphertexts the CCDN split into `largeBackupParts`) and groups them into `Case`s: all
   submissions with their reports (one per TAN) of one episode of care of a patient, i.e. with the
   same site, use case, patient and `episodeOfCare`, plus the patient's deletions.
   - The reports are always read, since they define the cases; they are small and held in memory.
     Older reports without `episodeOfCare` get the episode their submission refers to, or, like on
     the DIP node, the one of the patient record in whose period the report was created.
   - Submissions and deletions are only read if the statistic needs them. Submissions are fetched
     case by case while the cases are streamed, so they are never all in memory at once.
   - Deletions remove their TAN's report and submission, so their episode is unknown: a deletion
     event is attached to all cases of its patient, or forms a case of its own if none are left. A
     manual deletion notice names no patient, so it always forms a case of its own.
   - An unreadable report or deletion is left out on its own, a case with an unreadable submission
     as a whole; both are counted.
2. **Aggregation** (`statistics`, one implementation per statistic): computes tables from the cases.

The result is JSON: the tables plus everything needed to interpret and reproduce them (statistic,
module version, filter, parameters, numbers of documents read and cases left out). The tables are
written row by row, so the notes and the numbers of the collection follow them.

## Usage

```
run <statistic> [options]   Runs a statistic on the backups
list                        Lists the available statistics and their parameters
quarter-report [YYYY-Qn]    Writes the appendices of the quarter report to the BfArM (see below)
help                        Shows all options
extract-scripts [DIR]       Copies the Python scripts (see below) onto the host (Docker image only)
```

Filters on the unencrypted fields (combined with AND; lists comma-separated or the option repeated):

| Option | |
|---|---|
| `--site CODE[,CODE...]` | Site code(s), e.g. `UKT,UKFR` |
| `--usecase UC[,UC...]` | `MTB` and/or `RD` |
| `--from DATE` | Cases with a submission at or after DATE (ISO, e.g. `2026-01-01` or `2026-01-01T12:00`) |
| `--until DATE` | Cases with a submission before DATE (exclusive) |

The time frame selects whole cases: those with at least one submission in it, with all their
submissions, also those outside of it. Cases without submissions (deletions only, since a deletion
removes its submission) are selected by the time of their deletions instead.

Statistic-specific parameters are set with `--param NAME=VALUE`, see `list`.

Configuration, each as option or environment variable:

| Option | Environment variable | |
|---|---|---|
| `--mongodb-uri URI` | `CCDN_MONGODB_URI` | Same as for the CCDN, e.g. `mongodb://mongodb:27017/ccdn` |
| `--key FILE` | `CCDN_BACKUP_PRIVATE_KEY_PATH` | RSA private key, PKCS#8 PEM, as created per the deployment's README |
| `--passphrase-file FILE` | `CCDN_BACKUP_KEY_PASSPHRASE` | The key's passphrase; prompted for if neither is given (needs a terminal) |
| `--output DIR` | `CCDN_EVALUATION_OUTPUT_DIR` | Writes `<statistic>_<time>.json` and one CSV per table into DIR, instead of JSON to stdout |

There is deliberately no option for the passphrase itself, since command lines end up in the shell
history and process list.

Logs go to stderr, so stdout carries only the result. Exit codes: `0` success, `1` failure,
`2` result written, but documents couldn't be read and were left out (see the log).

Example, the quarterly submission counts of 2026 for two sites:
```
run submission-counts --site UKT,UKFR --from 2026-01-01 --until 2027-01-01 --param period=quarter
```

For evaluations not implemented as statistic, `export` writes all matching documents as stored,
with their content decrypted, e.g. the reports and submissions of one site:
```
run export --site UKT --output /out
```

`export-datenkranz` writes the submissions converted into the BfArM "Datenkranz" schema (oncology
for MTB, rare diseases for RD) by the mappings of
[bfarm-schema-dto-model](https://github.com/dnpm-dip/bfarm-schema-dto-model), listing those that
couldn't be read or converted with the error. The submitter and data node IDs come from the
mappings' config, given as file in `CCDN_BFARM_MAPPINGS_CONFIG_FILE`, else its built-in defaults;
submissions of sites missing there fail with `key not found: <site>`. The central-data-node's own
`config.json` has that format, so in
[central-data-node-deployment](https://github.com/dnpm-dip/central-data-node-deployment) the
evaluation service uses it by default (`/ccdn_config/config.json`) and knows the same sites as the node.
```
run export-datenkranz --site UKT --usecase RD --output /out
```

The RD evaluation matrix (Auswertematrix) is computed from such an export by
`scripts/rd_evaluation_matrix/rd_evaluation_matrix.py`, in Python (standard library only) and on
the Datenkranz alone, so that it can be shared with the other KDKs. It reports every value in total
and per Leistungserbringer (an LE's counts of 1 to 4 in the rows derived from the diagnosis codes suppressed, nothing
else, see below), and counts the cases that fail a plausibility check per LE (section `Plausibilitätsprüfungen
(Anzahl Fälle)`). Specification: `docs/rd-evaluation-matrix.txt`. Export without `--until`, since later
follow-ups determine the status of a case, and set the evaluation period in the script instead:
```
python3 scripts/rd_evaluation_matrix/rd_evaluation_matrix.py /out/export-datenkranz_<time>.json \
  --orphanet en_product7.xml --from 2024-07-01 --until 2026-01-01 --xlsx --output matrix
```
This writes `matrix.json`, `matrix.csv` (long table LE | Abschnitt | Kategorie | ... for per-LE
analyses) and, with `--xlsx`, `matrix.xlsx`: a workbook with one line per row of the matrix and one
column per LE, sheets `Anzahl` (counts and values), `Basis` (the base of each count), `Anteil %` (shares),
`Datenqualität` (see below) and `Hinweise` (notes). It is written by the script itself with the standard library
(`scripts/data_quality_mvh/result_xlsx.py`), needs no template and no openpyxl, has the numbers of the JSON (also a
suppressed `<5`). `result_xlsx.py matrix.json` writes it from a result of an earlier run.
To fill a styled template instead, `scripts/rd_evaluation_matrix/fill_template.py matrix.json <template.xlsx>` remains
(openpyxl; the template isn't part of the repository; a template made before 12/2026 has the old section name
`Rückfragen an LE (…)` in its row keys and is refused: recreate it with `--new-template`).
By default no output contains a case key, TAN, episode or patient id: the scripts write no case lists (Rückfragen,
until 11/2026 `*_rueckfragen*.csv` and `problems` in the JSON), only the counts. Sites clarify their individual cases
in their own systems, not from these outputs. `--rueckfragen-per-le` of earlier versions is accepted and has no effect
(one line on stderr); it does not switch the case lists on.

**Case lists only on request: `--export-case-ids-with-issues`** (off by default; `rd_evaluation_matrix.py`,
`dnpm_evaluation_matrix.py`, `monthly_matrices.py` for the total and every period). It writes the cases with issues
of each LE into a file of that LE alone, `<output>_faelle_mit_auffaelligkeiten_<LE>.csv` (Prüfung, the category of
`Plausibilitätsprüfungen (Anzahl Fälle)`; LE; Fall, the case key; Einreichung (tanC); Detail), and no file of all LEs;
two LEs whose names give the same file name are refused, and a case whose LE is unknown (neither site nor submitterId)
goes to no file. A run refuses an output stem with case files of an earlier run beside it (also the
`_rueckfragen*` of earlier versions): remove them or choose another `--output`. Texts of the export in the CSVs (LE,
case key, TAN, detail) are written so that a spreadsheet doesn't read them as formulas. The files contain case identifiers: each is for the LE
concerned only and must not be passed on to anyone else (the scripts say so on stderr). The JSON, CSV, `_zeitreihe.csv`
and xlsx are the same with and without the option, and the dashboard refuses such a file.
For a total matrix together with matrices per quarter, use `monthly_matrices.py` (below), not separate runs. `--orphanet` is the Orphadata linearisation
(https://www.orphadata.com/data/xml/en_product7.xml), needed for the disease groups.
Tests: `python3 -m unittest discover -s scripts/rd_evaluation_matrix`.

Small-cell suppression (`--min-cell N`, default 0): **by default nothing is suppressed**, every count is exact
(decision of the data holders, 02.12.2026; `"min_cell": 0` and `"suppressed": {"cells": 0, "complementary": 0}` in the
JSON). Only with `--min-cell N`, N ≥ 2, the diagnosis codes are suppressed, and only primarily (26. and 27.11.2026): in the rows that tell *which* disease a case has, the
rows derived from its diagnosis codes (Orphacode, and the ICD-10 codes of the neuromuscular group; `CODE_SECTIONS`,
`CODE_ITEMS` in `rd_evaluation_matrix.py`), an LE's count of 1 to N − 1 is shown as `<N`:
- `Orphacode` (without Orphacode, `noMatchingCodeExists`),
- `Erkrankungsgruppen gesamt`, `Erkrankungsgruppen Adult (ab 18)`, `Erkrankungsgruppen Pädiatrisch (unter 18)`,
  each group with its status rows (group × status),
- the row `Plausibilitätsprüfungen (Anzahl Fälle) | Diagnose ohne Erkrankungsgruppe`.

The bases of the code rows are suppressed with them where they are 1 to 4 (the cases of a disease group, base of its
status rows), except those that count no code (`EXACT_CODE_BASES`). Gesamt and every other count, share and duration
statistic are shown exactly, also below 5, including the diagnosis status rows. **There is no complementary
suppression**: a suppressed count can follow from shown sums (Gesamt minus the other LEs, a group minus its other
status rows, the total matrix minus the other quarters); every `<5` is a count of 1 to 4
(`"suppressed": {"cells": n, "complementary": 0}` in the JSON). The tables are for the data nodes and the LE
concerned, not for publication. `--suppress-scope` has `codes` only; the former `diagnoses` and `all` are refused
with a hint, and results written with them are still read by `fill_template.py` and the dashboard. The submissions
of an episode are ordered by `submittedAt` parsed as a time (time zones to UTC), as in the oncology matrix, a
submission without a readable `submittedAt` by its `metaData.submission.date`; the latest one gives the case's state.
As in the oncology matrix, a submission the export couldn't convert counts in the period of its `submittedAt` (stale
only if it came after the latest converted submission of its case, whatever the period of the case, and both have a
readable time), an episode without initial submission in that of its first submission; an undated one only in a run
without `--from`/`--until` (also in the time series). A `libraryType` the schema doesn't have is tallied as
`anderer Wert (nicht im Schema)` and not sequenced; a submission without `metaData.submission.type` makes its case
unreadable. A birth date after GFK1 (or more than 130 years before) is the plausibility check `Alter unplausibel`;
such a case is in the age row `unbekannt (Alter unplausibel)` and in no age group (oncology: `nicht angegeben`).
Every research provision of a broad consent counts: an expired permit doesn't take back its renewal, and an explicit
denial in effect at the date beats a permit. Follow-up and death dates given as a month count as its 15th, as on the
timeline. The LE names `Gesamt`/`gesamt` are refused, and so is an export with a table name
twice.

Follow-up (sections `Follow-up (Fälle mit GFK2)`, `Dauer GFK2 bis erstes Follow-up`,
`Follow-up: Pflichtfelder (Follow-up-Einträge aller Einreichungen)`, not code rows, so exact), the same
schedule logic as the follow-up SOP metrics of the oncology matrix, with one interval for RD
(`--follow-up-months`, default 12), all at `--reference-date`. The follow-ups are those of all submissions
(`followUp.followUpRds[]`), each once.
- Base: the cases with GFK2. `mit Follow-up`: at least one follow-up entry.
- `Stand am Stichtag`, a partition of the base: `verstorben` (`vitalStatus` deceased in a follow-up, no further
  follow-up due); `noch nicht fällig` (GFK2 less than one interval before the reference date); `fällig, aktuell`
  (a `followUpDate` in the interval before the reference date, counted back from it: after the reference date
  minus the interval, up to the reference date); `fällig, überfällig` (none). `Follow-up aktuell,
  von fälligen` = current / (current + overdue).
- `Dauer GFK2 bis erstes Follow-up`: days from GFK2 to the earliest `followUpDate` on or after GFK2; count,
  mean, median, quartiles (QUARTILE.INC), minimum, maximum.
- Mandatory fields per follow-up entry: `followUpDate` readable, `vitalStatus` living or deceased,
  `diagnosisEstablished` given; `deathDate` of the entries with `vitalStatus` deceased.

The RD time series keeps its own follow-up block (`--follow-up-due-days`, "fällig: … innerhalb der Frist"); the
quarterly matrices (`monthly_matrices.py --follow-up-months`) contain the sections above per period.

Time series of the matrix's key figures, per quarter (default) or month (`--period`), in total and per Leistungserbringer, are
computed from the same export by `scripts/rd_evaluation_matrix/rd_time_series.py`, also standard library
only. It uses the functions of `rd_evaluation_matrix.py`, so that cases, LEs, the status of a case and the
validity of its broad consent are defined in one place: over the whole period (Zeitraum `gesamt`) its figures
equal those of the matrix. By the period of a case's initial submission (the date `--from`/`--until` refer
to) it reports
- the cases,
- the broad consent of the latest submission: transmitted, valid, valid of the transmitted ones
  (Zustimmungsquote), why not valid (denied, expired, no research provision) and why not transmitted
  (`metaData.researchConsents[].noScopeJustification`),
- the diagnosis status of all cases and of the closed ones, as the sections of the matrix,
- the follow-ups: cases with a follow-up submission and with follow-up content, of all cases and of those
  with GFK2; median and quartiles of the days from GFK2 to the first follow-up,
- the process timeline (block `Zeitstrahl: Tage relativ zur GFK1`): per milestone M (MV-Einwilligung =
  earliest `mvConsent.scope[].date` of domain `mvSequencing`, Symptombeginn = `case.diagnosisRd.symptomOnsetDate`
  without `1800-01`, ZSE-Erstkontakt = earliest `case.priorRds[].zseContactDate`, GFK2, Erstmeldung beim KDK =
  date of the initial submission, Erstes Follow-up = earliest `followUpRds[].followUpDate`) the lines
  `M: Fälle` (cases with an offset, base: the cases) and `M: 1. Quartil (Tage)`, `M: Median (Tage)`,
  `M: 3. Quartil (Tage)` (the quartile of date(M) − GFK1 in days as the value, QUARTILE.INC, left empty below
  `--min-cell` values; no minimum or maximum, they are single cases). For GFK2, Erstmeldung and Erstes
  Follow-up, which must follow GFK1, `M: unplausibel (vor GFK1)` counts offsets < 0, which are left out of
  `M: Fälle` and the quartiles. `ohne GFK1: Fälle` counts the cases that can't be evaluated for want of a
  GFK1 (`metaData.molecularBoardDecisionDate`). Dates given as a month (`YYYY-MM`) count as the 15th,

and by the calendar period of the submissions themselves their number by type, the submissions the export
couldn't convert and the episodes without initial submission, e.g. to reconcile with the number of
Meldebestätigungen.
```
python3 scripts/rd_evaluation_matrix/rd_time_series.py /out/export-datenkranz_<time>.json \
  --from 2024-07-01 --until 2026-11-01 --period quarter --follow-up-due-days 365 --output time-series
uv run --with matplotlib python scripts/rd_evaluation_matrix/plot_time_series.py time-series.csv \
  --output time-series
```
This writes `time-series.csv` (long table LE | Zeitraum | Block | Kennzahl | Wert | Bezug | Nenner | Anteil_% |
Median | Q1 | Q3 | n) and `time-series.json`, and from the CSV `time-series.pdf` and
`time-series_<figure>.png`: per figure one page of small multiples, a panel per LE with the total as
reference line, ordered by the value of the LE over the whole period (`--order`).

Three things to know when reading the figures:
- The Zustimmungsquote (valid, of the transmitted consents) is an upper bound of the share of patients who
  agreed: who declines without signing has no consent transmitted, but the justification
  `patient refuses to sign consent`. A second rate counts these cases in its base. For exports of DIP nodes
  the justifications are missing ("ohne Begründung"), as long as the Datenkranz mapping of
  bfarm-schema-dto-model doesn't write `noScopeJustification`; until then both rates are upper bounds.
  The reason the DIP submission itself states (`metadata.reasonResearchConsentMissing`) is counted in the lines
  "nicht übermittelt, Grund laut DIP: …" per LE and period, read from the column `reasonResearchConsentMissing`
  of the export when the export has it (see export-datenkranz).
- By the period of the initial submission, a recent period holds only the early follow-ups, so its
  follow-up rates are lower and its durations shorter. With `--follow-up-due-days N` the lines
  "fällig: … innerhalb der Frist" compare between periods: cases whose GFK2 is at least N days before
  `--reference-date` (best the date of the export), follow-ups within N days of the GFK2.
- Neither output contains case keys or TANs. The cells per LE and month are small: the tables are meant for the
  data nodes and the LE concerned, not for publication, and not to be handed out next to the quarterly matrices
  (months and quarters
  aren't suppressed together: a quarter is the sum of its months). As in the matrix only the rows derived from the
  diagnosis codes are suppressed; the time series has none, so every figure is exact, also `Diagnosestatus (alle
  Fälle)` and `Diagnoserate (abgeschlossene Fälle)` (`--suppress-scope all` was removed on 27.11.2026).

The tests run with those of the matrix (`python3 -m unittest discover -s scripts/rd_evaluation_matrix`);
those of the plots are skipped without matplotlib.

The data quality queries (sheet "Datenqualität_KDK" of `Daten Qualitätsabfragen und Statistik.V4sb_cs30112026.xlsx`,
the revision of 30.11.2026 with the columns "Ausleitung an BfArM" and "Aggregationsebene") are computed from such an
export by `scripts/data_quality_mvh/data_quality_mvh.py`, a single file with the standard library only, so that other
data nodes can use it. It reads the export row by row (twice), so it isn't limited by memory. The row numbers in
the output are those of that sheet; rows marked there as dropped are left out, except the RD variant fields (rows 29
to 36). Values and paths are those of the BfArM schema, not the spellings of the sheet.
- **Unit**: cases, not submissions. An episode with an initial submission is one case, counted once in its last
  state whatever corrections, additions and follow-ups it has: the latest submission, `molecular` and `plan` of the
  latest submission that has them, the follow-up entries of all submissions, each once (as the two matrix scripts
  build their cases). A later submission without `molecular` or `plan`, also a correction, leaves them unchanged
  (decision of the data holders, 02.12.2026; the RD matrix too takes the variants of the latest submission with
  `molecular`). A follow-up event is its `followUpDate` within the episode: a later submission's version of it (a
  correction) replaces the earlier one and counts once; follow-ups of different dates stay separate (02.12.2026, the
  same in the RD and oncology matrices). The research consents (rows 11 to 14) are evaluated in the state of the initial submission.
  Only rows 6 (submission types) and 7 (fields changed by corrections and additions) count submissions.
- **Period**: `--from`/`--until` select the cases by the date of their earliest initial submission, the submissions of
  rows 6 and 7 by their own date. `--per-quarter` also writes one file per calendar quarter with data
  (`<output>_<YYYY>-Q<n>.csv`).
- **Level and base**: every line names what it counts (column `Ebene`: Fall, Variante, Empfehlung,
  Follow-up-Eintrag, ...) and its base (column `Bezug`, e.g. "RD-Fälle mit Erstmeldung im Zeitraum", "Varianten",
  "Therapieempfehlungen", "Follow-up-Einträge"), and has per column group (Gesamt, each LE) the count, the base and
  the share. Enum fields list the values of the schema and `(fehlt)`. Every value not in the schema is counted in
  the line `(Wert nicht im Schema)`, whatever its frequency, and the line `(Anzahl verschiedener Werte nicht im Schema)`
  gives how many distinct ones there are, never their texts (decision of the data holders, 02.12.2026): such a value
  can be anything, also an identifier put into the wrong field, and the lines go to every LE. In row 7 (changed
  fields, comparing the effective states before and after a submission, so an omitted `molecular` or `plan` is no
  change) a field whose path has a key outside the schema is counted as `(Feld nicht im Schema)`. Fill rates count the field
  the line names (a variant has `genes[].code` if one of its genes has a code). Fill rates
  of fields within a list (the variant fields, ...) come at both levels: elements with the field, and cases with at
  least one such element. Complex biomarkers are per case. Counts per unit (variants per case in total and by
  type, recommendations, prior procedures and follow-ups per case, HPO terms per follow-up, variants per study
  recommendation, days between the two boards) are distributions: units with at least one, sum, mean, median,
  quartiles, minimum, maximum, with the number of units as base.
- **Per LE**: the LE is the site of the export, else the submitterId, as in the matrices. `--per-le` also writes one
  file per LE (`<output>[_<quarter>]_<LE>.csv`) with the columns of that LE and of all LEs, for feedback to the LE.
- **No suppression**: only rows by diagnosis code are suppressed in this project, and these queries have no row per
  diagnosis code. Two lines of row 23 depend on which codes a case has (`noMatchingCodeExists` of the cases without
  Orpha code, and of those with fewer than three code systems). The script writes them as they are;
  `rd_evaluation_matrix.py` suppresses them in its result like its own Orphacode rows when run with `--min-cell N`
  (an LE's count or base of 1 to N − 1 as `<N`, primary only; by default not). The files are for the data nodes and the LE concerned, not for publication.
- What the Datenkranz can't answer stays as a line "nicht verfügbar" with the reason (consistency of the main
  diagnosis with the follow-up, correctness of the topography code against the ICD-O-3 catalogue).
```
python3 scripts/data_quality_mvh/data_quality_mvh.py /out/export-datenkranz_<time>.json \
  --from 2026-01-01 --until 2027-01-01 --per-quarter --per-le --output datenqualitaet.csv
```
The same queries are part of the results of the two matrix scripts: `rd_evaluation_matrix.py` adds the metadata and
RD rows for its cases and `dnpm_evaluation_matrix.py` the metadata and oncology rows (diseaseType oncological and
hereditary, as its matrix) under `data_quality` of the result JSON, for the same period and LEs as the matrix, by
calling `data_quality_mvh.py`; the workbook (`--xlsx`) has them as sheet `Datenqualität` and the dashboard as view
"Datenqualität". Its cases are dated as in the matrix it belongs to (RD: by the first initial submission sent;
oncology: by the earliest one, a submission without `metaData.submission.date` by the time of the export). The
section counts every episode with a dated initial submission, also a case the matrix counts as not evaluable in its
plausibility checks, so its case count can be higher than that of the matrix; its notes say this, and for RD also that
variants and recommendations are those of the last state described above, while the matrix reads the variants of the
latest submission with `molecular` and the recommendations of all submissions. The columns are the LEs of the matrix: submissions
(rows 6 and 7) of an LE without a case or plausibility check in the period are in Gesamt only. It is exact, except the two
lines of row 23 named above in the RD result.
A line of the section says what it is for programs, so that none has to read the German labels (`"format": 2` of
the section): `query_id` (stable id of the query: sheet row, kind and first path), `fields` (the paths, as list),
`kind`, `level`, `base_label`, `item`, `values` per LE, and the marks `stat` (a statistic of a distribution:
`at_least_one`, `sum`, `mean`, `median`, `q1`, `q3`, `min`, `max`), `special` (a line that is no value of the field:
`missing`, `other` for the pooled rare values, `empty_list`, `not_simple`, `not_readable`, `no_change`, `no_previous`,
`no_changes`, `not_available`), `per_case` (the second fill-rate line of a field in a list), `in_schema` (a value:
whether the schema has it; `null` for a special line and for a field without a list of values) and
`by_diagnosis_code`. The CSV and the workbook are unchanged by these keys.
Tests: `python3 -m unittest discover -s scripts/data_quality_mvh`.

The RD and oncology matrices for a whole period together with one matrix per calendar quarter (one evaluation
per quarter of initial submission, with `--xlsx` one workbook each, Q4/2025 = Erstmeldung 2025-10-01 to before 2026-01-01; oncology
also per month with `--matrix dnpm --period month`) come from one run of `scripts/monthly_matrices/monthly_matrices.py` (standard
library only, on PROD). It parses the export once for RD and oncology and writes `<dir>/rd/rd_<period>.json` and
`<dir>/dnpm/dnpm_<period>.json` (`<period>` = `YYYY-Qn` or `YYYY-MM`), and the total matrix of exactly these
periods as `<period>` = `gesamt`. The first period is that of the earliest initial submission in the export, so
there are no empty leading periods; `--from`/`--until` (`YYYY-MM` or `YYYY-Qn`) narrow the range.
- RD (SE): **only per quarter**, `--period month` is refused for `--matrix rd` and `both` (monthly RD cells are
  small). Exact by default; with `--min-cell N` each file, the total and every quarter, is suppressed on its own,
  primary only (see above): a quarter's suppressed count can follow from the total and the other quarters. `--min-cell` and `--follow-up-months` apply to
  the RD matrices.
- Oncology: **not suppressed** (decision of the data holders, see `scripts/dnpm_evaluation_matrix/README.md`); the
  total matrix carries the time series by the same periods.

`--reference-date` is the same for all periods. By default no file contains case keys or TANs; with
`--export-case-ids-with-issues` the case files per LE are written for every period (see above). An `--output-dir`
with files of an earlier run is refused (`--replace` replaces them: the files this script names `rd_<period>…`/
`dnpm_<period>…`, also the case lists `*_faelle_mit_auffaelligkeiten_*.csv` and the `*_rueckfragen*.csv` of versions
before 12/2026, exactly as named, without case, and nothing else): an old period's JSON would otherwise end up next to
the new ones. Every result of both use cases is computed and written into one private staging directory of the run
(`.staging-…`) before anything is published; then every destination is checked (a directory or an unwritable folder
refuses the run), the earlier files are moved aside into the staging directory and the new ones into place, and on an
error the earlier ones are restored: a failing run leaves the earlier delivery as it was, and cleans up only its own
staging directory. Case files in a staging directory an interrupted run left are refused. Options such as
`--delimiter` are checked before anything is read, deleted or written. `rd_evaluation_matrix.py` and
`dnpm_evaluation_matrix.py` publish their files the same way, and find case files beside the output stem without case.
Every result has the data-quality queries of its use case and period under `data_quality`. With `--xlsx` each result
is also written as workbook (`rd_<period>.xlsx`, `dnpm_<period>.xlsx`, also `gesamt`; sheets as above), in the same run and without a template:
```
python3 scripts/monthly_matrices/monthly_matrices.py /out/export-datenkranz_<time>.json \
  --orphanet en_product7.xml --reference-date 2026-11-24 --xlsx --output-dir quarterly
```
`scripts/monthly_matrices/fill_monthly.py` (openpyxl, outside of PROD) is only needed to fill a styled template from
the results by `fill_template.py` (`uv run scripts/monthly_matrices/fill_monthly.py quarterly`); it writes
`<kind>_<period>.xlsx` too, so use it instead of `--xlsx`, not in addition. For oncology, a template is created from
the rows on the first run (`<dir>/Auswertmatrix_MTB_Template.xlsx`, or `--dnpm-template`).
`--until` is exclusive (the periods starting before it); `--matrix rd|dnpm` restricts to one of them,
`--matrix dnpm --period month` writes the oncology matrices per month and their total. Tests: `python3 -m unittest discover -s scripts/monthly_matrices`.

### Quarter report (Quartalsbericht)

`quarter-report` writes the appendices 1 ("Gesamtübersicht", one row per site) and 2 ("Datensätze", one row per
submission) of the data node's quarter report, as specified in `docs/Handreichung zu Quartalsbericht Datenknoten.pdf`,
one file each per use case (clinical data node ID), and lists the deletions of the quarter. It replaces
`docs/create-quarter-report.sh`, which fetched the MVH reports and submission reports from the DIP nodes: the files
have the same names, columns and format (tab-separated, several values within one separated by `;`), into
`<output>/Q<n>_<year>/`:
```
docker compose run --rm evaluation quarter-report 2026-Q4            # default: the last completed quarter
quarter-report 2026-Q4 --site UKT --usecase RD --mongodb-uri mongodb://mongodb:27017/ccdn --output /out
```
- `1-Gesamtübersicht_<KDK>_<n>_<year>.csv`, `2-Datensätze_<KDK>_<n>_<year>.csv`: the appendices for the BfArM.
- `Löschungen_<KDK>_<n>_<year>.csv`: the deletions of the quarter (site, TAN, time, `event` of the DIP node and/or
  `manual` via `backup-delete.sh`), for the data node only: no part of the delivery.
- `Hinweise_Q<n>_<year>.txt`: notes for the text of the report and on the data (also in the log).

Data: the reports (Prüfberichte) in the collection `quarter-reports`, which the central-data-node keeps of every
submission once it is confirmed to its DIP node, with or without Model Project consent (the `backup` collection
only has those with), by the creation time of the report; and the deletion documents of `backup`, by the time of
deletion. All of it is read from unencrypted fields, so no key is needed. Reports confirmed before the
central-data-node version that introduced `quarter-reports` aren't in it.

Compared to the shell script:
- `number_of_deletions` is given: the TANs deleted in the quarter, each once, whenever they were submitted. A deleted
  submission is removed from `quarter-reports` too, so it is in neither the counts nor appendix 2, even if submitted
  in the quarter; the deletions file lists them instead.
- `number_of_mv_consent_revocations_index` and `number_of_research_consent_revocations_index` are given: the
  submissions whose report marks the consent as revoked compared with the patient's previous submission, as the DIP
  node determines it. The `_not_index` columns stay `NA` (the clinical data concern the index patient only), as does
  `number_of_failed_qcs`: submissions failing validation are rejected by the DIP node and never reach the data node,
  so `data_quality_check_passed` is always `yes`.
- `researchConsent.noScopeJustification` is written as the schema's value (e.g. `patient refuses to sign consent`),
  not as the DIP code, and missing values as `NA`, as the Handreichung spells it (the script wrote `N/A`).
- `has_mv_consent`/`has_research_consent` are `NA` for reports without consent status (older DIP node versions).
- A site that took part in a use case before gets a row of zeros in appendix 1 for a quarter without submissions.

The IDs (`clinicalDataNodeId`, `submitterId`) come from the config of the BfArM mappings, as for
`export-datenkranz`; a site missing there gets `NA` and a note. Backed up reports of the quarter that aren't yet in
`quarter-reports` (still being processed) are counted in a note: rerun the report once they are through. Exit code
`2` if documents couldn't be read and were left out.

### Running the scripts on the host

The Python scripts under `scripts/` evaluate the exports outside of the container. The Docker image
ships them (without tests and data), so that on PROD they can be unpacked into a host directory
and run there manually, in the version matching the module that wrote the export:
```
docker run --rm -v "$PWD/scripts:/scripts" ghcr.io/dnpm-dip/cdn-evaluation-module:<version> extract-scripts
python3 scripts/rd_evaluation_matrix/rd_evaluation_matrix.py export-datenkranz_<time>.json ...
```
If the module is a service of the deployment's Compose file, use the service name instead; this
takes the image version the deployment pins:
```
docker compose run --rm -v "$PWD/scripts:/scripts" <service> extract-scripts
```
Both start a new container from the image rather than naming a running one: the directory is
mounted when a container is created, which a running container can't do afterwards.
The directory must be mounted; create it beforehand (`mkdir scripts`), otherwise Docker creates
it owned by root. Files of the same name are
overwritten, others like results are kept; the copies get the owner of the directory, and
`VERSION.txt` records the module version they come from. The scripts need Python 3 on the host,
`fill_template.py` openpyxl and `plot_time_series.py` matplotlib; the workbooks of `--xlsx` need neither.

Large submissions are decrypted in memory; for more heap, set `JAVA_OPTS=-Xmx4g` in the container.
`export` and `export-datenkranz` stream the documents into the output case by case, so only one
case (and the reports, see above) is held in memory at a time.

## Adding a statistic

When stakeholders request a new statistic:

1. Implement `de.dnpm.ccdn.evaluation.statistics.Statistic` as an object in that package, see
   `SubmissionCounts` (reports only) or `MtbDiagnoses` (reads the submissions) as examples:
   - `name`: the kebab-case name to run it by. Never change it once released, since stakeholders
     and scripts refer to it.
   - `documentTypes`: only what's needed. Reports are small (and always read, since they define the
     cases), submissions may be several MB each.
   - `parameters`: statistic-specific options with defaults, validated before the run.
   - `restrict`: e.g. to the use case it applies to.
   - `aggregate`: fold over the cases (they can be traversed only once) into `Result` tables.
     Tables too large for memory, like those of the exports, can instead be streamed: rows given
     as an `Iterator` over the cases are written while the cases are read (see `Export`), and the
     notes are evaluated after the tables, so they can report counts of the streamed rows.
     A case may hold several submissions (`Case.submissions`, ordered by time).
     Read submissions through the dnpm model (`SubmissionDocument.as`, `.mtb`, `.rd`); reading only
     the parts needed, e.g. `(json \ "diagnoses").validate[List[MTBDiagnosis]]`, tolerates
     deviations elsewhere in records from older DIP node versions.
     Add notes on anything needed to interpret the tables, e.g. cases left out.
2. Register it in `Statistics.all`.
3. Add tests to `StatisticsTests`, with cases built from `Fixtures`.
4. Merge with a conventional commit message (`feat: statistic ...`): release-please then opens a
   release PR, whose merge builds and publishes the Docker image. Once the deployment pulls it,
   the statistic can be run (and rerun with other filters) by its name.

## Building
`sbt test` runs the tests, `sbt assembly` creates `target/scala-2.13/dnpm-ccdn-evaluation.jar` and
copies it into the project root, so that `docker build .` picks it up.
Releases are packaged as Docker image through the GitHub action in `.github/workflows/release.yml`,
like the central-data-node itself. The dnpm libraries are resolved from GitHub Packages, which
requires `GITHUB_TOKEN` to be set.

Dependencies are kept at the versions of the central-data-node, whose backups this reads, except
for service-base, mtb-dto-model and rd-dto-model, raised to the versions bfarm-schema-dto-model
(the Datenkranz mappings) requires. Reports
are read as `Submission.Report` of service-base; the CCDN's own processing statuses in their
`status` field are mapped onto that class's `unsubmitted`/`submitted` (`model/Report.scala`).
Check this when the CCDN's backup format changes.
