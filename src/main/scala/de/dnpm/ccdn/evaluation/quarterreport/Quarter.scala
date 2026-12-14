package de.dnpm.ccdn.evaluation.quarterreport

import java.time.{LocalDate, LocalDateTime}


/**
 * A calendar quarter, the reporting period of the quarter report
 *
 * @param number 1 to 4
 */
final case class Quarter(year: Int, number: Int)
{
  require(number >= 1 && number <= 4, s"Invalid quarter $number, expected 1 to 4")

  /** First day of the quarter, at 00:00 */
  def start: LocalDateTime =
    LocalDate.of(year, 3 * number - 2, 1).atStartOfDay

  /** First day of the next quarter, at 00:00 (exclusive end of this quarter) */
  def end: LocalDateTime =
    start.plusMonths(3)

  def contains(dateTime: LocalDateTime): Boolean =
    !dateTime.isBefore(start) && dateTime.isBefore(end)

  def previous: Quarter =
    if (number == 1) Quarter(year - 1, 4) else Quarter(year, number - 1)

  /** E.g. "2026-Q3", the format accepted by [[Quarter.parse]] */
  override def toString: String =
    s"$year-Q$number"
}


object Quarter
{
  private val Pattern = """(\d{4})-[Qq]([1-4])""".r

  def of(dateTime: LocalDateTime): Quarter =
    Quarter(dateTime.getYear, (dateTime.getMonthValue - 1) / 3 + 1)

  /** The last completed quarter at `today`, the usual reporting period */
  def lastCompleted(today: LocalDate): Quarter =
    of(today.atStartOfDay).previous

  def parse(value: String): Either[String, Quarter] =
    value.trim match {
      case Pattern(year, number) => Right(Quarter(year.toInt, number.toInt))
      case _                     => Left(s"Invalid quarter '$value', expected e.g. 2026-Q3")
    }
}
