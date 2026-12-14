package de.dnpm.ccdn.evaluation.quarterreport

import java.nio.charset.StandardCharsets.UTF_8
import java.nio.file.{Files, Path}


/**
 * Writes the quarter report as delivered so far by docs/create-quarter-report.sh: into the directory
 * `Q<quarter>_<year>`, per table one file `<kind>_<clinicalDataNodeId>_<quarter>_<year>.csv`, with
 * the values separated by tabs (as the Handreichung asks, several values within one are separated by
 * ";"), plus the notes in `Hinweise_Q<quarter>_<year>.txt`. Files of an earlier run are replaced.
 */
object QuarterReportWriter
{
  def directory(base: Path, quarter: Quarter): Path =
    base.resolve(s"Q${quarter.number}_${quarter.year}")

  def fileName(table: QuarterReport.Table, quarter: Quarter): String =
    s"${table.kind}_${table.dataNodeId}_${quarter.number}_${quarter.year}.csv"

  /** Values never contain tabs or line breaks, but if one did, it mustn't shift the columns */
  private def cell(value: String): String =
    value.replaceAll("[\t\r\n]+", " ")

  def toTsv(table: QuarterReport.Table): String =
    (table.columns +: table.rows).map(_.map(cell).mkString("\t") + "\n").mkString

  /** @return the written files */
  def write(result: QuarterReport.Result, base: Path): Seq[Path] = {
    val dir = Files.createDirectories(directory(base, result.quarter))
    val tables =
      result.tables.map { table =>
        Files.writeString(dir.resolve(fileName(table, result.quarter)), toTsv(table), UTF_8)
      }
    val notes =
      Files.writeString(
        dir.resolve(s"Hinweise_Q${result.quarter.number}_${result.quarter.year}.txt"),
        result.notes.map(n => s"- $n\n").mkString,
        UTF_8
      )
    tables :+ notes
  }
}
