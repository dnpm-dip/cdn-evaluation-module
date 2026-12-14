package de.dnpm.ccdn.evaluation.quarterreport

import scala.util.Try
import de.dnpm.bfarm.model.base.{Config, LibraryType, Metadata}
import de.dnpm.ccdn.evaluation.collect.BackupFilter
import de.dnpm.dip.coding.Code
import de.dnpm.dip.model.{NGSReport, Site}
import de.dnpm.dip.service.mvh.{BroadConsent, Consent, Submission, UseCase}
import de.dnpm.dip.service.mvh.Submission.Report
import de.dnpm.dip.util.Logging


/**
 * The appendices of the quarter report of a clinical data node (KDK) to the BfArM, as specified in
 * "Handreichung zu Quartalsberichten der Datenknoten im genomDE-Modellvorhaben" (version 01,
 * 24.09.2025), from the data in the central-data-node's database (see [[QuarterReportSource]]):
 *  - Anlage 1 "Gesamtübersicht": one row per site (Leistungserbringer),
 *  - Anlage 2 "Datensätze": one row per submission,
 * one file each per use case, i.e. per clinical data node ID. Anlage 3 concerns the genomic data
 * centers only. Additionally, the deletions in the quarter are listed per use case, for the data
 * node itself (they contain TANs, and are no part of the delivery).
 *
 * Replaces docs/create-quarter-report.sh, which compiled appendices 1 and 2 from the MVH reports and
 * submission reports of the DIP nodes; columns and values are the same, except that the values
 * not available to it are now given, and "NA" is written as the Handreichung spells it.
 */
object QuarterReport extends Logging
{
  /** Value not available, as the Handreichung spells it */
  val NA = "NA"

  object Kind extends Enumeration
  {
    val Overview: Value  = Value("1-Gesamtübersicht")
    val Datasets: Value  = Value("2-Datensätze")
    val Deletions: Value = Value("Löschungen")
  }

  /**
   * @param dataNodeId the clinical data node ID of the use case, NA if not configured
   * @param rows       each with one value per column
   */
  final case class Table(
    kind: Kind.Value,
    useCase: UseCase.Value,
    dataNodeId: String,
    columns: Seq[String],
    rows: Seq[Seq[String]]
  )
  {
    rows.foreach(row => require(row.size == columns.size, s"Table $kind of $useCase: each row needs ${columns.size} values"))
  }

  /**
   * @param tables   per use case: overview, datasets, deletions
   * @param notes    remarks needed for the text of the report and to interpret the tables
   * @param problems number of documents that couldn't be read and were left out
   */
  final case class Result(
    quarter: Quarter,
    tables: Seq[Table],
    notes: Seq[String],
    problems: Int
  )


  /**
   * The IDs the BfArM knows the data nodes and sites by, as for the Datenkranz export: from the
   * config of the BfArM mappings (file in CCDN_BFARM_MAPPINGS_CONFIG_FILE, else its defaults)
   */
  final case class Ids(
    dataNodeId: UseCase.Value => Option[String],
    submitterId: String => Option[String]
  )

  object Ids
  {
    def of(config: Config): Ids =
      Ids(
        useCase => config.dataNodeIds.get(useCase).map(_.value),
        site    => config.sites.get(Code[Site](site)).map(_.submitterId.value)
      )

    /** Loading fails with an exception if the configured file can't be read */
    def fromConfig: Either[String, Ids] =
      Try(of(Config.instance)).toEither.left.map(e => s"Couldn't load the config of the BfArM mappings: ${e.getMessage}")
  }


  val OverviewColumns: Seq[String] =
    Seq(
      "clinicalDataNodeId", "quarter", "year", "submitterId",
      "number_of_end-to-end_tests", "number_of_passed_end-to-end_tests",
      "number_of_submissions_total", "number_of_submissions_single", "number_of_submissions_duo", "number_of_submissions_trio",
      "number_of_failed_qcs",
      "number_of_mv_consent_revocations_index", "number_of_research_consent_revocations_index",
      "number_of_mv_consent_revocations_not_index", "number_of_research_consent_revocations_not_index",
      "number_of_deletions"
    )

  val DatasetColumns: Seq[String] =
    Seq(
      "clinicalDataNodeId", "quarter", "year", "submitterId",
      "submissionType", "coverageType", "diseaseType", "sequenceType", "libraryType",
      "data_quality_check_passed", "has_mv_consent", "has_research_consent",
      "researchConsent.noScopeJustification"
    )

  val DeletionColumns: Seq[String] =
    Seq("clinicalDataNodeId", "quarter", "year", "submitterId", "site", "tan", "deletedAt", "kind")


  private def diseaseType(useCase: UseCase.Value): String =
    useCase match {
      case UseCase.MTB => Metadata.DiseaseType.Oncological.toString
      case _           => Metadata.DiseaseType.Rare.toString
    }

  /**
   * The sequencing type of the report as BfArM libraryType, as the shell script mapped it (the
   * mapping of the Datenkranz export is not accessible): other types (array, karyotyping, ...) are none
   */
  private val libraryTypes: Map[NGSReport.Type.Value, LibraryType.Value] =
    Map(
      NGSReport.Type.Panel           -> LibraryType.Panel,
      NGSReport.Type.Exome           -> LibraryType.WES,
      NGSReport.Type.GenomeShortRead -> LibraryType.WGS,
      NGSReport.Type.GenomeLongRead  -> LibraryType.WGSLr
    )

  private def libraryType(report: Report): String =
    report.sequencingType.flatMap(libraryTypes.get).getOrElse(LibraryType.None).toString

  /** E.g. "DNA;RNA", as the Handreichung lists several values */
  private def sequenceTypes(report: Report): String =
    report.sequenceTypes.filter(_.nonEmpty).fold(NA)(_.toSeq.sortBy(_.id).mkString(";"))

  private def yesNo(b: Boolean): String =
    if (b) "yes" else "no"

  /** Whether the submission has the consent, NA for reports of DIP node versions without consent status */
  private def hasConsent(report: Report, category: Consent.Category.Value): String =
    report.consentStatus.fold(NA)(status => yesNo(status.getOrElse(category, false)))

  private def revoked(report: Report, category: Consent.Category.Value): Boolean =
    report.consentRevocation.exists(_.getOrElse(category, false))

  private val noScopeJustifications: Map[BroadConsent.ReasonMissing.Value, Metadata.ResearchConsent.NoScopeJustification.Value] = {
    import BroadConsent.ReasonMissing._
    import Metadata.ResearchConsent.NoScopeJustification
    Map(
      PatientInability     -> NoScopeJustification.PatientUnable,
      PatientRefusal       -> NoScopeJustification.PatientRefuses,
      NonReturnedConsent   -> NoScopeJustification.NotReturned,
      OtherPatientReason   -> NoScopeJustification.OtherPatientReason,
      TechnicalIssues      -> NoScopeJustification.TechnicalReason,
      OrganizationalIssues -> NoScopeJustification.OrganizationalIssues
    )
  }

  /** The reason a research consent is missing, as researchConsent[].noScopeJustification of the schema */
  private def noScopeJustification(report: Report): String =
    report.reasonResearchConsentMissing.fold(NA)(reason => noScopeJustifications.get(reason).fold(reason.toString)(_.toString))


  /**
   * Reads the data of the quarter from the source and compiles the appendices
   *
   * @param filter its sites and use cases are applied, its time frame isn't (the quarter is)
   */
  def compile(source: QuarterReportSource, quarter: Quarter, filter: BackupFilter, ids: Ids): Result = {
    var problems = 0
    def readable[T](read: Iterator[Either[String, T]]): Seq[T] =
      read.flatMap(_.left.map { problem =>
        problems += 1
        log.error(s"Leaving out $problem")
      }.toOption).toSeq

    val reports   = readable(source.reports(quarter, filter))
    val deletions = readable(source.deletions(quarter, filter))

    // backed up reports of the quarter not yet in "quarter-reports": still being processed at the
    // central-data-node, i.e. not yet confirmed to their DIP node
    val reported   = reports.map(r => BackedUpTan(r.site.code.value, r.useCase, r.id.value)).toSet
    val inProgress = source.backedUpReports(quarter, filter).filterNot(reported).toSeq
    if (inProgress.nonEmpty)
      log.warn(
        s"${inProgress.size} backed up reports of $quarter aren't yet in the quarter reports, since they are still being processed: " +
        inProgress.groupBy(t => s"${t.site}/${t.useCase}").toSeq.sortBy(_._1).map { case (k, ts) => s"$k: ${ts.size}" }.mkString(", ")
      )

    val result = tables(quarter, filter.useCases, reports, deletions, source.sitesWithReports(filter), ids)
    result.copy(
      problems = problems,
      notes = result.notes ++
        Option.when(inProgress.nonEmpty)(
          s"${inProgress.size} submissions of the quarter with Model Project consent are still being processed at the central-data-node " +
          "(backed up, but not yet confirmed to their DIP node), so they aren't contained yet; " +
          "the same may apply to submissions without that consent, which aren't backed up. Rerun the report once they are processed."
        ) ++
        Option.when(problems > 0)(s"$problems documents couldn't be read and were left out, see the log.")
    )
  }


  /**
   * The appendices from the reports created in the quarter and the deletions in the quarter
   *
   * @param participating sites and use cases to give a row in the overview, also without submissions
   *                      in the quarter
   */
  def tables(
    quarter: Quarter,
    useCases: Set[UseCase.Value],
    reports: Seq[Report],
    deletions: Seq[DeletionNotice],
    participating: Set[(String, UseCase.Value)],
    ids: Ids
  ): Result = {
    val q = quarter.number.toString
    val y = quarter.year.toString

    // a TAN may have been deleted by both a deletion event and manually: counted once, at the first
    val deletedTans =
      deletions.groupBy(d => (d.site, d.useCase, d.tan)).values
        .map(ds => ds.minBy(_.at) -> ds.map(_.kind.toString).distinct.sorted.mkString(";"))
        .toSeq

    var unknownSites = Set.empty[String]
    def submitterId(site: String): String =
      ids.submitterId(site).getOrElse {
        unknownSites += site
        NA
      }

    val perUseCase =
      useCases.toSeq.sortBy(_.id).flatMap { useCase =>
        val kdk         = ids.dataNodeId(useCase).getOrElse(NA)
        val ucReports   = reports.filter(_.useCase == useCase)
        val ucDeletions = deletedTans.filter(_._1.useCase == useCase)
        val sites =
          (participating.collect { case (site, `useCase`) => site } ++ ucReports.map(_.site.code.value) ++ ucDeletions.map(_._1.site))
            .toSeq.sorted

        val overview =
          sites.map { site =>
            val rs    = ucReports.filter(_.site.code.value == site)
            val tests = rs.count(_.`type` == Submission.Type.Test)
            def extent(e: Submission.DiagnosticExtent.Value) = rs.count(_.diagnosticExtent.contains(e)).toString
            Seq(
              kdk, q, y, submitterId(site),
              // only the end-to-end tests that pass the DIP node's validation reach the KDK
              tests.toString, tests.toString,
              rs.size.toString,
              extent(Submission.DiagnosticExtent.SingleGenome),
              extent(Submission.DiagnosticExtent.DuoGenome),
              extent(Submission.DiagnosticExtent.TrioGenome),
              NA,
              rs.count(revoked(_, Consent.Category.ModelProject)).toString,
              rs.count(revoked(_, Consent.Category.Research)).toString,
              NA, NA,
              ucDeletions.count(_._1.site == site).toString
            )
          }

        val datasets =
          ucReports.sortBy(r => (r.site.code.value, r.createdAt, r.id.value)).map { r =>
            Seq(
              kdk, q, y, submitterId(r.site.code.value),
              r.`type`.toString,
              r.healthInsuranceType.toString,
              diseaseType(useCase),
              sequenceTypes(r),
              libraryType(r),
              // submissions failing the validation are rejected by the DIP node, so never reported
              "yes",
              hasConsent(r, Consent.Category.ModelProject),
              hasConsent(r, Consent.Category.Research),
              noScopeJustification(r)
            )
          }

        val deleted =
          ucDeletions.sortBy { case (d, _) => (d.site, d.at, d.tan) }.map { case (d, kinds) =>
            Seq(kdk, q, y, submitterId(d.site), d.site, d.tan, d.at.toString, kinds)
          }

        Seq(
          Table(Kind.Overview, useCase, kdk, OverviewColumns, overview),
          Table(Kind.Datasets, useCase, kdk, DatasetColumns, datasets),
          Table(Kind.Deletions, useCase, kdk, DeletionColumns, deleted)
        )
      }

    val missingNodeIds = useCases.filter(ids.dataNodeId(_).isEmpty)

    Result(
      quarter,
      perUseCase,
      Seq(
        s"Quarter $quarter: submissions by the creation time of their report (Prüfbericht), from ${quarter.start} until before ${quarter.end}, " +
          s"read from the reports the central-data-node keeps for the quarter report; ${reports.size} submissions, " +
          s"${deletedTans.size} deletions.",
        "Test submissions are contained, with submissionType \"test\". As end-to-end tests count the test submissions; " +
          "only those that pass the validation of the DIP node reach the data node, so all of them count as passed.",
        "number_of_failed_qcs is NA and data_quality_check_passed always \"yes\": submissions failing the validation " +
          "are rejected by the DIP node on upload and never reach the data node, so none are known to it. " +
          "As the Handreichung requires for NA, name the most frequent problems in the last text field of the report.",
        "The revocations count the submissions that revoke a consent given in the patient's previous submission " +
          "(not counting tests), as the DIP node determines it; reports without that information (sent by older DIP node versions) " +
          "count as no revocation. The *_not_index columns are NA, since the clinical data only concern the index patient.",
        "has_mv_consent and has_research_consent are NA for reports without consent status (sent by older DIP node versions).",
        "number_of_deletions counts the submissions deleted in the quarter (each TAN once, by a deletion event of the DIP node " +
          "or manually at the central-data-node), whenever they were submitted. A deleted submission is no longer contained " +
          "in the counts and in Anlage 2, even if submitted in the quarter. The deletions are listed in the files " +
          "Löschungen_*: these contain TANs, are for the data node only and no part of the delivery."
      ) ++
        Option.when(unknownSites.nonEmpty)(
          s"No submitterId configured for the sites ${unknownSites.toSeq.sorted.mkString(", ")} (NA in their rows): " +
            "add them to the config of the BfArM mappings (CCDN_BFARM_MAPPINGS_CONFIG_FILE)."
        ) ++
        Option.when(missingNodeIds.nonEmpty)(
          s"No clinicalDataNodeId configured for ${missingNodeIds.toSeq.sortBy(_.id).mkString(", ")} (NA in the files)."
        ),
      problems = 0
    )
  }
}
