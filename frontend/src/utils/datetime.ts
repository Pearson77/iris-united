const MOSCOW_TIME_ZONE = "Europe/Moscow"
const MOSCOW_OFFSET = "+03:00"

type DateTimeFormatOptions = {
  seconds?: boolean
}

function buildFormatter(seconds: boolean): Intl.DateTimeFormat {
  return new Intl.DateTimeFormat("ru-RU", {
    timeZone: MOSCOW_TIME_ZONE,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    ...(seconds ? { second: "2-digit" } : {}),
  })
}

function toDate(value: string | Date | null | undefined): Date | null {
  if (!value) return null
  const date = value instanceof Date ? value : new Date(value)
  return Number.isNaN(date.getTime()) ? null : date
}

function getParts(date: Date, seconds = false): Record<string, string> {
  return buildFormatter(seconds).formatToParts(date).reduce<Record<string, string>>((acc, part) => {
    if (part.type !== "literal") {
      acc[part.type] = part.value
    }
    return acc
  }, {})
}

export function formatDateTime(value: string | Date | null | undefined, options: DateTimeFormatOptions = {}): string {
  const date = toDate(value)
  if (!date) return "—"
  return buildFormatter(Boolean(options.seconds)).format(date)
}

/**
 * Голая дата `YYYY-MM-DD` (дата рождения) → `ДД.ММ.ГГГГ`.
 *
 * Разбором строки, а не через `Date`: календарная дата приходит без времени и
 * часового пояса, и `new Date('2001-01-01')` дал бы полночь UTC — в московском
 * формате это уже 3 часа ночи того же дня, но для отрицательных смещений — вчера.
 */
export function formatDate(value: string | null | undefined): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(value?.trim() ?? "")
  if (!match) return "—"
  const [, year, month, day] = match
  return `${day}.${month}.${year}`
}

export function toMoscowDateTimeInputValue(value: string | Date | null | undefined): string {
  const date = toDate(value)
  if (!date) return ""
  const parts = getParts(date)
  return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`
}

export function fromMoscowDateTimeInputValue(value: string | null | undefined): string | null {
  if (!value) return null
  const normalized = value.trim()
  if (!normalized) return null
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(normalized)) {
    return `${normalized}:00${MOSCOW_OFFSET}`
  }
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$/.test(normalized)) {
    return `${normalized}${MOSCOW_OFFSET}`
  }
  return normalized
}

export { MOSCOW_OFFSET, MOSCOW_TIME_ZONE }
