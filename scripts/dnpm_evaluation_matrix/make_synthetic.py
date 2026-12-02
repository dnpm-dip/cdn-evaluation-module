#!/usr/bin/env python3
"""
A synthetic export of oncology Datenkranz submissions (format of export-datenkranz, useCase MTB) for
developing dashboards on the output of dnpm_evaluation_matrix.py. All data are random: LEs are named
LE-A, LE-B, ..., patients p00001, ...; no value stems from real cases. The fields are those the DIP
mapping (bfarm-schema-dto-model oncology 1.0.7) writes; a few cases carry deliberate errors (impossible
dates, unconvertible submissions, episodes without initial submission, a first follow-up dated before GFK1)
so the plausibility checks aren't empty. The dates follow the care process (diagnosis, MV consent, GFK1, GFK2,
initial submission; therapy start and follow-ups after GFK2), so the Zeitstrahl relative to GFK1 is
plausible: consent and diagnosis before GFK1, all other milestones after it.

With --rd-cases the export also has rare disease submissions (useCase RD, make_rd_case), with the fields
rd_evaluation_matrix.py and data_quality_mvh.py read, for runs of both use cases (monthly_matrices.py) and
the RD dashboard.

Example:
  python3 make_synthetic.py --output synthetic-export.json --cases 1500 --les 6 --start 2025-09 --months 14
  python3 dnpm_evaluation_matrix.py synthetic-export.json --reference-date 2026-11-01 --output onko-matrix
  python3 make_synthetic.py --output synthetic-export.json --cases 3000 --rd-cases 2000 --les 20
"""

import argparse
import json
import random
from datetime import date, datetime, timedelta

ICD10 = "http://fhir.de/CodeSystem/bfarm/icd-10-gm"
ICDO3 = "urn:oid:2.16.840.1.113883.6.43.1"
ATC = "http://fhir.de/CodeSystem/bfarm/atc"
MDAT_RESEARCH_USE = "2.16.840.1.113883.3.1937.777.24.5.3.8"

# (ICD-10-GM main diagnosis, ICD-O-3 topography, ICD-O-3 morphology, weight)
ENTITIES = (
    ("C34.1", "C34.1", "8140/3", 15), ("C18.7", "C18.7", "8140/3", 9), ("C25.0", "C25.0", "8500/3", 8),
    ("C50.9", "C50.9", "8500/3", 7), ("C49.2", "C49.2", "8890/3", 9), ("C80.0", "C80.9", "8010/3", 6),
    ("C92.0", "C42.1", "9861/3", 5), ("D46.9", "C42.1", "9989/1", 2), ("C56", "C56.9", "8441/3", 5),
    ("C71.9", "C71.9", "9440/3", 5), ("C22.1", "C22.1", "8160/3", 5), ("C16.9", "C16.9", "8140/3", 4),
    ("C43.5", "C44.5", "8720/3", 3), ("C61", "C61.9", "8140/3", 3), ("C64", "C64.9", "8312/3", 3),
    ("C10.9", "C10.9", "8070/3", 3), ("C73", "C73.9", "8260/3", 1), ("C17.0", "C17.0", "8240/3", 1),
    ("D05.1", "C50.9", "8500/2", 1),
)
SUBSTANCES = ("L01EA01", "L01EB04", "L01FF02", "L01XK01", "L01EC01", "L01EX07", "L02BB04", "L01EH01")


def iso(d):
    return d.isoformat()


def add_months(d, months):
    y, m = divmod(d.year * 12 + d.month - 1 + months, 12)
    return date(y, m + 1, min(d.day, 28))


def broad_consent(start, kind="permit"):
    return {"resourceType": "Consent", "status": "active", "provision": {
        "type": "deny", "period": {"start": iso(start)},
        "provision": [{"type": kind, "period": {"start": iso(start), "end": iso(add_months(start, 360))},
                       "code": [{"coding": [{"system": "urn:oid:2.16.840.1.113883.3.1937.777.24.5.3",
                                             "code": MDAT_RESEARCH_USE}]}]}]}}


def make_case(rnd, i, le, initial_date):
    """The fixed facts of a synthetic case, and its submissions as (type, date, content) tuples"""
    main, topo, morph, _ = rnd.choices(ENTITIES, weights=[e[3] for e in ENTITIES])[0]
    paediatric = rnd.random() < 0.06
    birth = date(initial_date.year - (rnd.randint(1, 17) if paediatric else rnd.randint(22, 86)), rnd.randint(1, 12), 1)
    mtb = initial_date - timedelta(days=rnd.randint(2, 40))
    gfk1 = mtb - timedelta(days=max(8, int(rnd.gauss(55, 20))))
    consent_date = gfk1 - timedelta(days=rnd.randint(0, 20))
    included = rnd.random() > 0.02
    library = "none" if not included or rnd.random() < 0.04 else rnd.choices(["wgs", "wes", "panel", "wgs_lr"], [70, 22, 6, 2])[0]
    sequenced = library != "none"
    has_plan = sequenced and rnd.random() < 0.93
    if rnd.random() < 0.01:                    # deliberate error: MTB reported after the submission date
        mtb = initial_date + timedelta(days=5)

    n_recs = rnd.choices([0, 1, 2, 3, 4], [28, 30, 22, 12, 8])[0] if has_plan else 0
    recs = [{
        "identifier": f"rec-{i}-{k}",
        "type": rnd.choices(["inLabel", "offLabel", "compassionateUse", "unknown"], [25, 65, 5, 5])[0],
        "substances": [{"code": {"code": rnd.choice(SUBSTANCES), "system": ATC, "version": "2025"}}],
        "evidenceLevel": rnd.choices(["m1A", "m1B", "m1C", "m2A", "m2B", "m2C", "m3", "m4", "undefined"],
                                     [8, 10, 6, 14, 18, 12, 20, 8, 4])[0],
        "evidenceLevelDetails": rnd.sample(["is", "iv", "Z", "R"], rnd.choice([0, 0, 1, 2])),
        "priority": k + 1,
        **({"variants": [f"snv-{i}-0"]} if rnd.random() < 0.85 else {}),
        "therapeuticStrategy": rnd.choices(["ZS", "IM", "CZ", "IZ", "CH", "HO", "SO"], [55, 15, 8, 8, 6, 4, 4])[0],
    } for k in range(n_recs)]
    studies = [{"identifier": f"study-{i}", "register": rnd.choice(["NCT", "NCT", "DRKS", "Eudra-CT/CTIS", "yesButStudyIsUnknown"]),
                "name": "Synthetische Studie", "id": f"SYN{i:05d}", "evidenceLevel": rnd.choice(["m1B", "m2A", "m2B", "m3"]),
                "evidenceLevelDetails": [], "priority": n_recs + 1}] if has_plan and rnd.random() < 0.15 else []
    n_snv = min(int(rnd.expovariate(1 / 5)), 40) if sequenced else 0
    molecular = {
        "smallVariants": [{
            "identifier": f"snv-{i}-{k}", "genomicSource": "somatic", "chromosome": str(rnd.randint(1, 22)),
            "gene": {"code": f"HGNC:{rnd.randint(1, 50000)}", "display": "GEN", "system": "https://www.genenames.org/"},
            "localization": "coding", "startPosition": 1000 + k, "endPosition": 1000 + k, "ref": "C", "alt": "T",
            "dnaChange": "c.100C>T", **({"proteinChange": "p.R34*"} if rnd.random() < 0.9 else {}),
            "transcriptId": {"code": "ENST00000000000", "system": "https://www.ensembl.org"},
        } for k in range(n_snv)],
        "copyNumberVariants": [{
            "identifier": f"cnv-{i}-{k}", "genomicSource": "somatic", "localization": "coding",
            "cnvType": rnd.choice(["loss", "lowLevelGain", "highLevelGain"]), "chromosome": str(rnd.randint(1, 22)),
            "gene": {"code": f"HGNC:{rnd.randint(1, 50000)}", "display": "GEN"},
            **({"startPosition": 5000, "endPosition": 9000} if rnd.random() < 0.7 else {}),
        } for k in range(min(int(rnd.expovariate(1 / 2)), 15))],
        "complexBiomarkers": [{"identifier": f"bm-{i}"}],
    } if sequenced and rnd.random() < 0.97 else None
    if molecular and rnd.random() < 0.85:
        molecular["complexBiomarkers"][0]["tmb"] = round(rnd.lognormvariate(1.2, 1.0), 1)
    if molecular and rnd.random() < 0.4:       # the DIP copies the HRD interpretation into all three fields
        hrd = rnd.random() < 0.15
        molecular["complexBiomarkers"][0].update(hrdHigh=hrd, lstHigh=hrd, taiHigh=hrd)
    for key in ("smallVariants", "copyNumberVariants"):
        if molecular and not molecular[key]:
            del molecular[key]

    consents = [{"schemaVersion": "2025.0.3", "presentationDate": iso(consent_date),
                 "scope": broad_consent(consent_date, "permit" if rnd.random() < 0.97 else "deny")}] if rnd.random() < 0.72 else []

    def content(kind, submitted, follow_up=None, ecog=None):
        c = {
            "metaData": {
                "submission": {"date": iso(submitted), "type": kind, "submitterId": f"SYN-{le}", "clinicalDataNodeId": "SYN-KDK",
                               **({"genomicDataCenterId": "SYN-GRZ"} if sequenced else {}), "diseaseType": "oncological"},
                "coverageType": coverage,
                "mvConsent": {"presentationDate": iso(consent_date), "version": "2025.0.1",
                              "scope": [{"date": iso(consent_date), "domain": d, "type": "permit"}
                                        for d in ("mvSequencing", "reIdentification", "caseIdentification")]},
                "researchConsents": consents, "tanC": f"{le}-{i:05d}-{kind}-{iso(submitted)}",
                "gender": gender, "birthDate": f"{birth.year}-{birth.month:02d}", "addressAGS": "",
                "decisionToInclude": included, "molecularBoardDecisionDate": iso(gfk1),
            },
            "case": {"diagnosisOd": {
                "mainDiagnosis": {"code": main, "system": ICD10, "version": "2025", "date": iso(diagnosis_date)},
                "ecogPerformanceStatusScore": ecog or ecog_initial, "germlineDiagnosisConfirmed": germline,
                **({"germlineDiagnoses": [{"code": "Z80.3", "system": ICD10, "version": "2025"}]} if germline else {}),
                "histology": {"code": morph, "system": ICDO3, "version": "3.2"},
                "topography": {"code": topo, "system": ICDO3, "version": "3.2"},
                **({"grading": grading} if grading else {}),
                **({"tnmClassifications": tnm} if tnm else {}),
                "libraryType": library,
            }, **({"priorProcedures": procedures} if procedures else {})},
        }
        if molecular:
            c["molecular"] = molecular
        if has_plan:
            c["plan"] = {"carePlanOd": {
                "molecularBoardDecisionDate": iso(mtb), "studyRecommended": bool(studies),
                "counsellingRecommended": counselling, "reEvaluationRecommended": reevaluation,
                "interventionRecommended": False, **({"otherRecommendations": other} if other else {})}}
            if recs:
                c["plan"]["recommendedSystemicTherapies"] = recs
            if studies:
                c["plan"]["recommendedStudies"] = studies
        if follow_up:
            c["followUp"] = {"followUpOds": [follow_up]}
        return c

    gender = rnd.choices(["male", "female", "other"], [52, 47, 1])[0]
    coverage = rnd.choices(["GKV", "PKV", "BG", "SEL"], [86, 11, 1, 2])[0]
    diagnosis_date = gfk1 - timedelta(days=int(rnd.expovariate(1 / 500)) + 10)
    ecog_initial = rnd.choices(["0", "1", "2", "3", "unknown", "notApplicable"], [30, 40, 12, 3, 13, 2])[0]
    germline = rnd.random() < 0.05
    grading = rnd.choices(["1", "2", "3", "4", "X", "U", None], [5, 20, 30, 5, 5, 5, 30])[0]
    m = rnd.choice(["cM0", "cM1", "cM1a", "pM1"])
    tnm = [{"code": str(900000 + k), "system": "http://snomed.info/sct", "version": "2025",
            "display": f"{t} (UICC)"} for k, t in enumerate(("cT2", "cN1", m))] if rnd.random() < 0.6 else None
    procedures = [{"treatmentType": rnd.choice("OANIS"), "intention": rnd.choice("KPPPSX"),
                   "therapyStartDate": iso(diagnosis_date + timedelta(days=30 + 90 * k)),
                   **({"terminationReasonOBDS": rnd.choice("EPAPS")} if rnd.random() < 0.7 else {}),
                   **({"therapyResponse": rnd.choice(["PD", "PD", "SD", "PR"])} if rnd.random() < 0.5 else {})}
                  for k in range(rnd.choices([0, 1, 2, 3, 4], [20, 30, 25, 15, 10])[0])]
    counselling, reevaluation = rnd.random() < 0.12, rnd.random() < 0.05
    other = rnd.sample(["WW", "OP", "ST", "KW", "SO"], rnd.choice([0, 0, 0, 1]))

    submissions = [("initial", initial_date, content("initial", initial_date))]
    if rnd.random() < 0.08:
        d = initial_date + timedelta(days=rnd.randint(5, 60))
        submissions.append(("correction", d, content("correction", d)))
    if rnd.random() < 0.03:
        d = initial_date + timedelta(days=rnd.randint(5, 60))
        submissions.append(("addition", d, content("addition", d)))

    # follow-ups every 3 to 6 months while alive, reported a few weeks later
    started, therapies, fu_date, deceased = [], [], mtb, False
    # deliberate error in about 1 % of the cases: the first follow-up dated before GFK1 (own generator, so the
    # other random values don't change)
    early_follow_up = random.Random(f"early-follow-up-{i}").random() < 0.01
    while not deceased:
        fu_date = fu_date + timedelta(days=rnd.randint(90, 180))
        if rnd.random() < 0.25:
            break   # no (further) follow-up documented
        for rec in recs:
            if rec["identifier"] not in started and rnd.random() < 0.3:
                started.append(rec["identifier"])
                start = mtb + timedelta(days=rnd.randint(7, 70))
                therapies.append({"reference": rec["identifier"], "therapyStartDate": iso(start),
                                  **({"therapyEndDate": iso(start + timedelta(days=120)),
                                      "terminationReasonOBDS": rnd.choice("EPPAVS")} if rnd.random() < 0.4 else {}),
                                  **({"therapyResponse": rnd.choice(["PD", "SD", "PR", "CR"]),
                                      "therapyResponseDate": iso(start + timedelta(days=60))} if rnd.random() < 0.6 else {}),
                                  "substances": rec["substances"]})
        if rnd.random() < 0.1 and not therapies:
            therapies.append({"reference": f"own-{i}", "therapyStartDate": iso(fu_date - timedelta(days=30))})
        deceased = rnd.random() < 0.15
        shown_date = gfk1 - timedelta(days=21) if early_follow_up and not any(k == "followup" for k, _, _ in submissions) else fu_date
        fu = {"followUpDate": iso(shown_date), "metachroneDiagnoses": rnd.random() < 0.02,
              "ecogPerformanceStatusScore": rnd.choice(["0", "1", "2", "3", "unknown"]),
              "vitalStatus": "deceased" if deceased else "living",
              **({"deathDate": iso(fu_date - timedelta(days=10))} if deceased and rnd.random() < 0.9 else {}),
              **({"therapies": list(therapies)} if therapies else {})}
        d = fu_date + timedelta(days=rnd.randint(3, 40))
        submissions.append(("followup", d, content("followup", d, fu, fu["ecogPerformanceStatusScore"])))
    return submissions


ORPHANET = "https://www.orpha.net"
ALPHA_ID = "http://fhir.de/CodeSystem/bfarm/alpha-id"
HPO = "https://hpo.jax.org"
RD_DIAGNOSES = (("G71.0", "ORPHA:98896"), ("G12.1", "ORPHA:83330"), ("Q87.4", "ORPHA:558"), ("E84.0", "ORPHA:586"),
                ("G40.4", "ORPHA:33069"), ("Q85.0", "ORPHA:636"), ("E75.2", "ORPHA:324"), ("G11.1", "ORPHA:95"))


def make_rd_case(rnd, i, le, initial_date):
    """A synthetic rare disease case: its submissions as (type, date, content) tuples"""
    child = rnd.random() < 0.55
    birth = date(initial_date.year - (rnd.randint(1, 17) if child else rnd.randint(18, 70)), rnd.randint(1, 12), 1)
    closed = rnd.random() < 0.7             # the second case conference took place before the initial submission
    gfk2 = initial_date - timedelta(days=rnd.randint(2, 30))
    gfk1 = gfk2 - timedelta(days=max(15, int(rnd.gauss(120, 40)))) if closed else initial_date - timedelta(days=rnd.randint(3, 40))
    consent_date = gfk1 - timedelta(days=rnd.randint(0, 30))
    assessment = rnd.choices(["confirmedGeneticDiagnosis", "partialGeneticDiagnosis", "suspectedGeneticDiagnosis",
                              "furtherGeneticDiagnosticRecommended", "noGeneticDiagnosis"], [30, 5, 15, 10, 40])[0] if closed else "noGeneticDiagnosis"
    icd, orpha = rnd.choice(RD_DIAGNOSES)
    diagnoses = [{"code": icd, "system": ICD10, "version": "2025"}]
    if rnd.random() < 0.8:
        diagnoses += [{"code": orpha, "system": ORPHANET, "version": "2025"}, {"code": f"I{rnd.randint(1000, 99999)}", "system": ALPHA_ID, "version": "2025"}]
    solved = assessment in ("confirmedGeneticDiagnosis", "partialGeneticDiagnosis")

    def variant(k):
        return {"identifier": f"rdv-{i}-{k}", "genes": [{"code": f"HGNC:{rnd.randint(1, 50000)}"}],
                **({"cdnaChange": "c.100C>T"} if rnd.random() < 0.9 else {}), **({"proteinChange": "p.R34*"} if rnd.random() < 0.7 else {}),
                **({"acmgClass": rnd.choice("345")} if rnd.random() < 0.85 else {}),
                **({"acmgCriteria": [{"value": "PVS1"}, {"value": "PM2"}]} if rnd.random() < 0.5 else {}),
                **({"zygosity": rnd.choice(["heterozygous", "homozygous", "compHet", "hemi"])} if rnd.random() < 0.9 else {}),
                **({"segregationAnalysis": rnd.choice(["notPerformed", "deNovo", "fromFather", "fromMother"])} if rnd.random() < 0.6 else {}),
                **({"modeOfInheritance": rnd.choice(["dominant", "recessive", "XLinked", "unclear"])} if rnd.random() < 0.8 else {})}

    molecular = None
    if closed and (solved or rnd.random() < 0.3):
        molecular = {"smallVariants": [{**variant(k), "chromosome": "1", "startPosition": 100, "endPosition": 100, "ref": "C", "alt": "T"}
                                       for k in range(rnd.choice([1, 1, 2, 3]))]}
        if rnd.random() < 0.15:
            molecular["copyNumberVariants"] = [{**variant(8), "chromosome": "2", "startPosition": 100, "endPosition": 900, "type": "loss"}]
        if rnd.random() < 0.08:
            molecular["structuralVariants"] = [{**variant(9), **({"description": "46,XX,t(9;22)(q34;q11)"} if rnd.random() < 0.6 else {})}]
    therapy = closed and rnd.random() < 0.3
    study = closed and rnd.random() < 0.1
    plan = {
        "carePlanRd": {"molecularBoardDecisionDate": iso(gfk2), "studyRecommended": study, "counsellingRecommended": rnd.random() < 0.5,
                       "reEvaluationRecommended": not solved and rnd.random() < 0.5, "therapyRecommended": therapy,
                       "clinicalManagementRecommended": rnd.random() < 0.4},
        **({"recommendedTherapies": [{"identifier": f"rdt-{i}-{k}", "type": rnd.choice(["causal", "symptomatic", "symptomatic"]),
                                      "strategy": rnd.choice(["systemicMedication", "targetedMedication", "nutrition", "other"])}
                                     for k in range(rnd.choice([1, 1, 2]))]} if therapy else {}),
        **({"recommendedStudies": [{"identifier": f"rds-{i}", "register": rnd.choice(["NCT", "DRKS", "other"]), "name": "Synthetische Studie",
                                    "id": f"SYN{i:05d}", **({"variants": [f"rdv-{i}-0"]} if molecular and rnd.random() < 0.6 else {})}]}
           if study else {}),
    } if closed else None
    consents = [{"schemaVersion": rnd.choice(["2025.0.3", "2025.0.4", "2026.0.0"]), "presentationDate": iso(consent_date),
                 "scope": broad_consent(consent_date, "permit" if rnd.random() < 0.95 else "deny")}] if rnd.random() < 0.75 else (
        [{"presentationDate": iso(consent_date), "noScopeJustification": "patient refuses to sign consent"}] if rnd.random() < 0.3 else [])

    def content(kind, submitted, follow_ups=None, **diagnosis):
        return {
            "metaData": {
                "submission": {"date": iso(submitted), "type": kind, "submitterId": f"SYN-{le}", "clinicalDataNodeId": "SYN-KDK",
                               "genomicDataCenterId": "SYN-GRZ", "diseaseType": "rare"},
                "coverageType": rnd.choices(["GKV", "PKV", "SEL"], [88, 10, 2])[0],
                "mvConsent": {"presentationDate": iso(consent_date), "version": "2025.0.1",
                              "scope": [{"date": iso(consent_date), "domain": "mvSequencing", "type": "permit"}]},
                "researchConsents": consents, "tanC": f"{le}-rd{i:05d}-{kind}-{iso(submitted)}",
                "gender": rnd.choice(["male", "female"]), "birthDate": f"{birth.year}-{birth.month:02d}", "addressAGS": "",
                "decisionToInclude": True, "molecularBoardDecisionDate": iso(gfk1),
            },
            "case": {
                "diagnosisRd": {
                    "phenotypes": [{"code": f"HP:{rnd.randint(1, 9999):07d}", "system": HPO, "version": "2025"} for _ in range(rnd.randint(1, 6))],
                    "symptomOnsetDate": "1800-01" if rnd.random() < 0.2 else f"{rnd.randint(birth.year, initial_date.year - 1)}-{rnd.randint(1, 12):02d}",
                    "molecularBoardDecisionDate": iso(gfk1), "diagnosticExtent": rnd.choices(["singleGenome", "duoGenome", "trioGenome"], [40, 10, 50])[0],
                    "libraryType": rnd.choices(["wgs", "wgs_lr", "wes"], [90, 8, 2])[0], "diagnosticAssessment": assessment,
                    "diagnoses": diagnoses, **({"noMatchingCodeExists": True} if len(diagnoses) == 1 and rnd.random() < 0.6 else {}),
                    **({"diagnosisGmfcs": rnd.choice(["I", "II", "III", "IV", "V"])} if rnd.random() < 0.25 else {}), **diagnosis},
                **({"priorRds": [{"genomicTestType": rnd.choice(["exome", "panel", "single", "array", "karyotyping", "none"]),
                                  "genomicStudyType": "single", "diagnosticDate": iso(gfk1 - timedelta(days=rnd.randint(60, 2000))),
                                  "diagnosticResult": rnd.choice(["noPathogenicVariantDetected", "unclearVariantInGeneticDisease", "other"]),
                                  "hospitalizationPeriods": "unknown", "hospitalizationDuration": "unknown",
                                  "zseContactDate": f"{gfk1.year - 1}-{rnd.randint(1, 12):02d}"}]} if rnd.random() < 0.7 else {}),
            },
            **({"molecular": molecular} if molecular else {}), **({"plan": plan} if plan else {}),
            **({"followUp": {"followUpRds": follow_ups}} if follow_ups else {}),
        }

    submissions = [("initial", initial_date, content("initial", initial_date))]
    if rnd.random() < 0.08:
        d = initial_date + timedelta(days=rnd.randint(5, 60))
        submissions.append(("correction", d, content("correction", d, diagnosticExtent="trioGenome")))
    follow_ups = []
    for k in range(rnd.choices([0, 1, 2], [70, 22, 8])[0] if closed else 0):
        fu_date = gfk2 + timedelta(days=365 * (k + 1) + rnd.randint(-30, 60))
        deceased = rnd.random() < 0.03
        follow_ups.append({"followUpDate": iso(fu_date), "diagnosisEstablished": solved, "vitalStatus": "deceased" if deceased else "living",
                           **({"deathDate": f"{fu_date.year}-{fu_date.month:02d}"} if deceased and rnd.random() < 0.8 else {}),
                           "phenotypes": [{"code": f"HP:{rnd.randint(1, 9999):07d}", "system": HPO,
                                           "change": rnd.choice(["newlyAdded", "improved", "degraded", "unchanged"])}
                                          for _ in range(rnd.randint(0, 3))]})
        d = fu_date + timedelta(days=rnd.randint(3, 40))
        submissions.append(("followup", d, content("followup", d, list(follow_ups))))
    return submissions


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    parser.add_argument("--output", default="synthetic-export.json")
    parser.add_argument("--cases", type=int, default=1500)
    parser.add_argument("--rd-cases", type=int, default=0, help="rare disease cases (useCase RD) in the same export (default: none)")
    parser.add_argument("--les", type=int, default=6)
    parser.add_argument("--start", default="2025-09", help="first month of initial submissions (YYYY-MM)")
    parser.add_argument("--months", type=int, default=14)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args(argv)

    rnd = random.Random(args.seed)
    first = date.fromisoformat(args.start + "-01")
    end = add_months(first, args.months)          # the export date: nothing submitted after it
    les = [f"LE-{chr(ord('A') + k)}" for k in range(args.les)]
    weights = [rnd.uniform(0.5, 2.0) for _ in les]

    def row(le, patient, episode, tan, submitted, content, use_case="MTB"):
        return {"site": le, "useCase": use_case, "patient": patient, "episodeOfCare": episode, "tan": tan,
                "submittedAt": datetime.combine(submitted, datetime.min.time()).isoformat() + "Z",
                "content": content, "reasonResearchConsentMissing": None}

    rows, failures = [], []
    for i in range(args.cases):
        le = rnd.choices(les, weights)[0]
        # a ramp-up: more cases in later months
        initial = first + timedelta(days=int((end - first).days * rnd.random() ** 0.8))
        state = random.Random(rnd.random())
        submissions = make_case(state, i, le, initial)
        patient, episode = f"p{i:05d}", f"e{i:05d}-1"
        reason = None
        for kind, submitted, content in submissions:
            if submitted >= end:
                continue
            r = row(le, patient, episode, content["metaData"]["tanC"], submitted, content)
            if not content["metaData"]["researchConsents"]:
                reason = reason or state.choices(["patient-refusal", "consent-not-returned", "patient-inability", None],
                                                 [45, 30, 10, 15])[0]
                r["reasonResearchConsentMissing"] = reason
            if rnd.random() < 0.004:      # deliberate error: the export couldn't convert it
                failures.append({k: r[k] for k in ("site", "useCase", "patient", "episodeOfCare", "tan", "submittedAt")}
                                | {"error": "conversion failed: synthetic error"})
                continue
            rows.append(r)
        if rnd.random() < 0.01:          # a test submission
            content = json.loads(json.dumps(submissions[0][2]))
            content["metaData"]["submission"]["type"] = "test"
            rows.append(row(le, f"t{i:05d}", "test", f"test-{i}", initial, content))
    # deliberate error: an episode without initial submission
    orphan = [r for r in rows if r["content"]["metaData"]["submission"]["type"] == "initial"][:3]
    rows = [r for r in rows if r not in orphan]

    rd = random.Random(args.seed + 1)       # its own stream: the oncology cases don't depend on --rd-cases
    for i in range(args.rd_cases):
        le = rd.choices(les, weights)[0]
        initial = first + timedelta(days=int((end - first).days * rd.random() ** 0.8))
        for kind, submitted, content in make_rd_case(random.Random(rd.random()), i, le, initial):
            if submitted < end:
                rows.append(row(le, f"r{i:05d}", f"r{i:05d}-1", content["metaData"]["tanC"], submitted, content, "RD"))

    export = {
        "statistic": "export-datenkranz",
        "notes": ["Synthetische Daten aus make_synthetic.py, keine echten Fälle."],
        "tables": [
            {"name": "datenkranz", "columns": ["site", "useCase", "patient", "episodeOfCare", "tan", "submittedAt", "content",
                                               "reasonResearchConsentMissing"], "rows": rows},
            {"name": "failures", "columns": ["site", "useCase", "patient", "episodeOfCare", "tan", "submittedAt", "error"],
             "rows": failures},
        ],
    }
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(export, f, ensure_ascii=False)
    print(f"{len(rows)} submissions of {args.cases} oncology and {args.rd_cases} RD synthetic cases, {len(failures)} failures: "
          f"{args.output}")


if __name__ == "__main__":
    main()
