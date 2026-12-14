package de.dnpm.ccdn.evaluation

import java.nio.charset.StandardCharsets.UTF_8
import java.nio.file.Files
import java.time.{LocalDate, LocalDateTime, ZoneOffset}
import java.util.Date
import de.dnpm.ccdn.evaluation.collect.BackupFilter
import de.dnpm.ccdn.evaluation.model.Deletion
import de.dnpm.ccdn.evaluation.quarterreport.{BackedUpTan, DeletionNotice, MongoQuarterReportSource, Quarter, QuarterReport, QuarterReportSource, QuarterReportWriter}
import de.dnpm.dip.model.{HealthInsurance, NGSReport}
import de.dnpm.dip.service.mvh.{BroadConsent, Consent, Submission, UseCase}
import de.dnpm.dip.service.mvh.Submission.Report
import org.bson.Document
import org.bson.types.ObjectId
import org.scalatest.EitherValues
import org.scalatest.flatspec.AnyFlatSpec
import org.scalatest.matchers.should.Matchers
import play.api.libs.json.{JsString, Json}


class QuarterReportTests extends AnyFlatSpec with Matchers with EitherValues
{
  import Fixtures.report
  import QuarterReport.{Kind, NA}

  private val q3 = Quarter(2026, 3)
  private val inQ3 = LocalDateTime.of(2026, 8, 1, 10, 0)

  private val ids =
    QuarterReport.Ids(
      Map(UseCase.MTB -> "KDKTUE005", UseCase.RD -> "KDKTUE002").get,
      Map("UKT" -> "260840108", "UKFR" -> "260832299").get
    )

  private def deletion(tan: String, site: String = "UKT", useCase: UseCase.Value = UseCase.MTB,
                       kind: Deletion.Kind.Value = Deletion.Kind.Event, at: LocalDateTime = inQ3) =
    DeletionNotice(site, useCase, tan, kind, at)

  private def table(result: QuarterReport.Result, kind: Kind.Value, useCase: UseCase.Value): QuarterReport.Table =
    result.tables.find(t => t.kind == kind && t.useCase == useCase).get

  /** The rows as maps of column to value */
  private def records(t: QuarterReport.Table): Seq[Map[String, String]] =
    t.rows.map(t.columns.zip(_).toMap)


  "Quarter" should "have its bounds, parse and know the last completed quarter" in {
    q3.start shouldBe LocalDateTime.of(2026, 7, 1, 0, 0)
    q3.end shouldBe LocalDateTime.of(2026, 10, 1, 0, 0)
    q3.contains(LocalDateTime.of(2026, 9, 30, 23, 59, 59)) shouldBe true
    q3.contains(q3.end) shouldBe false
    Quarter.parse("2026-Q3").value shouldBe q3
    Quarter.parse("2026-q3").value shouldBe q3
    Quarter.parse("2026-Q5").left.value should include ("expected e.g. 2026-Q3")
    Quarter.lastCompleted(LocalDate.of(2026, 12, 8)) shouldBe q3
    Quarter.lastCompleted(LocalDate.of(2027, 2, 1)) shouldBe Quarter(2026, 4)
    q3.toString shouldBe "2026-Q3"
  }


  "The source" should "read a report as the central-data-node stores it in quarter-reports" in {
    val r = report("t1", createdAt = LocalDateTime.of(2026, 8, 1, 10, 30, 15))
    val doc = Document.parse(Json.stringify(Json.toJsObject(r) + ("status" -> JsString("confirmed"))))
    doc.put("createdAt", Date.from(r.createdAt.toInstant(ZoneOffset.UTC)))
    doc.append("year", 2026).append("quarter", 3).append("_id", new ObjectId)

    MongoQuarterReportSource.toReport(doc).value shouldBe r.copy(status = Report.Status.Submitted)
  }

  it should "tell why a quarter report can't be read" in {
    MongoQuarterReportSource.toReport(new Document("id", "t1")).left.value shouldBe "no createdAt date"
    MongoQuarterReportSource.toReport(new Document("id", "t1").append("createdAt", new Date)).left.value should include ("invalid report")
  }

  it should "read deletion documents by their plain fields only" in {
    val doc =
      new Document("tan", "t1").append("site", "UKT").append("usecase", "RD").append("type", "manual-deletion")
        .append("submittedAt", "2026-08-01T10:00:00").append("content", "comment")
    MongoQuarterReportSource.toDeletion(doc).value shouldBe deletion("t1", useCase = UseCase.RD, kind = Deletion.Kind.Manual)
    MongoQuarterReportSource.toDeletion(doc.append("type", "report")).left.value shouldBe "no deletion type"
  }


  "The overview (Anlage 1)" should "count per site the tests, submissions, family levels, revocations and deletions" in {
    val revokedResearch = Map(Consent.Category.ModelProject -> false, Consent.Category.Research -> true)
    val reports = Seq(
      report("t1", createdAt = inQ3, submissionType = Submission.Type.Test),
      report("t2", createdAt = inQ3).copy(diagnosticExtent = Some(Submission.DiagnosticExtent.SingleGenome)),
      report("t3", createdAt = inQ3, patient = "p2").copy(diagnosticExtent = Some(Submission.DiagnosticExtent.TrioGenome)),
      report("t4", createdAt = inQ3, submissionType = Submission.Type.FollowUp).copy(consentRevocation = Some(revokedResearch)),
      report("t5", createdAt = inQ3, site = "UKFR", useCase = UseCase.RD).copy(diagnosticExtent = Some(Submission.DiagnosticExtent.DuoGenome))
    )
    val deletions = Seq(
      deletion("d1"),
      // deleted by its DIP node and manually: once
      deletion("d2", at = inQ3.plusDays(1)),
      deletion("d2", kind = Deletion.Kind.Manual),
      deletion("d3", site = "UKFR", useCase = UseCase.RD)
    )
    val result = QuarterReport.tables(q3, UseCase.values, reports, deletions, Set.empty, ids)

    records(table(result, Kind.Overview, UseCase.MTB)) shouldBe Seq(
      Map(
        "clinicalDataNodeId" -> "KDKTUE005", "quarter" -> "3", "year" -> "2026", "submitterId" -> "260840108",
        "number_of_end-to-end_tests" -> "1", "number_of_passed_end-to-end_tests" -> "1",
        "number_of_submissions_total" -> "4", "number_of_submissions_single" -> "1",
        "number_of_submissions_duo" -> "0", "number_of_submissions_trio" -> "1",
        "number_of_failed_qcs" -> NA,
        "number_of_mv_consent_revocations_index" -> "0", "number_of_research_consent_revocations_index" -> "1",
        "number_of_mv_consent_revocations_not_index" -> NA, "number_of_research_consent_revocations_not_index" -> NA,
        "number_of_deletions" -> "2"
      )
    )
    table(result, Kind.Overview, UseCase.RD).rows shouldBe Seq(
      Seq("KDKTUE002", "3", "2026", "260832299", "0", "0", "1", "0", "1", "0", NA, "0", "0", NA, NA, "1")
    )
    table(result, Kind.Overview, UseCase.MTB).columns shouldBe QuarterReport.OverviewColumns
  }

  it should "give a row of zeros to a site without submissions in the quarter, and NA for an unknown submitterId" in {
    val result =
      QuarterReport.tables(q3, Set(UseCase.MTB), Seq(report("t1", site = "UKX", createdAt = inQ3)), Seq.empty, Set("UKT" -> UseCase.MTB, "UKT" -> UseCase.RD), ids)

    table(result, Kind.Overview, UseCase.MTB).rows.map(_.take(7)) shouldBe Seq(
      Seq("KDKTUE005", "3", "2026", "260840108", "0", "0", "0"),
      Seq("KDKTUE005", "3", "2026", NA, "0", "0", "1")
    )
    result.tables.map(_.useCase).toSet shouldBe Set(UseCase.MTB)
    result.notes.last should include ("No submitterId configured for the sites UKX")
  }


  "The datasets (Anlage 2)" should "have one row per submission with the values of the schema" in {
    val reports = Seq(
      report("t2", createdAt = inQ3.plusHours(1)).copy(
        sequencingType               = Some(NGSReport.Type.GenomeLongRead),
        sequenceTypes                = Some(Set(Submission.SequenceType.RNA, Submission.SequenceType.DNA)),
        healthInsuranceType          = HealthInsurance.Type.PKV,
        consentStatus                = Some(Map(Consent.Category.ModelProject -> true, Consent.Category.Research -> false)),
        reasonResearchConsentMissing = Some(BroadConsent.ReasonMissing.PatientRefusal)
      ),
      report("t1", createdAt = inQ3, submissionType = Submission.Type.Test).copy(
        sequencingType = Some(NGSReport.Type.Exome),
        consentStatus  = Some(Map(Consent.Category.ModelProject -> true, Consent.Category.Research -> true))
      ),
      // of an older DIP node version
      report("t3", createdAt = inQ3, site = "UKFR", useCase = UseCase.RD).copy(consentStatus = None)
    )
    val result = QuarterReport.tables(q3, UseCase.values, reports, Seq.empty, Set.empty, ids)

    table(result, Kind.Datasets, UseCase.MTB).rows shouldBe Seq(
      Seq("KDKTUE005", "3", "2026", "260840108", "test", "GKV", "oncological", NA, "wes", "yes", "yes", "yes", NA),
      Seq("KDKTUE005", "3", "2026", "260840108", "initial", "PKV", "oncological", "DNA;RNA", "wgs_lr", "yes", "yes", "no",
        "patient refuses to sign consent")
    )
    table(result, Kind.Datasets, UseCase.RD).rows shouldBe Seq(
      Seq("KDKTUE002", "3", "2026", "260832299", "initial", "GKV", "rare", NA, "none", "yes", NA, NA, NA)
    )
  }


  "The deletions" should "be listed once per TAN, at the first deletion" in {
    val result =
      QuarterReport.tables(q3, Set(UseCase.MTB), Seq.empty,
        Seq(deletion("d2", at = inQ3.plusDays(1)), deletion("d2", kind = Deletion.Kind.Manual), deletion("d1", at = inQ3.plusDays(2))), Set.empty, ids)

    table(result, Kind.Deletions, UseCase.MTB).rows shouldBe Seq(
      Seq("KDKTUE005", "3", "2026", "260840108", "UKT", "d2", inQ3.toString, "event;manual"),
      Seq("KDKTUE005", "3", "2026", "260840108", "UKT", "d1", inQ3.plusDays(2).toString, "event")
    )
  }


  private final class InMemorySource(
    reports: Seq[Either[String, Report]],
    deletions: Seq[Either[String, DeletionNotice]],
    backedUp: Seq[BackedUpTan]
  ) extends QuarterReportSource
  {
    private def inScope(site: String, useCase: UseCase.Value, filter: BackupFilter) =
      filter.useCases.contains(useCase) && (filter.sites.isEmpty || filter.sites.contains(site))

    override def reports(quarter: Quarter, filter: BackupFilter) =
      reports.filter(_.forall(r => quarter.contains(r.createdAt) && inScope(r.site.code.value, r.useCase, filter))).iterator
    override def sitesWithReports(filter: BackupFilter) =
      reports.collect { case Right(r) if inScope(r.site.code.value, r.useCase, filter) => r.site.code.value -> r.useCase }.toSet
    override def deletions(quarter: Quarter, filter: BackupFilter) =
      deletions.filter(_.forall(d => quarter.contains(d.at) && inScope(d.site, d.useCase, filter))).iterator
    override def backedUpReports(quarter: Quarter, filter: BackupFilter) =
      backedUp.filter(t => inScope(t.site, t.useCase, filter)).iterator
    override def close(): Unit = ()
  }

  "Compiling" should "read the quarter of the filter's sites and use cases, counting unreadable documents and reports in progress" in {
    val source =
      new InMemorySource(
        Seq(
          Right(report("t1", createdAt = inQ3)),
          // earlier quarter: still a participating site
          Right(report("t0", createdAt = LocalDateTime.of(2026, 5, 1, 0, 0), site = "UKFR")),
          Right(report("t9", createdAt = inQ3, site = "UKFR", useCase = UseCase.RD)),
          Left("quarter report x: invalid report")
        ),
        Seq(Right(deletion("d1")), Left("deletion document y: no tan")),
        Seq(BackedUpTan("UKT", UseCase.MTB, "t1"), BackedUpTan("UKT", UseCase.MTB, "t2"))
      )
    val result = QuarterReport.compile(source, q3, BackupFilter(useCases = Set(UseCase.MTB)), ids)

    result.problems shouldBe 2
    result.tables.map(_.useCase).toSet shouldBe Set(UseCase.MTB)
    table(result, Kind.Overview, UseCase.MTB).rows.map(r => (r(3), r(6), r(15))) shouldBe Seq(("260832299", "0", "0"), ("260840108", "1", "1"))
    table(result, Kind.Datasets, UseCase.MTB).rows.size shouldBe 1
    result.notes.exists(_.startsWith("1 submissions of the quarter with Model Project consent are still being processed")) shouldBe true
    result.notes.last shouldBe "2 documents couldn't be read and were left out, see the log."
  }


  "The writer" should "write tab-separated files named as for the BfArM, and the notes" in {
    val dir = Files.createTempDirectory("quarter-report")
    val result = QuarterReport.tables(q3, Set(UseCase.MTB), Seq(report("t1", createdAt = inQ3)), Seq(deletion("d1")), Set.empty, ids)
    val files  = QuarterReportWriter.write(result, dir)

    files.map(f => dir.relativize(f).toString) shouldBe Seq(
      "Q3_2026/1-Gesamtübersicht_KDKTUE005_3_2026.csv",
      "Q3_2026/2-Datensätze_KDKTUE005_3_2026.csv",
      "Q3_2026/Löschungen_KDKTUE005_3_2026.csv",
      "Q3_2026/Hinweise_Q3_2026.txt"
    )
    Files.readString(files(1), UTF_8) shouldBe
      QuarterReport.DatasetColumns.mkString("", "\t", "\n") +
      "KDKTUE005\t3\t2026\t260840108\tinitial\tGKV\toncological\tNA\tnone\tyes\tyes\tno\tNA\n"
    Files.readString(files(3), UTF_8) should startWith ("- Quarter 2026-Q3")
  }

  "The IDs" should "come from the config of the BfArM mappings" in {
    val defaults = QuarterReport.Ids.fromConfig.value
    defaults.dataNodeId(UseCase.MTB) shouldBe Some("KDKTUE005")
    defaults.dataNodeId(UseCase.RD) shouldBe Some("KDKTUE002")
    defaults.submitterId("UKT") shouldBe Some("260840108")
    defaults.submitterId("nowhere") shouldBe None
  }
}
