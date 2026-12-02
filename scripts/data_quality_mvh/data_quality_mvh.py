#!/usr/bin/env python3
"""
Data quality queries ("Daten Qualitätsabfragen und Statistik") on BfArM Datenkranz submissions.

Specification: sheet "Datenqualität_KDK" of "Daten Qualitätsabfragen und Statistik.V4sb_cs30112026.xlsx"
(the revision of 2026-11-30 with the columns "Ausleitung an BfArM" and "Aggregationsebene"). FIELDS has
one or more entries per row of the sheet that stays in, with the row number of that file; the rows
marked as dropped there are left out, except the RD variant fields (rows 29 to 36). Values and paths
are those of the BfArM schema (MVGenomseq_KDK), not the spellings of the sheet. Standard library
only and a single file, so it can be shared with the other clinical data nodes (KDKs).

Input: the result JSON of the evaluation module's "export-datenkranz", read row by row (twice), so
that exports larger than memory can be evaluated.

What is counted
- Cases, not submissions: an episode of care with an initial submission (Erstmeldung) is one case,
  evaluated once in its last state, whatever corrections, additions and follow-ups it has. The last
  state is the latest submission (by submittedAt), with molecular and plan of the latest submission
  that has content there and the follow-up entries of all submissions, each once. This is how the RD
  and oncology evaluation matrices of this repository build their cases; the logic is ported, not
  imported, to keep this file self-contained.
- Period (--from/--until, --per-quarter): a case belongs to the period of its earliest initial
  submission (metaData.submission.date). Only rows 6 and 7 (submission types, fields changed by
  corrections and additions) count submissions, by their own date.
- Levels: a field is counted at its own level, named in column "Ebene": the case, or the element of
  the list it is in (variant, recommendation, follow-up entry, ...). "Füllgrad" fields within a list
  have a second line per case: cases with at least one element carrying the field. Complex
  biomarkers are counted per case.
- Every count comes with its base and share: column "Bezug" names the base, and per column group
  (Gesamt, each LE) there are the count, the base and the share in percent. Counts per unit (variants
  per case, ...) are given as distribution: units with at least one, sum, mean, median, quartiles,
  minimum, maximum, with the number of units as base.
- Research consents (rows 11 to 14) are evaluated in the state of the initial submission.
- A fill rate counts the field the line names: a variant has "genes[].code" if one of its genes has a
  code, not if it has a list of genes.
- Values of the export: an enum field lists the values of the schema only. Every value the schema
  doesn't know is counted in the line "(Wert nicht im Schema)", whatever its frequency, and a second line
  gives the number of distinct such values, never their texts: such a value could be anything, also an
  identifier put into the wrong field, and the lines go to every LE (decision of the data holders,
  02.12.2026). Likewise a changed field of row 7 whose path has a key the schema doesn't have (SCHEMA_KEYS)
  is counted as "(Feld nicht im Schema)".
- Malformed submissions (a text where an object belongs, null in a list) are counted as far as they
  can be read and never stop the evaluation.
- LE is metaData.submission.submitterId (of the last state for a case).

No suppression of small counts: by the rule of the project only rows by diagnosis code are
suppressed, and this script has no row per diagnosis code. Two lines of row 23 (noMatchingCodeExists
of the cases without Orpha code, and of those with fewer than three code systems) depend on which
codes a case has; they are marked (Field.by_code, "by_diagnosis_code" in a section), and
rd_evaluation_matrix.py with --min-cell N suppresses them in its result as its own Orphacode rows. This
script writes them as they are. The files are meant for the data nodes and the LE concerned.

Output: a CSV (";"-separated, UTF-8 with BOM, for Excel) with one line per field and value. With
--per-quarter also one CSV per calendar quarter (<output>_<YYYY>-Q<n>.csv), with --per-le for each
of them one CSV per LE (<output>[_<quarter>]_<LE>.csv) with the columns of that LE and of all LEs.

Example:
  python3 data_quality_mvh.py export-datenkranz_2026-11-11_10-00-00.json \\
    --from 2026-01-01 --until 2027-01-01 --per-quarter --per-le --output datenqualitaet.csv
"""

import argparse
import csv
import json
import os
import re
import statistics
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal


# ---------------------------------------------------------------------------------------------
# Specification: the rows of the sheet
# ---------------------------------------------------------------------------------------------

# kinds of fields: the values of an enum, the fill rate, a number per unit as distribution; the
# submission types, the fields changed by corrections, the episodes, and lines without counts
ENUM, FILL, DIST = "enum", "fill", "distribution"
TYPES, CHANGES, EPISODES, PERIOD, NOT_AVAILABLE = "types", "changes", "episodes", "period", "not-available"
RARE, ONCO = ("rare",), ("oncological", "hereditary")     # metaData.submission.diseaseType

TOTAL, WHOLE = "Gesamt", "gesamt"
BASE = ("Basis",)           # internal: the units a field was counted for; no text, so no value of the export equals it
# the keys of the Datenkranz (BfArM schema MVGenomseq_KDK) the outputs may name; any other key is "(Feld nicht im Schema)"
SCHEMA_KEYS = frozenset("""
acmgClass acmgCriteria additionalClassification additionalDiagnoses addressAGS alt birthDate carePlanOd
carePlanRd case cdnaChange change chromosome clinicalDataNodeId clinicalManagementDescriptions
clinicalManagementRecommended cnvType code coding complexBiomarkers complexVariants copyNumberVariants
counsellingRecommended coverageType date deathDate decisionToInclude description diagnoses diagnosisEstablished
diagnosisGmfcs diagnosisOd diagnosisRd diagnosticAssessment diagnosticDate diagnosticExtent diagnosticResult
diseaseProgression diseaseType display dnaChange domain ecogPerformanceStatusScore end endPosition evidenceLevel
evidenceLevelDetails expressionVariants followUp followUpDate followUpOds followUpRds gdnaChange gender gene
genes genomicDataCenterId genomicSource genomicStudyType genomicTestType germlineDiagnoses
germlineDiagnosisConfirmed grading histology hospitalizationDuration hospitalizationPeriods hrdHigh id
identifier intention interventionRecommended key lastContactDate libraryType localization loh lstHigh
mainDiagnosis metaData metachroneDiagnoses modeOfInheritance molecular molecularBoardDecisionDate mvConsent name
noMatchingCodeExists noScopeJustification otherRecommendations period phenotypes plan ploidy presentationDate
preventiveMeasureResult preventiveMeasures priorDiagnostics priorProcedures priorRds priority proteinChange
provision reEvaluationRecommended recommendedStudies recommendedSystemicTherapies recommendedTherapies ref
reference register researchConsents resourceType sbsSignatures schemaVersion scope segregationAnalysis
simpleVariants smallVariants start startPosition status strategy structuralVariants studyRecommended submission
submitterId substances symptomOnsetDate system taiHigh tanC terminationReasonOBDS text therapeuticStrategy
therapies therapyEndDate therapyRecommended therapyResponse therapyResponseDate therapyStartDate tmb
tnmClassifications topography transcriptId treatmentType type value variantTypes variants version vitalStatus
zseContactDate zygosity
""".split())
EARLIEST = "earliest"       # Evaluation.episode: the case is dated by its earliest initial submission
MISSING     = "(fehlt)"
EMPTY_LIST  = "(leere Liste)"
PRESENT     = "Eingabe"
NOT_PRESENT = "keine Eingabe"
PRESENT_ANY = "Eingabe in mindestens einem Eintrag"
NOT_SIMPLE  = "(kein einfacher Wert)"
OTHER       = "(Wert nicht im Schema)"            # every value the schema doesn't have, pooled
UNKNOWN_DISTINCT = "(Anzahl verschiedener Werte nicht im Schema)"     # how many distinct ones: a number, no text
UNKNOWN_FIELD = "(Feld nicht im Schema)"            # a changed field (row 7) with a key the schema doesn't have
NOT_READABLE = "(nicht auswertbar)"
NO_CHANGE   = "(keine Änderung)"
NO_PREVIOUS = "(keine vorherige Submission im Export)"
NO_CHANGES  = "(keine Korrekturen/Ergänzungen im Zeitraum)"
WITH_INITIAL, WITHOUT_INITIAL = "mit Erstmeldung (ausgewertet)", "ohne Erstmeldung (nicht ausgewertet)"
AT_LEAST_ONE, SUM = "mindestens 1", "Summe"
STATISTICS = ("Mittelwert", "Median", "1. Quartil", "3. Quartil", "Minimum", "Maximum")

SUBMISSION_TYPES = ("initial", "correction", "addition", "followup", "test")
SCHEMA_VERSIONS  = ("2025.0.1", "2025.0.2", "2025.0.3", "2025.0.4", "2026.0.0", "2026.0.1")
JUSTIFICATIONS   = ("patient unable to consent", "patient refuses to sign consent", "patient did not return consent documents",
                    "other patient-related reason", "consent information cannot be submitted by LE due to technical reason",
                    "consent is not implemented at LE due to organizational issues")
LIBRARY_TYPES    = ("panel", "wes", "wgs", "wgs_lr", "none")
ASSESSMENTS      = ("noGeneticDiagnosis", "suspectedGeneticDiagnosis", "furtherGeneticDiagnosticRecommended",
                    "confirmedGeneticDiagnosis", "partialGeneticDiagnosis")
DIAGNOSTIC_TYPES = ("array", "single", "karyotyping", "panel", "exome", "genomeShortRead", "genomeLongRead", "other", "none")
VITAL_STATUS     = ("living", "deceased")
CHANGE           = ("newlyAdded", "improved", "degraded", "noLongerObserved", "unchanged")
REGISTERS        = ("NCT", "DRKS", "Eudra-CT/CTIS", "other", "yesButStudyIsUnknown")
RECIST           = ("CR", "PR", "SD", "PD")
TERMINATION      = ("E", "R", "W", "A", "P", "S", "V", "T", "U")
EVIDENCE_LEVELS  = ("m1A", "m1B", "m1C", "m2A", "m2B", "m2C", "m3", "m4", "undefined")
EVIDENCE_DETAILS = ("is", "iv", "Z", "R", "Z(FDA)")
BOOLEAN          = ("true", "false")
RD_VARIANTS      = ("smallVariants", "copyNumberVariants", "structuralVariants")
ONCO_VARIANTS    = ("smallVariants", "copyNumberVariants", "structuralVariants", "expressionVariants")
ORPHANET         = "https://www.orpha.net"      # system of the Orpha code, as in rd_evaluation_matrix.py

# the labels of the fields that are classified rather than read
SCOPE, JUSTIFIED, NEITHER = "scope vorhanden", "kein scope, noScopeJustification vorhanden", "weder scope noch noScopeJustification"
BOARDS      = ("beide befüllt", "nur metaData.molecularBoardDecisionDate", "nur plan.carePlan*.molecularBoardDecisionDate", "keines")
SPANS       = ((-1, "< 0 Tage (Board 2 vor Board 1)"), (0, "0 Tage (gleiches Datum)"), (27, "1–27 Tage"), (55, "28–55 Tage"),
               (83, "56–83 Tage"), (167, "84–167 Tage"))
SPAN_LONG   = "≥ 168 Tage"
ONSET       = ("Datum", "1800-01 (Vorgabewert für unbekannt)", "anderes Format")
DEATH       = ("deceased mit deathDate (passt)", "living ohne deathDate (passt)", "deceased ohne deathDate (passt nicht)",
               "living mit deathDate (passt nicht)", "vitalStatus fehlt oder unbekannt")
DEATH_CASE  = ("passt in allen Follow-up-Einträgen", "passt in mindestens einem Follow-up-Eintrag nicht")
TNM         = ("T, N und M angegeben", "tnmClassifications ohne erkennbares T, N und M", "kein tnmClassifications")
TNM_OR_KEY  = ("TNM und additionalClassification", "nur TNM", "nur additionalClassification", "keines von beiden")
TOPOGRAPHY  = ("Format ICD-O-3-Topographie (Cnn oder Cnn.n)", "anderes Format")

# list -> (Ebene, Bezug) of the fields within it
UNITS = {
    "researchConsents":             ("Einwilligung", "researchConsents-Einträge"),
    "priorRds":                     ("Vorbefund", "Vorbefunde (priorRds)"),
    "priorDiagnostics":             ("Vordiagnostik", "Vordiagnostiken (priorDiagnostics)"),
    "priorProcedures":              ("Vortherapie", "Vortherapien (priorProcedures)"),
    "additionalDiagnoses":          ("Nebendiagnose", "Nebendiagnosen"),
    "smallVariants":                ("Variante", "Varianten"),
    "copyNumberVariants":           ("Variante", "Varianten"),
    "structuralVariants":           ("Variante", "Varianten"),
    "recommendedStudies":           ("Empfehlung", "Studienempfehlungen"),
    "recommendedTherapies":         ("Empfehlung", "Therapieempfehlungen"),
    "recommendedSystemicTherapies": ("Empfehlung", "Therapieempfehlungen"),
    "followUpRds":                  ("Follow-up-Eintrag", "Follow-up-Einträge"),
    "followUpOds":                  ("Follow-up-Eintrag", "Follow-up-Einträge"),
    "phenotypes":                   ("Phänotyp", "Phänotypen der Follow-up-Einträge"),
    "therapies":                    ("Therapie", "Therapien der Follow-up-Einträge"),
    "preventiveMeasures":           ("Vorsorgemaßnahme", "Vorsorgemaßnahmen der Follow-up-Einträge"),
}

# fields of the diff of corrections and additions that always differ
DIFF_IGNORED = {"metaData.submission.date", "metaData.submission.type", "metaData.tanC"}


@dataclass
class Field:
    row: object               # row in the sheet, "" for a line the sheet doesn't have
    section: str
    content: str              # column A "Inhalt"
    name: str                 # column B "Datenkranz-Feldname"
    result: str               # column E "Ausleitung an BfArM", else C "angezeigtes Ergebnis"
    kind: str
    paths: tuple = ()         # JSON paths in the Datenkranz, "[]" marking lists; FILL: "unit|path below it" for a
                              # field counted as filled per unit if any value below it is (shown with "." for "|")
    known: tuple = ()         # the values the schema allows, or the classes of `get`
    disease: tuple = None     # only cases of these disease types
    get: object = None        # instead of reading the paths: state -> the values, one per unit (the case if not said otherwise)
    per: str = ""             # DIST: the list whose elements are the units; the case if empty
    level: str = None         # "Ebene" and
    base: str = None          # "Bezug", if not those of the paths
    initial: bool = False     # evaluated in the state of the initial submission instead of the last state
    by_code: bool = False     # counts and base depend on the diagnosis codes of the cases (see "No suppression" above)
    id: str = ""              # stable id of the query ("query_id" of its lines), set by fields()
    note: str = ""

    def __post_init__(self):
        paths = (self.paths,) if isinstance(self.paths, str) else tuple(self.paths)
        self.paths = tuple(p.replace("|", ".") for p in paths)
        # (the unit's path, the field in it or the path below it, whether the field is a list)
        self.split = [(p.split("|")[0].split("."), p.split("|")[1].split("."), False) if "|" in p else
                      (p.split(".")[:-1], p.split(".")[-1].removesuffix("[]"), p.endswith("[]")) for p in paths]
        self.in_list = any(s.endswith("[]") for container, _, _ in self.split for s in container)

    def unit(self):
        """(Ebene, Bezug): what the lines of the field count and the base their shares refer to"""
        cases = {RARE: "RD-", ONCO: "Onkologie-"}.get(self.disease, "") + "Fälle mit Erstmeldung im Zeitraum"
        level, base = "Fall", cases
        if not self.get and self.paths:
            segments = self.per.split(".") if self.kind == DIST else self.split[0][0]
            lists = [s[:-2] for s in segments if s.endswith("[]")]
            if lists:
                level, base = UNITS[lists[-1]]
            elif self.kind == DIST and self.paths[0].split(".")[0] in ("molecular", "plan"):
                base = f"{cases} und {self.paths[0].split('.')[0]}"
        return self.level or level, (self.base or base) + (" (Stand der Erstmeldung)" if self.initial else "")


def fields():
    ae = "Auswertung (Enum)"
    often = "optional, wie häufig werden Angaben gemacht?"
    per_case = "Anzahl/Fall (Verteilung) und Anzahl/LE (Summe)"
    meta, rd, onco = "Metadaten", "RD Case", "Oncology"
    consents = "metaData.researchConsents[]"
    boards = ("metaData.molecularBoardDecisionDate", "plan.carePlanRd.molecularBoardDecisionDate",
              "plan.carePlanOd.molecularBoardDecisionDate")
    both_boards = "Fälle mit Erstmeldung im Zeitraum und beiden Daten"

    def M(row, content, name, result, kind, paths=(), known=(), **more):
        return Field(row, meta, content, name, result, kind, paths, known, **more)

    def R(row, content, name, result, kind, paths=(), known=(), **more):
        return Field(row, rd, content, name, result, kind, paths, known, RARE, **more)

    def O(row, content, name, result, kind, paths=(), known=(), **more):
        return Field(row, onco, content, name, result, kind, paths, known, ONCO, **more)

    def variants(lists, leaf=""):
        return tuple(f"molecular.{v}[]" + (leaf if leaf.startswith("|") else f".{leaf}" if leaf else "") for v in lists)

    out = [
        M(4, "ID des Leistungserbringers", "submission:submitterId", "je eine separate Datei pro LE", EPISODES,
          "metaData.submission.submitterId", (WITH_INITIAL, WITHOUT_INITIAL),
          base="Episoden im Zeitraum (nach frühester Erstmeldung, sonst erster Einreichung)",
          note="je LE eine Spaltengruppe; --per-le schreibt je LE eine Datei. Nur Episoden mit Erstmeldung sind Fälle"),
        M(5, "Datum", "submission:date", "nein (legt den Zeitraum fest)", PERIOD, "metaData.submission.date"),
        M(6, "Submission", "type:initial/correction/addition/follow-Up", "Anzahl (im definierten Zeitraum)", TYPES,
          "metaData.submission.type", SUBMISSION_TYPES, level="Einreichung", base="Einreichungen im Zeitraum (mit Tests)",
          note="nach dem Datum der Einreichung; Tests werden sonst nicht ausgewertet"),
        M(7, "Submission", "type:correction/(addition)", "veränderte Felder im definierten Zeitraum: Häufigkeit", CHANGES,
          level="Einreichung", base="Korrekturen und Ergänzungen im Zeitraum",
          note="Felder, in denen sich eine Korrektur oder Ergänzung von der vorherigen Einreichung ihres Falls "
               "unterscheidet; Felder in Listen zusammengefasst ([])"),
        M(10, "Indikation", "diseaseType", "Auswertung (Enum) Anzahl", ENUM, "metaData.submission.diseaseType",
          ("oncological", "rare", "hereditary")),
        M(11, "Forschungseinwilligung", "researchConsents[].presentationDate", "ist es ausgefüllt pro Initialmeldung: Anzahl",
          ENUM, f"{consents}.presentationDate", (PRESENT, NOT_PRESENT), initial=True,
          get=lambda s: [PRESENT if any(filled(c.get("presentationDate")) for c in research_consents(s)) else NOT_PRESENT]),
        M(11, "Forschungseinwilligung", "researchConsents[].presentationDate je Eintrag", "ist es ausgefüllt", FILL,
          f"{consents}.presentationDate", initial=True),
        M(12, "Forschungseinwilligung", "researchConsents[].schemaVersion", "Verteilung", ENUM, f"{consents}.schemaVersion",
          SCHEMA_VERSIONS, initial=True),
        M(13, "Forschungseinwilligung", "researchConsents[].scope", "ist das scope-Feld ausgefüllt; scope + noScopeJustification = 100 %",
          ENUM, (f"{consents}.scope", f"{consents}.noScopeJustification"), (SCOPE, JUSTIFIED, NEITHER), initial=True,
          get=consent_rule, note="Regel erfüllt: die ersten beiden Werte; 'weder noch' auch ohne researchConsents-Eintrag"),
        M(14, "Forschungseinwilligung", "researchConsents[].noScopeJustification", ae, ENUM, f"{consents}.noScopeJustification",
          JUSTIFICATIONS, initial=True, level="Einwilligung", base="researchConsents-Einträge ohne scope",
          get=lambda s: [label(c.get("noScopeJustification")) for c in research_consents(s) if not filled(c.get("scope"))]),
        M(15, "Board Decision", "molecularBoardDecisionDate (Board 1: metaData, Board 2: plan)", "Anzahl beide befüllt?", ENUM,
          boards, BOARDS, get=board_state, note="befüllt: ein lesbares Datum"),
        M(15, "Board Decision", "Zeitspanne Board 1 bis Board 2 (Klassen)", "Histogramm über Zeitspanne Board 1 und 2", ENUM,
          boards, tuple(name for _, name in SPANS) + (SPAN_LONG,), get=lambda s: [span_class(d) for d in board_days(s)],
          base=both_boards, note="0 Tage: dasselbe Datum in beiden Feldern, also keine zweite Fallkonferenz dokumentiert"),
        M(15, "Board Decision", "Zeitspanne Board 1 bis Board 2 (Tage)", "Histogramm über Zeitspanne Board 1 und 2", DIST,
          boards, get=board_days, base=both_boards),

        R(18, "diagnosisRd", "symptom onset date", "Verteilung", ENUM, "case.diagnosisRd.symptomOnsetDate", ONSET, get=onset),
        R(19, "diagnosisRd", "Diagnostic Extent", ae, ENUM, "case.diagnosisRd.diagnosticExtent",
          ("singleGenome", "duoGenome", "trioGenome")),
        R(20, "diagnosisRd", "library Type", ae, ENUM, "case.diagnosisRd.libraryType", LIBRARY_TYPES),
        R(21, "diagnosisRd", "diagnosticAssessment", ae, ENUM, "case.diagnosisRd.diagnosticAssessment", ASSESSMENTS),
        R(23, "diagnosisRd", "no matching code exists", "Häufigkeit", ENUM, "case.diagnosisRd.noMatchingCodeExists", BOOLEAN),
        R(23, "diagnosisRd", "no matching code exists, ohne Orpha-Code", "in wieviel % der Fälle gefüllt, wenn kein OrphaCode vorhanden ist",
          ENUM, ("case.diagnosisRd.noMatchingCodeExists", "case.diagnosisRd.diagnoses[].system"), BOOLEAN,
          get=lambda s: no_matching_code(s, lambda systems: ORPHANET not in systems), by_code=True,
          base="RD-Fälle mit Erstmeldung im Zeitraum ohne Orpha-Code in diagnoses"),
        R(23, "diagnosisRd", "no matching code exists, weniger als drei Codesysteme", "Korrelation mit allen drei Codes",
          ENUM, ("case.diagnosisRd.noMatchingCodeExists", "case.diagnosisRd.diagnoses[].system"), BOOLEAN,
          get=lambda s: no_matching_code(s, lambda systems: len(systems) < 3), by_code=True,
          base="RD-Fälle mit Erstmeldung im Zeitraum mit weniger als drei Codesystemen in diagnoses"),
        R(24, "diagnosisRd", "Diagnose GMFCS", ae + ", Anteil wie oft wird Angabe gemacht", ENUM, "case.diagnosisRd.diagnosisGmfcs",
          ("I", "II", "III", "IV", "V")),
        R(25, "PriorDiagnosis", "genomicTestType", ae, ENUM, "case.priorRds[].genomicTestType", DIAGNOSTIC_TYPES),
        R(26, "PriorDiagnosis", "diagnostic result", ae, ENUM, "case.priorRds[].diagnosticResult",
          ("phenotypeNotCompletelyClarified", "structuralVariantWithUnclearBreakpoint", "unclearVariantInGeneticDisease",
           "noPathogenicVariantDetected", "other")),
        R(27, "Molecular Report", "Varianten je Fall", "Varianten pro Fall, gesamt/LE", DIST, variants(RD_VARIANTS)),
        *(R(28, "Molecular Report", f"Varianten je Fall: {v}", "Varianten pro Fall, aufgeschlüsselt nach Typ", DIST, variants([v]))
          for v in RD_VARIANTS),
        R(29, "Molecular Report", "Genes Code", often, FILL, variants(RD_VARIANTS, "|genes[].code")),
        R(30, "Molecular Report", "cDNA Change", often, FILL, variants(RD_VARIANTS, "cdnaChange")),
        R(31, "Molecular Report", "Protein change", often, FILL, variants(RD_VARIANTS, "proteinChange")),
        R(32, "Molecular Report", "ACMG Class criteria: acmgCriteria", often, FILL, variants(RD_VARIANTS, "|acmgCriteria[].value")),
    ]
    for row, name, leaf, known in (
            (32, "ACMG Class criteria: acmgClass", "acmgClass", ("1", "2", "3", "4", "5")),
            (33, "zygosity", "zygosity", ("heterozygous", "homozygous", "compHet", "hemi", "homoplasmic", "heteroplasmic")),
            (34, "segregation analysis", "segregationAnalysis", ("notPerformed", "deNovo", "fromFather", "fromMother", "fromMotherAndFather")),
            (35, "Mode of inheritance", "modeOfInheritance", ("dominant", "recessive", "XLinked", "mitochondrial", "unclear"))):
        out += [R(row, "Molecular Report", name, ae, ENUM, variants(RD_VARIANTS, leaf), known),
                R(row, "Molecular Report", name, often, FILL, variants(RD_VARIANTS, leaf))]
    out += [
        R(36, "Molecular Report", "ISCN Description", often, FILL, "molecular.structuralVariants[].description"),
        R(37, "Recommended studies", "Studienempfehlungen je Fall", per_case, DIST, "plan.recommendedStudies[]"),
        R(39, "Recommended studies", "register", ae, ENUM, "plan.recommendedStudies[].register", REGISTERS),
        R(40, "Recommended studies", "Variants", often + " In Bezug auf die Anzahl der Empfehlungen", FILL,
          "plan.recommendedStudies[]|variants[]"),
        R(40, "Recommended studies", "Variants je Studienempfehlung", "Anzahl/Empfehlung (Verteilung)", DIST,
          "plan.recommendedStudies[].variants[]", per="plan.recommendedStudies[]"),
        R(41, "Recommended therapies", "Therapieempfehlungen je Fall", per_case, DIST, "plan.recommendedTherapies[]"),
        R(42, "Recommended therapies", "typ", ae, ENUM, "plan.recommendedTherapies[].type", ("causal", "symptomatic")),
        R(43, "Recommended therapies", "strategy", ae, ENUM, "plan.recommendedTherapies[].strategy",
          ("systemicMedication", "targetedMedication", "preventionMedication", "genetic", "prophylactic",
           "earlyDetection", "combination", "nutrition", "other")),
        R(44, "Follow-up", "followUpRd:followUpDate", "Anzahl Follow-up je LE (Summe) und je Fall", DIST, "followUp.followUpRds[]"),
        R(45, "Follow-up", "Phänotyp code (HPO)", "Anzahl/Follow-up (Verteilung)", DIST, "followUp.followUpRds[].phenotypes[]",
          per="followUp.followUpRds[]"),
        R(46, "Follow-up", "phenotypes[].change", ae, ENUM, "followUp.followUpRds[].phenotypes[].change", CHANGE),
        R(47, "Follow-up", "vitalStatus", ae, ENUM, "followUp.followUpRds[].vitalStatus", VITAL_STATUS),
        *death_fields(R, 48, "Follow-up", "followUpRds", "RD-"),

        O(52, "Diagnose", "mainDiagnosis.code", "Füllgrad (keine Kennzahl im Blatt)", FILL, "case.diagnosisOd.mainDiagnosis.code"),
        O(52, "Diagnose", "mainDiagnosis.version", "Füllgrad (keine Kennzahl im Blatt)", FILL, "case.diagnosisOd.mainDiagnosis.version"),
        O(52, "Diagnose", "mainDiagnosis: konsistent mit Follow-up?", "(Konsistent mit Follow up?)", NOT_AVAILABLE,
          note="nicht berechenbar: followUpOds enthält keine Hauptdiagnose, nur additionalDiagnoses und metachroneDiagnoses"),
        O(53, "Diagnose", "additionalDiagnoses je Fall", "Anzahl/Fall", DIST, "case.diagnosisOd.additionalDiagnoses[]"),
        O(54, "Diagnose", "additionalDiagnoses[].code", "Füllgrad (keine Kennzahl im Blatt)", FILL, "case.diagnosisOd.additionalDiagnoses[].code"),
        O(54, "Diagnose", "additionalDiagnoses[].version", "Füllgrad (keine Kennzahl im Blatt)", FILL,
          "case.diagnosisOd.additionalDiagnoses[].version"),
        O(55, "Diagnose", "ecogPerformanceStatus (Score)", ae, ENUM, "case.diagnosisOd.ecogPerformanceStatusScore",
          ("0", "1", "2", "3", "4", "5", "unknown", "notApplicable")),
        O(56, "Diagnose", "germlineDiagnosisConfirmed", "Häufigkeit ja/nein", ENUM, "case.diagnosisOd.germlineDiagnosisConfirmed", BOOLEAN),
        O(57, "Diagnose", "Tumor Grading/Differenzierungsgrad", ae, ENUM, "case.diagnosisOd.grading",
          ("0", "1", "2", "3", "4", "5", "X", "L", "M", "H", "B", "T", "U")),
        O(58, "Diagnose", "topography.code", "Format des Codes (keine Kennzahl im Blatt)", ENUM, "case.diagnosisOd.topography.code",
          TOPOGRAPHY, get=topography),
        O(58, "Diagnose", "topography.version", "Füllgrad (keine Kennzahl im Blatt)", FILL, "case.diagnosisOd.topography.version"),
        O(58, "Diagnose", "topography: Code korrekt nach ICD-O-3-T?", "Code korrekt nach ICD-O-3-T?", NOT_AVAILABLE,
          note="nicht berechenbar: der Katalog ICD-O-3 ist nicht Teil des Datenkranz; ersatzweise das Format des Codes"),
        O(59, "Diagnose", "tnmClassifications[].(code/system)", "Anzahl/LE: wie oft das Trias aus T, N und M", ENUM,
          "case.diagnosisOd.tnmClassifications[]", TNM, get=tnm_state,
          note="T, N und M erkannt an display, text oder code der Einträge (z. B. 'cT2')"),
        O(60, "Diagnose", "additionalClassification[].key", "Anzahl/LE: TNM und additionalClassification, nur TNM, nur additionalClassification, keines",
          ENUM, ("case.diagnosisOd.tnmClassifications[]", "case.diagnosisOd.additionalClassification[]"), TNM_OR_KEY, get=tnm_or_key),
        O(61, "Diagnose", "libraryType (Sequencing)", ae, ENUM, "case.diagnosisOd.libraryType", LIBRARY_TYPES),
        O(62, "Diagnose", "diagnosticAssessment", ae, ENUM, "case.diagnosisOd.diagnosticAssessment", ASSESSMENTS),
        O(63, "PriorDiagnosis", "type", ae, ENUM, "case.priorDiagnostics[].type", DIAGNOSTIC_TYPES),
        O(64, "PriorDiagnosis", "variant: Varianten der Vordiagnostik je Fall", "Anzahl/Fall", DIST,
          ("case.priorDiagnostics[].simpleVariants[]", "case.priorDiagnostics[].complexVariants[]")),
        O(65, "PriorProcedures", "Vortherapien je Fall", "Anzahl/Fall", DIST, "case.priorProcedures[]"),
        O(66, "PriorProcedures", "treatment type", ae, ENUM, "case.priorProcedures[].treatmentType", ("A", "I", "O", "N", "S")),
        O(67, "PriorProcedures", "intention", ae, ENUM, "case.priorProcedures[].intention", ("K", "P", "S", "X")),
        O(68, "PriorProcedures", "substances[].code: Substanzen mit Code je Fall", "Anzahl/Fall", DIST,
          "case.priorProcedures[].substances[].code.code"),
        O(69, "PriorProcedures", "substances[].name: Substanzen mit Namen je Fall", "Anzahl/Fall", DIST,
          "case.priorProcedures[].substances[].name"),
        O(70, "PriorProcedures", "terminationReasonOB", ae, ENUM, "case.priorProcedures[].terminationReasonOBDS", TERMINATION),
        O(71, "PriorProcedures", "DStherapyResponse", ae, ENUM, "case.priorProcedures[].therapyResponse", RECIST),
        O(72, "Molecular Report", "Varianten je Fall", "Varianten pro Fall, gesamt/LE", DIST, variants(ONCO_VARIANTS),
          note="smallVariants, copyNumberVariants, structuralVariants und expressionVariants"),
        *(O(73, "Molecular Report", f"Einträge je Fall: {v}", "Varianten pro Fall, aufgeschlüsselt nach Typ", DIST, variants([v]))
          for v in ONCO_VARIANTS + ("complexBiomarkers", "sbsSignatures")),
        O(74, "molecular report", "identifier", "Anzahl", ENUM, "molecular", (PRESENT, NOT_PRESENT),
          get=lambda s: [PRESENT if s.get("molecular") is not None else NOT_PRESENT],
          note="der Datenkranz hat keinen identifier des Befunds: gezählt sind die Fälle mit molecular"),
        *(O(75, "molecular report", f"genomicSource: {v}", ae + " aufgeteilt nach Variantenart", ENUM,
            f"molecular.{v}[].genomicSource", ("somatic", "germline")) for v in RD_VARIANTS),
        O(82, "structural variants/description", "Beschreibung", often, FILL, "molecular.structuralVariants[].description"),
        *(O(row, "complexBiomarkers", name, often, ENUM, f"molecular.complexBiomarkers[].{leaf}", (PRESENT, NOT_PRESENT),
            get=lambda s, leaf=leaf: biomarker(s, leaf), base="Onkologie-Fälle mit Erstmeldung im Zeitraum und molecular",
            note="je Fall, nicht je Variante: Biomarker gehören zum Fall")
          for row, name, leaf in ((83, "Ploidie", "ploidy"), (84, "TMB", "tmb"), (85, "HRD", "hrdHigh"), (86, "LST", "lstHigh"),
                                  (87, "TAI", "taiHigh"))),
        O(88, "recommendedSystemicTherapies", "Therapieempfehlungen je Fall", per_case, DIST, "plan.recommendedSystemicTherapies[]"),
        O(89, "recommendedSystemicTherapies", "evidenceLevel", ae, ENUM, "plan.recommendedSystemicTherapies[].evidenceLevel", EVIDENCE_LEVELS),
        O(90, "recommendedSystemicTherapies", "evidenceLevel Detail", "Anzahl/recommended therapy", FILL,
          "plan.recommendedSystemicTherapies[]|evidenceLevelDetails[]"),
        O(90, "recommendedSystemicTherapies", "evidenceLevel Detail", ae, ENUM,
          "plan.recommendedSystemicTherapies[].evidenceLevelDetails[]", EVIDENCE_DETAILS, note="eine Empfehlung kann mehrere Werte haben"),
        O(91, "recommendedSystemicTherapies", "Therapeutic strategy", ae, ENUM, "plan.recommendedSystemicTherapies[].therapeuticStrategy",
          ("CH", "HO", "IM", "ZS", "SZ", "CI", "CZ", "CIZ", "IZ", "SO")),
        O(92, "Recommended studies", "Studienempfehlungen je Fall", per_case, DIST, "plan.recommendedStudies[]"),
        O(93, "recommendedStudies", "register", ae, ENUM, "plan.recommendedStudies[].register", REGISTERS),
        O(94, "recommendedStudies", "evidenceLevel", ae, ENUM, "plan.recommendedStudies[].evidenceLevel", EVIDENCE_LEVELS),
        O(95, "recommendedStudies", "evidenceLevel Detail", ae, ENUM, "plan.recommendedStudies[].evidenceLevelDetails[]",
          EVIDENCE_DETAILS, note="eine Empfehlung kann mehrere Werte haben"),
        O(96, "recommendedStudies", "variants", "Füllgrad", FILL, "plan.recommendedStudies[]|variants[]"),
        O(96, "recommendedStudies", "variants je Studienempfehlung", "Anzahl/recommended study", DIST,
          "plan.recommendedStudies[].variants[]", per="plan.recommendedStudies[]"),
        O(97, "Follow up", "Datum: Follow-up-Einträge je Fall", "Anzahl gesamt, Anzahl Follow-up/Fall", DIST, "followUp.followUpOds[]"),
        O(98, "Follow up", "additionalDiagnoses", "Füllgrad (keine Kennzahl im Blatt)", FILL,
          "followUp.followUpOds[]|additionalDiagnoses[].code"),
        O(99, "Follow up", "phenotypes", often, FILL, "followUp.followUpOds[]|phenotypes[]"),
        O(99, "Follow up", "phenotypes[].code", often, FILL, "followUp.followUpOds[].phenotypes[].code"),
        O(100, "Follow up", "phenotypes[].change", often, ENUM, "followUp.followUpOds[].phenotypes[].change", CHANGE),
        O(101, "Follow up", "vitalStatus", ae, ENUM, "followUp.followUpOds[].vitalStatus", VITAL_STATUS),
        O(102, "Follow up", "last contact date", often, FILL, "followUp.followUpOds[].lastContactDate"),
        O(103, "Follow up", "deathDate", often, FILL, "followUp.followUpOds[].deathDate"),
        *death_fields(O, 103, "Follow up", "followUpOds", "Onkologie-"),
        O(104, "Follow up Therapy", "Therapy start date", "Füllgrad (keine Kennzahl im Blatt)", FILL, "followUp.followUpOds[].therapies[].therapyStartDate"),
        O(104, "Follow up Therapy", "Therapy end date", "Füllgrad (keine Kennzahl im Blatt)", FILL, "followUp.followUpOds[].therapies[].therapyEndDate"),
        O(105, "Follow up Therapy", "substances[].code", often, FILL, "followUp.followUpOds[].therapies[]|substances[].code.code"),
        O(105, "Follow up Therapy", "substances[].name", often, FILL, "followUp.followUpOds[].therapies[]|substances[].name"),
        O(106, "Follow up Therapy", "therapyResponse", ae, ENUM, "followUp.followUpOds[].therapies[].therapyResponse", RECIST),
        O(107, "Follow up Therapy", "therapyResponseDate", often, FILL, "followUp.followUpOds[].therapies[].therapyResponseDate"),
        O(108, "Follow up Therapy", "terminationReasonOB", ae, ENUM, "followUp.followUpOds[].therapies[].terminationReasonOBDS", TERMINATION),
        O(109, "Preventive Measures", "Result", ae, ENUM, "followUp.followUpOds[].preventiveMeasures[].preventiveMeasureResult",
          ("noFindings", "malignoma", "unclear")),
        O(109, "Preventive Measures", "preventiveMeasures (Plan) je Fall", "Anzahl/Fall", DIST, "plan.preventiveMeasures[]"),
    ]
    # the id of a query: sheet row, kind and first path, which don't change with the wording of its name; queries
    # that agree in all three are numbered in the order above (so a new one goes after them)
    seen = Counter()
    for f in out:
        f.id = f"{f.row}.{f.kind}.{f.paths[0] if f.paths else '-'}"
        seen[f.id] += 1
        f.id += f"#{seen[f.id]}" if seen[f.id] > 1 else ""
    return out


def death_fields(make, row, content, name, cases):
    """deathDate against vitalStatus, per follow-up entry and per case"""
    paths = (f"followUp.{name}[].vitalStatus", f"followUp.{name}[].deathDate")

    def entries(state):
        return [death(obj(e)) for e in items(dig(state, "followUp", name))]     # every entry, as the other lines count them

    return [
        make(row, content, "death date: passt zu vitalStatus?", "ja/nein, passt zu vital status?", ENUM, paths, DEATH,
             get=entries, level="Follow-up-Eintrag", base="Follow-up-Einträge"),
        make(row, content, "death date: passt zu vitalStatus? (je Fall)", "ja/nein, passt zu vital status?", ENUM, paths, DEATH_CASE,
             get=lambda s: [DEATH_CASE[not all(x in DEATH[:2] for x in entries(s))]] if entries(s) else [],
             base=f"{cases}Fälle mit Erstmeldung im Zeitraum, die Follow-up-Einträge haben"),
    ]


# ---------------------------------------------------------------------------------------------
# Input: the export, row by row
# ---------------------------------------------------------------------------------------------

class Export:
    """
    The rows of table "datenkranz" of an export-datenkranz result, parsed one at a time, so that
    the file is never in memory as a whole. Once they are consumed, `failures` (number of rows of
    table "failures") and `notes` are set. rows() reads the file anew each time.
    """

    CHUNK = 4 * 1024 * 1024
    _ROWS = re.compile(r'"rows"\s*:\s*\[')

    def __init__(self, path):
        self.path = path
        self.failures = None
        self.notes = []

    def rows(self):
        decoder = json.JSONDecoder()
        with open(self.path, encoding="utf-8") as f:
            buf, eof = "", False

            def more():
                nonlocal buf, eof
                chunk = f.read(self.CHUNK)
                eof = not chunk
                buf += chunk
                return not eof

            # header: everything up to the rows of the first table, which must be "datenkranz"
            while not (m := self._ROWS.search(buf)):
                if not more():
                    raise ValueError(f"{self.path}: no tables, not a result of export-datenkranz")
            header = self._parse(buf[:m.end()] + "]}]}", "header")
            tables = header.get("tables") or [{}]
            if tables[-1].get("name") != "datenkranz":
                raise ValueError(f"{self.path}: first table isn't 'datenkranz', not a result of export-datenkranz")
            self.notes = header.get("notes", [])
            buf = buf[m.end():]

            pos, after_row, after_comma = 0, False, False
            while True:
                while True:
                    while pos < len(buf) and buf[pos] in " \t\r\n":
                        pos += 1
                    if pos < len(buf) or not more():
                        break
                if pos >= len(buf):
                    raise ValueError(f"{self.path}: unexpected end of file in the rows")
                if buf[pos] == "]":
                    if after_comma:
                        raise ValueError(f"{self.path}: a comma before the end of the rows")
                    break
                if after_row:       # exactly one comma between two rows
                    if buf[pos] != ",":
                        raise ValueError(f"{self.path}: ',' or ']' expected after a row")
                    pos, after_row, after_comma = pos + 1, False, True
                    continue
                if buf[pos] == ",":
                    raise ValueError(f"{self.path}: a comma where a row belongs")
                try:
                    row, end = decoder.raw_decode(buf, pos)
                except json.JSONDecodeError:
                    if more():
                        continue
                    raise
                yield row
                buf, pos, after_row, after_comma = buf[end:], 0, True, False

            # the rest (failures, notes, collection) is small: the remainder of the JSON, with
            # the table of the rows reopened
            rest = buf[pos + 1:] + f.read()
        tail = self._parse('{"tables":[{"rows":0' + rest, "end")
        names = [t.get("name") for t in tables + tail.get("tables", [])[1:] if isinstance(t, dict)]
        twice = sorted({str(n) for n in names if names.count(n) > 1})
        if twice:       # which of them would count?
            raise ValueError(f"{self.path}: table(s) {', '.join(twice)} more than once, not a result of export-datenkranz")
        failures = next((t for t in tail.get("tables", []) if t.get("name") == "failures"), {"rows": []})
        self.failures = len(failures.get("rows", []))
        self.notes = tail.get("notes", self.notes)

    def _parse(self, text, part):
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            raise ValueError(f"{self.path}: unexpected structure of the {part} of the export: {e}") from None


# ---------------------------------------------------------------------------------------------
# Reading the Datenkranz. dig, items, filled, parse_date, percent and quartiles are those of
# dnpm_evaluation_matrix.py and rd_evaluation_matrix.py, copied to keep this file self-contained
# ---------------------------------------------------------------------------------------------

def dig(obj, *path):
    """The value at a path of dict keys, None if a step is missing or not a dict"""
    for key in path:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(key)
    return obj


def items(x):
    """A list as is, anything else (null, a misplaced object) as an empty list"""
    return x if isinstance(x, list) else []


def obj(x):
    """An object as is, anything else (null, a misplaced text or list) as an empty one"""
    return x if isinstance(x, dict) else {}


def filled(x):
    return x not in (None, "", [], {})


def parse_date(s):
    """A date from an ISO date or datetime, None if missing or unreadable"""
    if not isinstance(s, str):
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


def submitted_order(submitted_at, content=None):
    """The sort key of a submission by submittedAt, parsed (time zones to UTC); without a readable submittedAt by
    metaData.submission.date of the content (its start), and only without that too as text after the dated ones: as
    the matrix scripts order the submissions of an episode"""
    try:
        t = datetime.fromisoformat(str(submitted_at).replace("Z", "+00:00"))
        if t.tzinfo is not None:
            t = t.astimezone(timezone.utc).replace(tzinfo=None)
        return (0, t, "")
    except ValueError:
        d = parse_date(dig(content, "metaData", "submission", "date"))
        return (0, datetime(d.year, d.month, d.day), "") if d else (1, datetime.min, str(submitted_at))


def percent(n, base):
    if not base:
        return None
    return float((Decimal(n) * 100 / Decimal(base)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def distribution(values):
    """STATISTICS of sorted numbers (quartiles 'inclusive', as Excel's QUARTILE.INC), None each without values"""
    if not values:
        return (None,) * len(STATISTICS)
    q1, median, q3 = statistics.quantiles(values, n=4, method="inclusive") if len(values) > 1 else values * 3
    return tuple(round(x, 2) for x in (statistics.mean(values), median, q1, q3, values[0], values[-1]))


def label(value):
    """A value as it is counted: a simple value as text (its first 60 characters), objects and lists as NOT_SIMPLE. A
    value the schema doesn't know is never shown: pooled counts it as OTHER"""
    if value is None:
        return MISSING
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return NOT_SIMPLE
    text = value if isinstance(value, str) else json.dumps(value)
    if not text.strip():
        return "(leer)"
    if text in SPECIAL or text == "(leer)":
        return f'"{text}"'      # a value that reads like one of the lines that are no values (a site's "(fehlt)") stays a value
    return text if len(text) <= 60 else text[:60] + "…"


def elements(node, segments):
    """The objects at the path, through lists marked with "[]"; None for a missing object"""
    if not segments:
        return [node]
    segment, rest = segments[0], segments[1:]
    is_list = segment.endswith("[]")
    value = node.get(segment[:-2] if is_list else segment) if isinstance(node, dict) else None
    if is_list:
        return [e for item in (value if isinstance(value, list) else []) for e in elements(item, rest)]
    return elements(value, rest)


def last_state(contents):
    """
    The last state of a case from its submissions in the order sent, as dnpm_evaluation_matrix.evaluate_case
    composes it: the latest submission, with molecular of the latest submission that has one, the plan of the
    latest submission whose plan has content (a follow-up or partial submission may come without, or with an
    empty care plan), and the follow-up entries of all submissions, each once (a node may send only the latest
    one with each submission). A follow-up event is its followUpDate within the episode: a later submission's version (a
    correction) replaces an earlier one (decision of the data holders, 02.12.2026); an entry without one is an event of
    its own. A later submission without molecular or plan (also a correction) leaves them unchanged.
    """
    state = dict(contents[-1])
    state["molecular"] = next((c["molecular"] for c in reversed(contents) if isinstance(c.get("molecular"), dict)), None)
    state["plan"] = next((c["plan"] for c in reversed(contents)
                          if isinstance(c.get("plan"), dict) and any(filled(v) for v in c["plan"].values())), None)
    follow_ups = {}
    for content in contents:
        for name, entries in (content.get("followUp") if isinstance(content.get("followUp"), dict) else {}).items():
            for entry in items(entries):
                given = entry.get("followUpDate") if isinstance(entry, dict) else None
                event = ("date", given) if isinstance(given, str) and given else ("entry", json.dumps(entry, sort_keys=True))
                follow_ups.setdefault(name, {})[event] = entry
    state["followUp"] = {name: list(entries.values()) for name, entries in follow_ups.items()}
    return state


def flatten(node, path="", out=None):
    """Leaf path (lists marked with "[]") -> multiset of the values there"""
    if out is None:
        out = {}
    if isinstance(node, dict):
        for k, v in node.items():
            flatten(v, f"{path}.{k}" if path else k, out)
    elif isinstance(node, list):
        for v in node:
            flatten(v, path + "[]", out)
    else:
        out.setdefault(path, Counter())[json.dumps(node, sort_keys=True)] += 1
    return out


def schema_path(path):
    """A path of the export as it is if every key of it is one of the schema (SCHEMA_KEYS), else UNKNOWN_FIELD: a key
    can be anything, also an identifier"""
    return path if all(segment.replace("[]", "") in SCHEMA_KEYS for segment in path.split(".")) else UNKNOWN_FIELD


def pooled(f, value, counts, i):
    """A value as counted: one of the schema (f.known) or a special line as it is, any other as OTHER; the other
    values are tallied apart as (i, "u", value), only to count how many distinct ones there are (UNKNOWN_DISTINCT)"""
    if value in f.known or value in SPECIAL or value == BASE:
        return value
    counts[(i, "u", value)] += 1
    return OTHER


def changed_paths(previous, current):
    paths = (set(previous) | set(current)) - DIFF_IGNORED
    return sorted({schema_path(p) for p in paths if previous.get(p) != current.get(p)})


# the classes of the fields with `get`

def research_consents(state):
    return [c for c in items(dig(state, "metaData", "researchConsents")) if isinstance(c, dict)]


def consent_rule(state):
    consents = research_consents(state)
    if any(filled(c.get("scope")) for c in consents):
        return [SCOPE]
    return [JUSTIFIED if any(filled(c.get("noScopeJustification")) for c in consents) else NEITHER]


def board_dates(state):
    """(Board 1, Board 2): the indication board and the case conference of the care plan"""
    care_plans = [dig(state, "plan", name, "molecularBoardDecisionDate") for name in ("carePlanRd", "carePlanOd")]
    return (parse_date(dig(state, "metaData", "molecularBoardDecisionDate")),
            next((d for d in map(parse_date, care_plans) if d), None))


def board_state(state):
    first, second = board_dates(state)
    return [BOARDS[(0 if second else 1) if first else (2 if second else 3)]]


def board_days(state):
    first, second = board_dates(state)
    return [(second - first).days] if first and second else []


def span_class(days):
    return next((name for limit, name in SPANS if days <= limit), SPAN_LONG)


def onset(state):
    value = dig(state, "case", "diagnosisRd", "symptomOnsetDate")
    if not filled(value):
        return [MISSING]
    if str(value).startswith("1800-01"):
        return [ONSET[1]]
    return [ONSET[0] if re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])(-\d{2})?", str(value)) else ONSET[2]]


def no_matching_code(state, applies):
    """noMatchingCodeExists of the cases whose code systems in diagnoses fulfil `applies`"""
    diagnosis = obj(dig(state, "case", "diagnosisRd"))
    codings = [c for c in items(diagnosis.get("diagnoses")) if isinstance(c, dict)]
    # the Orpha code as rd_evaluation_matrix.evaluate_case reads it: the first coding of the system, if it has a number
    orpha = next((str(c.get("code") or "") for c in codings if c.get("system") == ORPHANET), "")
    systems = {str(c.get("system")) for c in codings if filled(c.get("code")) and c.get("system") != ORPHANET}
    if re.search(r"\d", orpha):
        systems.add(ORPHANET)
    return [label(diagnosis.get("noMatchingCodeExists"))] if applies(systems) else []


def death(entry):
    has_date = filled(entry.get("deathDate"))
    if entry.get("vitalStatus") == "deceased":
        return DEATH[0] if has_date else DEATH[2]
    if entry.get("vitalStatus") == "living":
        return DEATH[3] if has_date else DEATH[1]
    return DEATH[4]


TNM_CATEGORY = {"T": r"(?:[0-4X]|is(?![a-z])|a(?![a-z]))", "N": r"[0-3X]", "M": r"[01X]"}


def tnm_state(state):
    """Whether the TNM codings state T, N and M (in display, text or code, such as 'cT2 (UICC)'), read as
    dnpm_evaluation_matrix.m_state reads the M category"""
    tnm = [c for c in items(dig(state, "case", "diagnosisOd", "tnmClassifications")) if isinstance(c, dict)]
    if not tnm:
        return [TNM[2]]
    texts = [str(c.get(k) or "") for c in tnm for k in ("display", "text", "code")]
    found = all(any(re.search(rf"(?:^|[^A-Za-z])[cpyra]{{0,3}}{letter}{category}", t) for t in texts)
                for letter, category in TNM_CATEGORY.items())
    return [TNM[0] if found else TNM[1]]


def tnm_or_key(state):
    diagnosis = obj(dig(state, "case", "diagnosisOd"))
    tnm = any(filled(c.get(k)) for c in items(diagnosis.get("tnmClassifications")) if isinstance(c, dict)
              for k in ("code", "display", "text"))
    key = any(filled(c.get("key")) for c in items(diagnosis.get("additionalClassification")) if isinstance(c, dict))
    return [TNM_OR_KEY[(0 if key else 1) if tnm else (2 if key else 3)]]


def topography(state):
    code = dig(state, "case", "diagnosisOd", "topography", "code")
    if not filled(code):
        return [MISSING]
    return [TOPOGRAPHY[0] if re.fullmatch(r"C\d\d(\.\d)?", str(code)) else TOPOGRAPHY[1]]


def biomarker(state, leaf):
    """Whether a case with molecular has the complex biomarker; no unit without molecular"""
    if state.get("molecular") is None:
        return []
    entries = items(dig(state, "molecular", "complexBiomarkers"))
    return [PRESENT if any(isinstance(b, dict) and filled(b.get(leaf)) for b in entries) else NOT_PRESENT]


# ---------------------------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------------------------

def observe(f, state, counts, i):
    """Counts a field for the state of a case: BASE once per unit and the values, as (field, per case, value)"""
    if f.kind == DIST:
        if f.get:
            numbers = f.get(state)
        elif not f.per and f.paths[0].split(".")[0] in ("molecular", "plan") and state.get(f.paths[0].split(".")[0]) is None:
            numbers = []    # counts per case of molecular and plan: only the cases that have them
        else:
            per = f.per.split(".") if f.per else []
            numbers = [sum(len(items(e.get(leaf))) if many else filled(e.get(leaf))
                           for container, leaf, many in f.split for e in elements(unit, container[len(per):]) if isinstance(e, dict))
                       for unit in elements(state, per) if isinstance(unit, dict)]
        for n in numbers:
            counts[(i, False, n)] += 1
        return
    if f.get:
        for value in f.get(state):
            counts[(i, False, BASE)] += 1
            counts[(i, False, pooled(f, value, counts, i) if f.kind == ENUM else value)] += 1
        return
    units = any_filled = 0
    for container, leaf, many in f.split:
        for element in elements(state, container):
            value = element.get(leaf) if isinstance(element, dict) and isinstance(leaf, str) else None
            units += 1
            if f.kind == FILL:
                present = any(filled(v) for v in elements(element, leaf)) if isinstance(leaf, list) else filled(value)
                any_filled += present
                counts[(i, False, PRESENT)] += present
            elif many and isinstance(value, list):
                # pooled before the values of the unit are taken once: two unknown values of one unit are one OTHER
                for v in {pooled(f, label(v), counts, i) for v in value} or [EMPTY_LIST]:
                    counts[(i, False, v)] += 1
            else:
                counts[(i, False, pooled(f, label(value), counts, i))] += 1
    counts[(i, False, BASE)] += units
    if f.kind == FILL and f.in_list and units:
        counts[(i, True, BASE)] += 1
        counts[(i, True, PRESENT)] += bool(any_filled)


class Evaluation:
    """
    The counts of the fields, per period and LE. Fed with every submission of the export, also the tests
    (submission), and with every episode of care, its non-test submissions in the order sent (episode); see
    run for an export. `diseases` restricts the fields to those of a use case (RARE, ONCO).
    """

    def __init__(self, start=None, end=None, resolution=None, diseases=None):
        self.start, self.end = (date.fromisoformat(d) if isinstance(d, str) else d for d in (start, end))
        self.resolution = resolution    # QUARTER or MONTH: also one evaluation per quarter or month
        self.fields = [f for f in fields() if not (diseases and f.disease and not set(f.disease) & set(diseases))]
        self.index = {f.kind: i for i, f in enumerate(self.fields) if f.kind in (TYPES, CHANGES, EPISODES)}
        self.tally = {}                 # (period, LE) -> Counter: (field, per case, value) -> n
        self.submitters = {}            # LE -> submitterIds

    def periods(self, d):
        """The periods a date counts for: the whole one and its quarter or month; none outside of [start, end)"""
        if d is None:
            return () if self.start or self.end else (WHOLE,)
        if (self.start and d < self.start) or (self.end and d >= self.end):
            return ()
        if not self.resolution:
            return (WHOLE,)
        return (WHOLE, f"{d.year}-{d.month:02d}" if self.resolution == MONTH else f"{d.year}-Q{(d.month - 1) // 3 + 1}")

    def count(self, periods, le, counts):
        for period in periods:
            self.tally.setdefault((period, le), Counter()).update(counts)

    def submission(self, le, content, submitted=None):
        """A submission of the export, also a test: counted by its type in the period of its date (row 6):
        metaData.submission.date, or the date the caller dates it by (submitted)"""
        meta = obj(dig(content, "metaData", "submission"))
        if meta.get("submitterId"):
            self.submitters.setdefault(le, set()).add(str(meta["submitterId"]))
        i = self.index[TYPES]
        counts = Counter({(i, False, BASE): 1})
        counts[(i, False, pooled(self.fields[i], label(meta.get("type")), counts, i))] += 1
        self.count(self.periods(submitted or parse_date(meta.get("date"))), le, counts)

    def les(self, period=WHOLE):
        """The LEs with a submission or an episode in the period"""
        return {le for p, le in self.tally if p == period}

    def episode(self, le, contents, dates=None, initial=EARLIEST):
        """
        An episode of care: its non-test submissions in the order sent (submitted_order), the LE of the first one.
        A matrix script gives its own dating, so that its section has the cases of its matrix: the date of each
        submission (dates; default metaData.submission.date) and the index of the initial submission the case is
        dated by (initial; default the earliest one, None for none).
        """
        contents = [obj(c) for c in contents]
        dates = list(dates) if dates is not None else [parse_date(dig(c, "metaData", "submission", "date")) for c in contents]
        types = [dig(c, "metaData", "submission", "type") for c in contents]

        # the fields corrections and additions changed, by the date of each (row 7)
        i = self.index[CHANGES]
        for n, content in enumerate(contents):
            periods = self.periods(dates[n]) if types[n] in ("correction", "addition") else ()
            if periods:
                # the effective states before and after it (last_state): a field the submission omits isn't changed
                changes = (changed_paths(flatten(last_state(contents[:n])), flatten(last_state(contents[:n + 1]))) or [NO_CHANGE]
                           if n else [NO_PREVIOUS])
                self.count(periods, le, {(i, False, value): 1 for value in [BASE] + changes})

        # the case: dated by its earliest initial submission, of equal dates the first sent (as
        # dnpm_evaluation_matrix.initial_submission); without one the episode is no case
        if initial == EARLIEST:
            initial = min((n for n, t in enumerate(types) if t == "initial" and dates[n]), key=lambda n: (dates[n], n), default=None)
        elif initial is not None and not dates[initial]:
            initial = None
        periods = self.periods(dates[initial] if initial is not None else next((d for d in dates if d), None))
        if not periods:
            return
        i = self.index[EPISODES]
        counts = Counter({(i, False, BASE): 1, (i, False, WITH_INITIAL if initial is not None else WITHOUT_INITIAL): 1})
        if initial is not None:
            states = {True: contents[initial], False: last_state(contents)}
            disease = dig(contents[-1], "metaData", "submission", "diseaseType")
            for i, f in enumerate(self.fields):
                if f.kind in (ENUM, FILL, DIST) and (not f.disease or disease in f.disease):
                    found = Counter()
                    try:
                        observe(f, states[f.initial], found, i)
                    except Exception:   # a value of a type no field has: the case counts as not readable there, the run goes on
                        found = Counter() if f.kind == DIST else Counter({(i, False, BASE): 1, (i, False, NOT_READABLE): f.kind == ENUM})
                    counts.update(found)
        self.count(periods, le, counts)

    def found_periods(self):
        """The whole period and the quarters or months with data, in order"""
        return [WHOLE] + sorted({p for p, _ in self.tally if p != WHOLE})

    def labels(self):
        return {le: f"{le} ({', '.join(sorted(ids))})" if ids - {le} else le for le, ids in self.submitters.items()}

    def section(self, period=WHOLE, entities=None, labels=None):
        """
        The data-quality section of a period: {"entities", "labels", "rows"}, a row per line of the output with
        the cells {"value", "base", "percent"} of Gesamt and of each LE (entities and labels: those of a matrix
        result, else the LEs with data in the period; Gesamt always counts all LEs)
        """
        table = {}      # (field, per case) -> value -> LE -> n
        for (p, le), counts in self.tally.items():
            if p == period:
                for (i, per_case, value), n in counts.items():
                    table.setdefault((i, per_case), {}).setdefault(value, Counter())[le] += n
        if entities is None:
            entities = [TOTAL] + sorted(self.les(period))
        labels = labels or {TOTAL: TOTAL, **{le: self.labels().get(le, le) for le in entities[1:]}}
        rows = []

        def of(counts, entity):
            return sum(counts.values()) if entity == TOTAL else counts.get(entity, 0)

        def add(i, f, level="", base="", item="", cells=None, unit="", note=None, **marks):
            """A line. Besides the texts for people it says what it is for programs, so that none has to read the
            German labels: query_id (the query), fields (the paths, as list), and the marks stat (a statistic of a
            distribution, STATS), special (a line that is no value of the field, SPECIALS), per_case (the second
            fill-rate line of a field in a list), in_schema (a value: whether the schema has it; None for a special
            line and for a field without a list of values)"""
            rows.append({"key": f"{f.id}|{level}|{item}", "query_id": f.id, "sheet_row": f.row, "section": f.section,
                         "content": f.content, "name": f.name, "query": f.result, "fields": list(f.paths), "kind": f.kind,
                         "level": level, "base_label": base, "item": item, "unit": unit, "in_schema": None, "special": None,
                         "stat": None, "per_case": False, **marks, "by_diagnosis_code": f.by_code, "values": cells,
                         "note": f.note if note is None else note})

        def shares(i, f, level, base, item, counts, bases, **marks):
            add(i, f, level, base, item, {e: {"value": of(counts, e), "base": of(bases, e), "percent": percent(of(counts, e), of(bases, e))}
                                          for e in entities}, "Anzahl", **marks)

        for i, f in enumerate(self.fields):
            level, base = f.unit()
            counts = table.get((i, False), {})
            bases = counts.get(BASE, Counter())
            if f.kind == NOT_AVAILABLE:
                add(i, f, item="nicht verfügbar", special="not_available")
            elif f.kind == PERIOD:
                add(i, f, item=period, note=f"{self.start or 'Anfang'} bis {self.end or 'Ende'} (exklusiv); Fälle nach dem Datum "
                    "ihrer frühesten Erstmeldung, Einreichungen (Zeilen 6 und 7) nach ihrem Datum")
            elif f.kind == FILL:
                shares(i, f, level, base, PRESENT, counts.get(PRESENT, Counter()), bases)
                if f.in_list:
                    per_case = table.get((i, True), {})
                    shares(i, f, "Fall", f"Fälle, die {base} haben", PRESENT_ANY, per_case.get(PRESENT, Counter()),
                           per_case.get(BASE, Counter()), per_case=True)
            elif f.kind == DIST:
                numbers = {e: sorted(Counter({n: of(units, e) for n, units in counts.items()}).elements()) for e in entities}
                if not f.get:       # a count per unit: the units with at least one, and the sum
                    add(i, f, level, base, AT_LEAST_ONE, {e: {"value": sum(n > 0 for n in v), "base": len(v),
                                                             "percent": percent(sum(n > 0 for n in v), len(v))}
                                                         for e, v in numbers.items()}, "Anzahl", stat=STATS[AT_LEAST_ONE])
                    add(i, f, level, base, SUM, {e: {"value": sum(v), "base": len(v), "percent": None} for e, v in numbers.items()},
                        SUM, stat=STATS[SUM])
                stats = {e: distribution(v) for e, v in numbers.items()}
                for k, name in enumerate(STATISTICS):
                    add(i, f, level, base, name, {e: {"value": stats[e][k], "base": len(numbers[e]), "percent": None}
                                                 for e in entities}, "Statistik", stat=STATS[name])
            else:
                # the values the schema doesn't have are pooled when counted (pooled): never a text of the export here
                for value in ordered(f, counts):
                    # the pooled values are values the schema doesn't have; the other special lines are no values
                    schema = False if value == OTHER else None if value in SPECIALS or not f.known else value in f.known
                    shares(i, f, level, base, value, counts.get(value, Counter()), bases, in_schema=schema,
                           special=SPECIALS.get(value))
                unknown = table.get((i, "u"), {})
                if unknown:     # how many distinct values the schema doesn't have, per column: a number only
                    add(i, f, level, base, UNKNOWN_DISTINCT,
                        {e: {"value": sum(1 for at in unknown.values() if of(at, e)), "base": None, "percent": None} for e in entities},
                        "Anzahl", special=SPECIALS[UNKNOWN_DISTINCT])
        return {"format": FORMAT, "sheet": SHEET, "entities": entities, "labels": labels, "rows": rows, "notes": list(NOTES)}


SPECIAL = (OTHER, EMPTY_LIST, NOT_SIMPLE, NOT_READABLE, MISSING, NO_CHANGE, NO_PREVIOUS, NO_CHANGES, UNKNOWN_DISTINCT, UNKNOWN_FIELD)
# what a line is, for programs reading a section ("special" and "stat" of a line); FORMAT 2 has them, and
# "query_id", "per_case" and "fields" as a list
FORMAT = 2
SPECIALS = {OTHER: "other", EMPTY_LIST: "empty_list", NOT_SIMPLE: "not_simple", NOT_READABLE: "not_readable", MISSING: "missing",
            NO_CHANGE: "no_change", NO_PREVIOUS: "no_previous", NO_CHANGES: "no_changes", UNKNOWN_DISTINCT: "unknown_distinct",
            UNKNOWN_FIELD: "unknown_field"}
STATS = dict(zip((AT_LEAST_ONE, SUM) + STATISTICS, ("at_least_one", "sum", "mean", "median", "q1", "q3", "min", "max")))
NOT_SUPPRESSED = ("Keine Unterdrückung kleiner Zahlen: der Abschnitt hat keine Zeile je Diagnosecode. Nur für die Datenknoten "
                  "und den jeweiligen LE bestimmt.")
SHEET = "Daten Qualitätsabfragen und Statistik.V4sb_cs30112026.xlsx, Blatt Datenqualität_KDK"
NOTES = (
    f"Datenqualitätsabfragen nach {SHEET}; 'Zeile' ist die Zeile dieses Blatts. Werte und Pfade nach dem BfArM-Schema.",
    "Gezählt werden Fälle (Episoden mit Erstmeldung) in ihrem letzten Stand, nicht Einreichungen: die letzte Einreichung, "
    "molecular und plan aus der letzten Einreichung, die sie enthält, die Follow-up-Einträge aller Einreichungen je einmal. "
    "Forschungseinwilligung (Zeilen 11 bis 14): Stand der Erstmeldung.",
    "Zeitraum: ein Fall zählt im Zeitraum seiner frühesten Erstmeldung; nur die Zeilen 6 und 7 zählen Einreichungen, nach "
    "ihrem eigenen Datum.",
    "Jede Zahl mit Bezug: 'Ebene' nennt, was gezählt wird (Fall, Variante, Empfehlung, Follow-up-Eintrag ...), 'Bezug' die "
    "Basis des Anteils. Felder in Listen haben eine zweite Zeile je Fall (Fälle mit mindestens einem Eintrag mit dem Feld). "
    "Anzahlen je Einheit als Verteilung: Einheiten mit mindestens 1, Summe, Mittelwert, Median, Quartile, Minimum, Maximum; "
    "die Basis ist dort die Zahl der Einheiten.",
    f"Genannt werden nur die Werte des Schemas; jeder andere Wert zählt unter '{OTHER}', die Zahl der verschiedenen solchen "
    f"Werte steht in '{UNKNOWN_DISTINCT}', nie ihr Text: ein solcher Wert kann auch eine falsch eingetragene Kennung sein. "
    f"'(fehlt)': Einheit ohne das Feld. Zeile 7: ein geändertes Feld mit einem Schlüssel außerhalb des Schemas zählt unter '{UNKNOWN_FIELD}'.",
    NOT_SUPPRESSED,
)


def ordered(f, counts):
    """The values of a field: those of the schema in its order, then others, then the special ones"""
    found = [v for v in counts if v != BASE]
    if f.kind == CHANGES:
        changes = sorted((v for v in found if v not in SPECIAL), key=lambda v: (-sum(counts[v].values()), v))
        return (changes + [v for v in SPECIAL if v in counts]) or [NO_CHANGES]
    return list(f.known) + sorted(v for v in found if v not in f.known and v not in SPECIAL) + [v for v in SPECIAL if v in counts]


QUARTER, MONTH = "quarter", "month"


def run(export, start=None, end=None, resolution=None):
    """
    The evaluation of an export (rows() twice in the same order): first every submission and the number of
    submissions of each episode, then the episodes, each evaluated once its last submission is read and then
    dropped, so that only the submissions of unfinished episodes are in memory (one episode at a time for an
    export ordered by case; as dnpm_evaluation_matrix.run_passes)
    """
    def read(row):
        content = row.get("content") if isinstance(row.get("content"), dict) else {}
        meta = obj(dig(content, "metaData", "submission"))
        # the LE: the site of the export, else the submitterId, as in the matrix scripts; it belongs to the key: the
        # same patient and episode ids at two LEs are two episodes
        le = str(row.get("site") or meta.get("submitterId") or "?")
        if le.casefold() == TOTAL.casefold():
            raise ValueError(f"LE {le!r}: the name of the column of all LEs is reserved; rename the site of the export")
        key = json.dumps([le, row.get("useCase"), row.get("patient"), row.get("episodeOfCare")])
        return key, le, meta.get("type") == "test", content

    evaluation = Evaluation(start, end, resolution)
    expected = Counter()
    for row in export.rows():
        key, le, test, content = read(row)
        evaluation.submission(le, content)
        expected[key] += not test
    pending, done = {}, 0
    for row in export.rows():
        key, le, test, content = read(row)
        if test:
            continue
        rows = pending.setdefault(key, [])
        rows.append((submitted_order(row.get("submittedAt"), content), le, content))
        if len(rows) == expected[key]:
            del pending[key]
            done += 1
            rows.sort(key=lambda r: r[0])      # stable: equal times keep the order of the export
            evaluation.episode(rows[0][1], [content for _, _, content in rows])
    if pending or done != sum(1 for n in expected.values() if n):
        raise ValueError("the export changed between the two passes (other submissions of an episode than in the first)")
    return evaluation


# ---------------------------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------------------------

def delimiter_argument(text):
    """--delimiter of the command lines: one character, checked before anything is written or deleted"""
    if len(text) != 1 or text in ('"', "\r", "\n"):
        raise argparse.ArgumentTypeError(f"a CSV delimiter is one character other than a quote or line break: {text!r}")
    return text


def text_cell(x):
    """A text of the export as CSV cell: not read as a formula by a spreadsheet"""
    return f"'{x}" if isinstance(x, str) and (x[:1] in ("\t", "\r", "\n") or x.lstrip()[:1] in ("=", "+", "-", "@")) else x


# ---------------------------------------------------------------------------------------------
# Publishing files (shared by the matrix scripts and monthly_matrices.py)
# ---------------------------------------------------------------------------------------------

STAGING = ".staging-"       # the private directory a run writes its files into before it publishes them
CASE_MARKERS = ("_faelle_mit_auffaelligkeiten_", "_rueckfragen")     # file names with case identifiers


def staging_dir(folder):
    """An exclusive, private staging directory of this invocation next to its destinations"""
    return tempfile.mkdtemp(prefix=STAGING, dir=folder or ".")


def abandoned_case_files(folder):
    """Files with case identifiers in hidden (staging) directories an interrupted run left in a folder"""
    found = []
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder or ".") else ():
        if name.startswith(".") and os.path.isdir(os.path.join(folder, name)):
            for base, _, files in os.walk(os.path.join(folder, name)):
                found += [os.path.join(base, f) for f in files if any(m in f.lower() for m in CASE_MARKERS)]
    return found


def refuse_case_files(output):
    """Refuses an output stem with case files beside it (<output>_faelle_mit_auffaelligkeiten_*, the <output>_rueckfragen*
    of versions before 12/2026; compared without case, as on macOS and Windows) or in a staging directory an interrupted
    run left: the new outputs would sit next to identifiable files"""
    folder, stem = os.path.split(output)
    old = sorted(f for f in (os.listdir(folder or ".") if os.path.isdir(folder or ".") else ())
                 if any(f.lower().startswith((stem + m).lower()) for m in CASE_MARKERS))
    old += abandoned_case_files(folder or ".")
    if old:
        raise SystemExit(f"case files of an earlier run beside {output}: {', '.join(old[:3])}{', …' if len(old) > 3 else ''}; "
                         "remove them or use another --output (monthly_matrices.py: --replace or another --output-dir)")


def install(stage, moves, retire=()):
    """
    Publishes the files a run wrote into its staging directory: moves {new file: destination}, retire: earlier files to
    remove. Every destination is checked first (a directory or an unwritable folder: refused, nothing changed); then
    the earlier files are moved aside into the staging directory, the new ones into place; on an error the new ones are
    removed and the earlier ones restored. The caller removes the staging directory afterwards.
    """
    for dest in moves.values():
        folder = os.path.dirname(dest) or "."
        if os.path.isdir(dest) or (os.path.lexists(dest) and not os.path.isfile(dest)):
            raise SystemExit(f"{dest} exists and is no file: nothing written")
        if not os.access(folder, os.W_OK):
            raise SystemExit(f"{folder} is not writable: nothing written")
    keep = os.path.join(stage, "earlier")
    os.makedirs(keep, exist_ok=True)
    aside, installed = [], []
    try:
        for n, path in enumerate(dict.fromkeys([d for d in moves.values() if os.path.lexists(d)] + list(retire))):
            os.replace(path, os.path.join(keep, str(n)))
            aside.append((path, os.path.join(keep, str(n))))
        for new, dest in moves.items():
            os.replace(new, dest)
            installed.append(dest)
    except BaseException:
        for dest in installed:
            if os.path.lexists(dest):
                os.remove(dest)
        for path, kept in reversed(aside):
            os.replace(kept, path)
        raise


def write_csv(path, section, entities=None, delimiter=";", notes=()):
    """The lines of a section, with the count, base and share of each of the entities (default: all)"""
    entities = entities or section["entities"]
    names = [text_cell(section["labels"][e]) for e in entities]

    def number(x):
        return str(x).replace(".", ",") if isinstance(x, float) and delimiter == ";" else ("" if x is None else x)

    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, delimiter=delimiter)
        writer.writerow(["Bereich", "Zeile", "Inhalt", "Datenkranz-Feldname", "Ausleitung an BfArM", "ausgewertetes Feld",
                         "Ebene", "Bezug", "Wert", *(h for n in names for h in (n, f"{n}: Basis", f"{n}: Anteil (%)")),
                         "Bemerkung"])
        for r in section["rows"]:
            cells = [number(r["values"][e][k]) if r["values"] else "" for e in entities for k in ("value", "base", "percent")]
            fields = ", ".join(r["fields"]) if isinstance(r["fields"], list) else r["fields"]    # a list since format 2
            writer.writerow([r["section"], r["sheet_row"], r["content"], r["name"], r["query"], fields, r["level"],
                             r["base_label"], text_cell(r["item"]), *cells, r["note"]])
        for note in notes:
            writer.writerow(["Export", "", "", "", "", "", "", "", "", *[""] * 3 * len(entities), note])


def output_paths(output, evaluation, per_le):
    """
    [(path, period, entities or None)] of the files: <output> of the whole period and <stem>_<period><ext> of
    each quarter or month, per_le also <stem>[_<period>]_<LE><ext> of each LE with data in it (the LE with
    characters other than letters, digits, . _ - as _). Refuses two files of the same name (two LEs, or an LE
    named like a period): an LE would get the file of another one or of all LEs.
    """
    stem, ext = os.path.splitext(output)
    paths, seen = [], {}
    for period in evaluation.found_periods():
        base = stem if period == WHOLE else f"{stem}_{period}"
        for le in [None] + sorted(evaluation.les(period) if per_le else ()):
            path = base + ext if le is None else f"{base}_{re.sub(r'[^A-Za-z0-9._-]', '_', le)}{ext}"
            other = seen.setdefault(path.lower(), (period, le))
            if other != (period, le):
                raise ValueError(f"{path} would be written twice: for {other[1] or 'all LEs'} ({other[0]}) and for "
                                 f"{le or 'all LEs'} ({period}); rename the LE (site of the export) or the output")
            paths.append((path, period, None if le is None else [TOTAL, le]))
    return paths


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    parser.add_argument("export", help="result JSON of export-datenkranz")
    parser.add_argument("--from", dest="start", metavar="DATE", type=date.fromisoformat,
                        help="cases with their earliest initial submission (and submissions with submission:date) at or after DATE (ISO)")
    parser.add_argument("--until", dest="end", metavar="DATE", type=date.fromisoformat, help="... before DATE (exclusive)")
    parser.add_argument("--per-quarter", action="store_true",
                        help="also one CSV per calendar quarter with data, <output>_<YYYY>-Q<n>.csv")
    parser.add_argument("--per-le", action="store_true",
                        help="also one CSV per LE (and quarter), <output>[_<quarter>]_<LE>.csv, with the columns of that LE and of all LEs")
    parser.add_argument("--output", default="datenqualitaet.csv", help="CSV file to write (default: %(default)s)")
    parser.add_argument("--delimiter", type=delimiter_argument, default=";", help="CSV delimiter (default: %(default)s, for Excel with German locale)")
    args = parser.parse_args(argv)

    try:
        export = Export(args.export)
        evaluation = run(export, args.start, args.end, QUARTER if args.per_quarter else None)
        paths = output_paths(args.output, evaluation, args.per_le)
    except (OSError, ValueError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    notes = [f"{export.failures} Submissions des gesamten Exports konnten nicht in den Datenkranz konvertiert werden, "
             "siehe Tabelle 'failures' des Exports"] if export.failures else []
    sections = {}
    for path, period, entities in paths:
        if period not in sections:
            sections[period] = evaluation.section(period)
        write_csv(path, sections[period], entities, args.delimiter, notes)
    cases = next(r for r in sections[WHOLE]["rows"] if r["item"] == WITH_INITIAL)["values"][TOTAL]["value"]
    print(f"{cases} cases evaluated, written {len(paths)} files: {args.output}"
          + (f" and {len(paths) - 1} per quarter or LE" if len(paths) > 1 else ""), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
