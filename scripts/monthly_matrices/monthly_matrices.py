#!/usr/bin/env python3
"""
The evaluation matrices (Auswertematrix) of rare diseases (rd_evaluation_matrix.py) and oncology
(dnpm_evaluation_matrix.py) for a whole period and for each quarter (--period quarter, the default) in it, in one
run: the single entry point for a total matrix together with its period matrices. RD (SE) only per quarter:
--period month is refused for RD (--matrix rd or both), monthly matrices are for oncology only (--matrix dnpm). Per period one evaluation, the cases selected by the calendar quarter or month of their initial
submission (Erstmeldung; --from/--until of the scripts set to the period, Q4/2025 = 2025-10-01 to before
2026-01-01). The first period is that of the earliest initial submission in the export (or --from, if later),
the last one that of the latest initial submission (or the one before --until): no empty leading periods. The
total matrix ("gesamt") covers exactly these periods, from the first day of the first one to the end of the last.

RD: by default nothing is suppressed, every count is exact (--min-cell 0, decision of the data holders, 02.12.2026).
With --min-cell N (N >= 2) each file (the total and every period) is suppressed on its own, primary only: an LE's
count of 1 to N - 1 in the rows derived from the diagnosis codes is "<N", nothing else (27.11.2026). There is no complementary suppression: a suppressed count can follow from shown sums (Gesamt, the group
totals, the total minus the other periods).
Oncology: not suppressed (decision of the data holders), every value exact; the total matrix has the time
series by the same periods.

Standard library only, so it runs where the export is (PRO). With --xlsx every result is also written as
workbook (<kind>_<period>.xlsx: matrix as counts, bases and shares, the data-quality section, notes), by the
scripts themselves and without a template. fill_monthly.py next to this script remains for
filling a styled template from the results (needs openpyxl, outside of PRO).

Every result carries the data-quality queries of data_quality_mvh.py for its use case and period under
"data_quality" (the scripts add it; not suppressed, it has no rows by diagnosis code).

The export is read as a stream (RD keeps only its own rows, oncology is read in two passes per result, so the
export may be larger than the memory) and written as the respective script writes it (<period> = YYYY-Qn or YYYY-MM, the
total matrix as <period> = gesamt):
  <output-dir>/rd/rd_<period>.json, .csv, with --xlsx .xlsx
  <output-dir>/dnpm/dnpm_<period>.json, .csv, _zeitreihe.csv, with --xlsx .xlsx
RD with --min-cell N: small counts are suppressed only in the rows derived from the diagnosis codes (rd.CODE_SECTIONS: Orphacode, the
disease groups, "Diagnose ohne Erkrankungsgruppe"), every other number exact, also Gesamt and the diagnosis status.
By default no file contains a case key, TAN, episode or patient id: the plausibility checks are counts per LE
(section "Plausibilitätsprüfungen (Anzahl Fälle)"), no case list is written. Sites clarify their individual cases in
their own systems. Only with --export-case-ids-with-issues (off by default, a deliberate opt-in) the cases with issues
of each result are written with their identifiers, one file per LE and none of all LEs, each for that LE only:
  <output-dir>/rd/rd_<period>_faelle_mit_auffaelligkeiten_<LE>.csv
  <output-dir>/dnpm/dnpm_<period>_faelle_mit_auffaelligkeiten_<LE>.csv
(columns as rd_evaluation_matrix.py writes them); the other files stay the same. --rueckfragen-per-le of earlier
versions is accepted and ignored: it doesn't switch the case files on.

Examples (all quarters of the export and their total; oncology per month July 2025 to October 2026):
  python3 monthly_matrices.py export-datenkranz_2026-11-01_10-00-00.json \\
    --orphanet en_product7.xml --reference-date 2026-11-01 --xlsx --output-dir quarterly
  python3 monthly_matrices.py export-datenkranz_2026-11-01_10-00-00.json --matrix dnpm --period month \\
    --from 2025-07 --until 2026-11 --reference-date 2026-11-01 --output-dir monthly
  uv run fill_monthly.py quarterly      # only for a styled template instead of --xlsx
"""

import argparse
import json
import os
import re
import shutil
import sys
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "rd_evaluation_matrix"))
sys.path.insert(0, os.path.join(HERE, "..", "dnpm_evaluation_matrix"))

import dnpm_evaluation_matrix as dnpm   # noqa: E402
import rd_evaluation_matrix as rd       # noqa: E402

RD, DNPM = "rd", "dnpm"
MONTH, QUARTER = "month", "quarter"


def month(text):
    """YYYY-MM or YYYY-Qn -> the first day of the month or quarter"""
    try:
        year, rest = text.split("-")
        if rest[:1] in ("Q", "q"):
            if rest[1:] not in ("1", "2", "3", "4"):
                raise ValueError(text)
            return date(int(year), 3 * int(rest[1:]) - 2, 1)
        return date(int(year), int(rest), 1)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a month (YYYY-MM) or quarter (YYYY-Qn): {text}")


def period_start(d, period):
    """The first day of the month or calendar quarter of a date"""
    return date(d.year, d.month if period == MONTH else d.month - (d.month - 1) % 3, 1)


def next_period(d, period):
    """The first day of the month or quarter after the one starting at d"""
    m = d.year * 12 + d.month - 1 + (1 if period == MONTH else 3)
    return date(m // 12, m % 12 + 1, 1)


def label(d, period):
    """YYYY-MM or YYYY-Qn of the period starting at d, as in the file names"""
    return f"{d:%Y-%m}" if period == MONTH else f"{d.year}-Q{(d.month - 1) // 3 + 1}"


def periods(first, last, period, start=None, end=None):
    """
    The first days of the periods from the one of the earliest initial submission (first) to the one of the latest
    (last), within [start, end): start is the period it falls into, end exclusive (periods starting before it)
    """
    if first is None:
        return []
    current = period_start(max(first, start) if start else first, period)
    result = []
    while current <= last and (end is None or current < end):
        result.append(current)
        current = next_period(current, period)
    return result


def rd_initial_dates(rows):
    """The dates of the initial submissions of the RD cases (as rd_evaluation_matrix selects them; build_cases leaves
    out an initial submission without a readable date)"""
    cases, *_ = rd.build_cases(rows)
    return [rd.submission_date(case.initial) for case in cases]


def dnpm_initial_dates(source, cutoff=None):
    """The dates of the initial submissions of the oncology cases, as dnpm_evaluation_matrix selects them (the earliest
    dated initial of a case, initial_submission; without the submissions after the cutoff), in one pass over the
    InputFile: per case only its date is kept"""
    dates = {}
    for row in source.rows("Zeiträume (Erstmeldungen)"):
        d = dnpm.submission_date(row)
        if cutoff and d and d > cutoff:
            continue
        kind, _ = dnpm.row_kind(row)
        if kind == dnpm.CASE_ROW and dnpm.submission_type(row.content) == "initial":
            dates[row.case] = min(dates.get(row.case) or date.max, d or date.max)
    return [d for d in dates.values() if d != date.max]


def generated(name, kind):
    """A file name this script writes for a kind, compared without case: <kind>_<period> (gesamt, YYYY-Qn, YYYY-MM)
    with .json, .csv, .xlsx, for oncology _zeitreihe.csv, a case file, or the _rueckfragen*.csv of versions before 12/2026"""
    suffix = r"\.json|\.csv|\.xlsx" + (r"|_zeitreihe\.csv" if kind == DNPM else "")
    return re.fullmatch(rf"{kind}_(gesamt|\d{{4}}-Q[1-4]|\d{{4}}-(0[1-9]|1[0-2]))({suffix}|{rd.CASE_FILE}.+\.csv|_rueckfragen(_.+)?\.csv)",
                        name, re.IGNORECASE) is not None


def earlier_files(out_dir, kind, replace):
    """The files of an earlier run in the output directory of a kind (rd, dnpm), as this script names them (generated);
    refused unless --replace: an old period's JSON would otherwise go into the xlsx with the new ones (fill_monthly.py
    takes every <kind>_<period>.json), and case lists (_faelle_mit_auffaelligkeiten_*.csv, the _rueckfragen*.csv of
    versions before 12/2026) would stay beside them; --replace removes these once the new run is published, and nothing
    else. Case files in a staging directory an interrupted run left are refused always"""
    abandoned = rd.dq.abandoned_case_files(out_dir) + rd.dq.abandoned_case_files(os.path.dirname(out_dir))
    if abandoned:
        raise SystemExit(f"case files in a staging directory an interrupted run left: {', '.join(abandoned[:3])}; remove them")
    old = sorted(f for f in os.listdir(out_dir) if generated(f, kind) and os.path.isfile(os.path.join(out_dir, f))) \
        if os.path.isdir(out_dir) else []
    if old and not replace:
        raise SystemExit(f"{out_dir} has files of an earlier run ({', '.join(old[:3])}{', …' if len(old) > 3 else ''}); "
                         "use a new --output-dir or --replace (replaces them)")
    return old


def periods_of(dates, args):
    return periods(min(dates, default=None), max(dates, default=None), args.period, args.start, args.end)


TOTAL_LABEL = "gesamt"


def read_input(path):
    """The input file for RD and oncology: (RD rows and failures, oncology InputFile). Never parsed as a whole: an
    export of all use cases may be larger than the memory (the oncology rows hold every variant). RD keeps only its
    own rows in memory (rd_input); oncology is read as a stream in passes by every run (dnpm.run_file), as
    dnpm_evaluation_matrix.py reads it"""
    return rd_input(path), dnpm.InputFile(path, progress=True)


def rd_input(path):
    """The RD rows and failures as rd.submissions_from gives them, read as a stream: of an export only the rows of the
    RD use case (useCase RD or none) are kept, so that the oncology rows are never all in memory; a list of
    submissions (a KDK's own export, without use case) is kept whole, as rd_evaluation_matrix.py reads it"""
    def rows(stream):
        return [r for r in (stream.value() for _ in stream.array())
                if not isinstance(r, dict) or r.get("useCase") in (None, "RD")]

    def table(stream):
        if stream.peek() != "{":
            return stream.value()      # not a table: rd.submissions_from refuses it as before
        return {field: rows(stream) if field == "rows" and stream.peek() == "[" else stream.value()
                for field in stream.object()}

    with open(path, "rb") as f:
        stream = dnpm.JsonStream(f)
        if stream.peek() == "{":
            data = {}
            for name in stream.object():
                data[name] = [table(stream) for _ in stream.array()] \
                    if name == "tables" and stream.peek() == "[" else stream.value()
        else:
            data = stream.value()
        stream.end()
    return rd.submissions_from(data, path)


def rd_results(source, args):
    """The RD total matrix and the period matrices, each suppressed on its own: [(name, result, cases with issues or
    None)] (empty without cases); source: the RD rows and failures"""
    rows, failures = source
    heads = rd.load_linearisation(args.orphanet) if args.orphanet else None
    periods_ = periods_of(rd_initial_dates(rows), args)
    if not periods_:
        return []
    ranges = [(start, next_period(start, args.period)) for start in periods_]
    issues = [] if args.export_case_ids_with_issues else None
    total, parts = rd.run_joint(rows, failures, heads, ranges, args.reference_date, args.min_cell, args.min_medical_days,
                                args.suppress_scope, args.follow_up_months, start=ranges[0][0], end=ranges[-1][1],
                                issues=issues)
    found = issues or [None] * (len(parts) + 1)
    return ([(TOTAL_LABEL, total, found[0])]
            + [(label(start, args.period), r, i) for start, r, i in zip(periods_, parts, found[1:])])


def publish(results, args):
    """The files of every kind (rd, dnpm), as their scripts' main writes them, written into one private staging
    directory and published together (dq.install: all destinations checked first, the earlier files, also those of
    --replace, restored on an error): a failure of either kind leaves the earlier delivery as it was. Returns the paths"""
    # checked before this run's own staging directory exists
    retire = [os.path.join(args.output_dir, kind, f) for kind in results
              for f in earlier_files(os.path.join(args.output_dir, kind), kind, args.replace)]
    os.makedirs(args.output_dir, exist_ok=True)
    stage = rd.dq.staging_dir(args.output_dir)
    try:
        moves = {}
        for kind, found in results.items():
            out_dir = os.path.join(args.output_dir, kind)
            os.makedirs(os.path.join(stage, kind))
            writer = rd.write_outputs if kind == RD else dnpm.write_outputs
            files = [p for name, result, issues in found
                     for p in writer(os.path.join(stage, kind, f"{kind}_{name}"), result, args.delimiter, args.xlsx, issues)]
            os.makedirs(out_dir, exist_ok=True)
            moves.update({p: os.path.join(out_dir, os.path.basename(p)) for p in files})
        rd.dq.install(stage, moves, [f for f in retire if f not in moves.values()])
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    for kind, found in results.items():
        for name, result, _ in found:
            print(f"{'RD  ' if kind == RD else 'DNPM'} {name}: {os.path.join(args.output_dir, kind, f'{kind}_{name}')}.json "
                  f"({cases(result)} Fälle)", file=sys.stderr)
    case_files_notice(list(moves.values()))
    return list(moves.values())


def case_files_notice(written):
    """The line on stderr naming the case files of --export-case-ids-with-issues"""
    files = [p for p in written if rd.CASE_FILE in os.path.basename(p)]
    if files:
        print(rd.CASE_FILE_NOTICE.format(", ".join(files)), file=sys.stderr)


def dnpm_results(source, args):
    """The oncology total matrix (time series by the periods) and the period matrices: [(name, result, cases with
    issues or None)] (empty without cases); source: the oncology InputFile, read as a stream in two passes per result"""
    reference_date = args.reference_date or args.cutoff or date.today()
    periods_ = periods_of(dnpm_initial_dates(source, args.cutoff), args)
    if not periods_:
        return []
    resolution = dnpm.MONTH if args.period == MONTH else dnpm.QUARTER
    ranges = [(start, next_period(start, args.period)) for start in periods_]
    results = []
    for name, (start, end) in [(TOTAL_LABEL, (ranges[0][0], ranges[-1][1]))] + [(label(s, args.period), (s, e)) for s, e in ranges]:
        issues = [] if args.export_case_ids_with_issues else None
        # ponytail: two passes over the file per result (total and every period); one pass for all periods would
        # need run_passes to evaluate several ranges at once, worth it only if the run time matters
        results.append((name, dnpm.run_file(source, start, end, reference_date, args.min_medical_days, resolution,
                                            args.cutoff, issues), issues))
    return results


def cases(result):
    """The total number of cases, as shown (possibly suppressed)"""
    return result["rows"][0]["values"][result["entities"][0]]["value"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    parser.add_argument("input", help="result JSON of export-datenkranz (or a JSON list of submissions)")
    parser.add_argument("--period", choices=(QUARTER, MONTH), default=QUARTER,
                        help="one matrix per calendar quarter or month of the initial submission (default: %(default)s); "
                             "month only with --matrix dnpm (RD only per quarter)")
    parser.add_argument("--from", dest="start", type=month,
                        help="first month or quarter (YYYY-MM or YYYY-Qn; a month: its quarter); default and at the "
                             "earliest the period of the earliest initial submission")
    parser.add_argument("--until", dest="end", type=month,
                        help="exclusive like --until of the scripts (YYYY-MM or YYYY-Qn): the periods starting before; "
                             "default: up to the period of the latest initial submission")
    parser.add_argument("--matrix", choices=(RD, DNPM, "both"), default="both", help="default: %(default)s")
    parser.add_argument("--orphanet", help="RD: Orphadata linearisation, en_product7.xml (needed for the disease groups)")
    parser.add_argument("--reference-date", type=date.fromisoformat,
                        help="date consents (and due follow-ups) are evaluated at, the same for all months; best the "
                             "date of the export (default: RD today, oncology --cutoff, else today)")
    parser.add_argument("--cutoff", type=date.fromisoformat,
                        help="oncology: data as of this date, later submissions are ignored")
    parser.add_argument("--min-cell", type=int, default=0,
                        help="RD: suppress an LE's counts of 1 to N - 1 in the rows derived from the diagnosis codes, from N = 2 on; "
                             "default 0: nothing suppressed, every count exact (decision of the data holders, 02.12.2026); oncology: never suppressed")
    parser.add_argument("--suppress-scope", type=rd.scope_argument, choices=rd.SUPPRESS_SCOPES, default=rd.SUPPRESS_CODES,
                        help="RD: small counts are suppressed only in the rows derived from the diagnosis codes (the only "
                             "scope; default: %(default)s)")
    parser.add_argument("--min-medical-days", type=int, default=14,
                        help="shorter GFK1-GFK2 durations count as implausibly short (default: %(default)s)")
    parser.add_argument("--follow-up-months", type=int, default=rd.FU_MONTHS,
                        help="RD: follow-up interval after GFK2 (oncology: the intervals of the follow-up SOP) "
                             "(default: %(default)s)")
    parser.add_argument("--delimiter", type=rd.dq.delimiter_argument, default=";", help="CSV delimiter (default: %(default)s)")
    parser.add_argument("--xlsx", action="store_true",
                        help="also one workbook per result (<kind>_<period>.xlsx: matrix as counts, bases and shares, data "
                             "quality, notes), without a template")
    parser.add_argument("--export-case-ids-with-issues", action="store_true",
                        help=rd.EXPORT_HELP.format("<kind>_<period>") + " (the total and every period)")
    parser.add_argument("--rueckfragen-per-le", action="store_true", help=argparse.SUPPRESS)    # earlier option, ignored
    parser.add_argument("--output-dir", default="monthly", help="default: %(default)s")
    parser.add_argument("--replace", action="store_true",
                        help="replace the files of an earlier run in --output-dir (rd_<period>*/dnpm_<period>* as this script "
                             "names them, case files included; nothing else) once the new run is written (else refused)")
    args = parser.parse_args(argv)
    if args.rueckfragen_per_le:
        print(rd.IGNORED_RUECKFRAGEN, file=sys.stderr)
    if args.start and args.end and args.start >= args.end:
        parser.error("--from must be before --until")
    if args.cutoff and args.reference_date and args.reference_date > args.cutoff:
        parser.error("--reference-date must not be after --cutoff")
    if args.period == MONTH and args.matrix in (RD, "both"):
        parser.error("--period month: the RD (SE) matrices only per quarter; monthly matrices with --matrix dnpm")

    kinds = [k for k in (RD, DNPM) if args.matrix in (k, "both")]
    for kind in kinds:
        earlier_files(os.path.join(args.output_dir, kind), kind, args.replace)     # refused before the long evaluation
    rd_source, dnpm_source = read_input(args.input)        # streamed, never parsed as a whole
    # every result is computed before anything is written: an error leaves the earlier files as they were
    results = {}
    if RD in kinds:
        if not args.orphanet:
            print("RD: without --orphanet the disease groups aren't evaluated", file=sys.stderr)
        rd_args = argparse.Namespace(**vars(args))
        rd_args.reference_date = args.reference_date or date.today()
        results[RD] = rd_results(rd_source, rd_args)
    if DNPM in kinds:
        results[DNPM] = dnpm_results(dnpm_source, args)
    publish(results, args)
    written = [f"{'RD' if kind == RD else 'oncology'} {max(len(results[kind]) - 1, 0)}" for kind in kinds]
    unit = "quarters" if args.period == QUARTER else "months"
    print(f"Written: {', '.join(written)} {unit} and their total ({TOTAL_LABEL}) into {args.output_dir}"
          + ("" if args.xlsx else "; workbooks with --xlsx"), file=sys.stderr)


if __name__ == "__main__":
    main()
