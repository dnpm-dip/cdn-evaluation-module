package de.dnpm.ccdn.evaluation.quarterreport

import java.time.{LocalDateTime, ZoneOffset}
import java.util.Date
import scala.jdk.CollectionConverters._
import scala.util.Try
import com.mongodb.client.{MongoClient, MongoDatabase}
import com.mongodb.client.model.Filters
import de.dnpm.ccdn.evaluation.collect.{BackupFilter, DocumentType, MongoBackupSource}
import de.dnpm.ccdn.evaluation.model.{BackedUpReport, Deletion}
import de.dnpm.dip.service.mvh.UseCase
import de.dnpm.dip.service.mvh.Submission.Report
import org.bson.Document
import org.bson.conversions.Bson
import play.api.libs.json.{JsError, Json}


/**
 * A deletion of a submission and its report in the quarter, from the plain fields of a deletion
 * document of the "backup" collection: the deletion event of a DIP node, or the notice of a manual
 * deletion. Nothing else is known of the deleted submission, since its report is gone.
 */
final case class DeletionNotice(
  site: String,
  useCase: UseCase.Value,
  tan: String,
  kind: Deletion.Kind.Value,
  at: LocalDateTime
)


/** A report of the quarter in the "backup" collection, by its plain fields only */
final case class BackedUpTan(site: String, useCase: UseCase.Value, tan: String)


/**
 * The data of the quarter report in the central-data-node's database. None of it is encrypted, so
 * no key is needed:
 *  - the reports (Prüfberichte) of the collection "quarter-reports", which the central-data-node
 *    keeps of every submission once it is confirmed to its DIP node, with or without Model Project
 *    consent, and removes on deletion like the backups,
 *  - the deletion events and manual deletion notices of the "backup" collection, of which only
 *    their plain fields are read,
 *  - the TANs of the backed up reports, to tell reports still being processed.
 *
 * Only the filter's sites and use cases are read, its time frame is not applied. The iterators are
 * only valid until the source is closed.
 */
trait QuarterReportSource extends AutoCloseable
{
  /** The reports created in the quarter, or why a document can't be read */
  def reports(quarter: Quarter, filter: BackupFilter): Iterator[Either[String, Report]]

  /** Sites and use cases with a report of any time, i.e. that take part in the use case */
  def sitesWithReports(filter: BackupFilter): Set[(String, UseCase.Value)]

  /** The deletions in the quarter, or why a document can't be read */
  def deletions(quarter: Quarter, filter: BackupFilter): Iterator[Either[String, DeletionNotice]]

  /** The backed up reports created in the quarter */
  def backedUpReports(quarter: Quarter, filter: BackupFilter): Iterator[BackedUpTan]
}


object MongoQuarterReportSource
{
  private[quarterreport] val QuarterReportCollection = "quarter-reports"

  /** Reports and deletion documents are small, unlike the submissions of the backup collection */
  private val BatchSize = 256

  def connect(uri: String): Either[String, MongoQuarterReportSource] =
    MongoBackupSource.open(uri).map { case (client, dbName) => new MongoQuarterReportSource(client, dbName) }

  /**
   * A document of "quarter-reports" as the report it was stored from: the central-data-node stores
   * the report's JSON with "createdAt" replaced by a "floating" UTC date (the German wall-clock time
   * taken as UTC), and adds "year" and "quarter", which are ignored here.
   */
  private[evaluation] def toReport(doc: Document): Either[String, Report] = {
    val createdAt =
      Option(doc.get("createdAt")).collect { case d: Date => LocalDateTime.ofInstant(d.toInstant, ZoneOffset.UTC) }
    createdAt.toRight("no createdAt date").flatMap { at =>
      val copy = new Document(doc)
      copy.remove("_id")
      copy.put("createdAt", BackupFilter.format(at))
      Try(Json.parse(copy.toJson)).toEither.left.map(e => s"unreadable document: ${e.getMessage}")
        .flatMap(json =>
          json.validate(BackedUpReport.reads).asEither.left.map(errs => s"invalid report: ${JsError.toJson(errs)}")
        )
    }
  }

  private[evaluation] def toDeletion(doc: Document): Either[String, DeletionNotice] =
    for {
      tan     <- Option(doc.getString("tan")).toRight("no tan")
      site    <- Option(doc.getString("site")).toRight("no site")
      useCase <- Option(doc.getString("usecase")).flatMap(uc => UseCase.values.find(_.toString == uc)).toRight("no or unknown usecase")
      kind    <- Option(doc.getString("type")).collect {
                   case t if t == DocumentType.Deletion.toString       => Deletion.Kind.Event
                   case t if t == DocumentType.ManualDeletion.toString => Deletion.Kind.Manual
                 }
                 .toRight("no deletion type")
      at      <- Option(doc.getString("submittedAt")).flatMap(s => Try(LocalDateTime.parse(s)).toOption).toRight("no or invalid submittedAt")
    } yield DeletionNotice(site, useCase, tan, kind, at)

  private def scope(filter: BackupFilter, siteField: String, useCaseField: String): Seq[Bson] =
    Seq(Filters.in(useCaseField, filter.useCases.map(_.toString).asJava)) ++
      Option.when(filter.sites.nonEmpty)(Filters.in(siteField, filter.sites.asJava))

  /** "submittedAt" is stored as ISO local date time, so the strings compare chronologically */
  private def submittedIn(quarter: Quarter): Seq[Bson] =
    Seq(
      Filters.gte("submittedAt", BackupFilter.format(quarter.start)),
      Filters.lt("submittedAt", BackupFilter.format(quarter.end))
    )
}


final class MongoQuarterReportSource private (
  client: MongoClient,
  dbName: String
) extends QuarterReportSource
{
  import MongoQuarterReportSource._

  private val db: MongoDatabase = client.getDatabase(dbName)

  private def find(collection: String, filters: Seq[Bson]): Iterator[Document] =
    db.getCollection(collection).find(Filters.and(filters: _*)).batchSize(BatchSize).iterator().asScala

  override def reports(quarter: Quarter, filter: BackupFilter): Iterator[Either[String, Report]] =
    if (filter.useCases.isEmpty) Iterator.empty
    else
      // served by the index over ("year", "quarter") the central-data-node ensures
      find(QuarterReportCollection,
        Seq(Filters.eq("year", quarter.year), Filters.eq("quarter", quarter.number)) ++ scope(filter, "site.code", "useCase")
      )
      .map(doc =>
        toReport(doc).left.map(problem => s"quarter report ${Option(doc.getString("id")).getOrElse(doc.get("_id"))}: $problem")
      )

  override def sitesWithReports(filter: BackupFilter): Set[(String, UseCase.Value)] =
    filter.useCases.flatMap { useCase =>
      val sites =
        db.getCollection(QuarterReportCollection)
          .distinct("site.code", Filters.and(scope(filter.copy(useCases = Set(useCase)), "site.code", "useCase"): _*), classOf[String])
          .asScala
      sites.map(_ -> useCase)
    }

  override def deletions(quarter: Quarter, filter: BackupFilter): Iterator[Either[String, DeletionNotice]] =
    if (filter.useCases.isEmpty) Iterator.empty
    else
      find(MongoBackupSource.BackupCollection,
        Seq(Filters.in("type", DocumentType.Deletion.toString, DocumentType.ManualDeletion.toString)) ++
          submittedIn(quarter) ++ scope(filter, "site", "usecase")
      )
      .map(doc => toDeletion(doc).left.map(problem => s"deletion document ${doc.get("_id")}: $problem"))

  override def backedUpReports(quarter: Quarter, filter: BackupFilter): Iterator[BackedUpTan] =
    if (filter.useCases.isEmpty) Iterator.empty
    else
      db.getCollection(MongoBackupSource.BackupCollection)
        .find(Filters.and((Filters.eq("type", DocumentType.Report.toString) +: (submittedIn(quarter) ++ scope(filter, "site", "usecase"))): _*))
        // only the plain fields, not the encrypted content
        .projection(new Document("tan", 1).append("site", 1).append("usecase", 1))
        .batchSize(BatchSize)
        .iterator().asScala
        .flatMap { doc =>
          for {
            tan     <- Option(doc.getString("tan"))
            site    <- Option(doc.getString("site"))
            useCase <- Option(doc.getString("usecase")).flatMap(uc => UseCase.values.find(_.toString == uc))
          } yield BackedUpTan(site, useCase, tan)
        }

  override def close(): Unit =
    client.close()
}
