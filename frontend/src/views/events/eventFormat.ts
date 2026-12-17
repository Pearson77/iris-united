// Мелкие форматтеры раздела «Мероприятия».
//
// Подписи справочников здесь не дублируются: они приходят с бэкенда рядом с
// кодами (`direction_title`, `level_title`, `status_title`). Здесь — только то,
// что бэкенду знать незачем: как показать дату и какие учебные годы предложить.

import type { SelectOption } from '@/components/ui/SelectMenu.vue'

/** Учебный год начинается 1 сентября — так же, как в events-service. */
export function currentAcademicYear(today = new Date()): string {
  const first = today.getMonth() >= 8 ? today.getFullYear() : today.getFullYear() - 1
  return `${first}/${first + 1}`
}

/**
 * Годы для фильтра: текущий, два прошлых и один будущий. План на следующий год
 * заводят заранее, поэтому будущий год нужен, а глубже трёх лет назад никто не
 * смотрит — за этим ходят в выгрузки.
 */
export function academicYearOptions(today = new Date()): SelectOption[] {
  const current = Number(currentAcademicYear(today).split('/')[0])
  const years: SelectOption[] = []
  for (let offset = 1; offset >= -2; offset -= 1) {
    const first = current + offset
    const value = `${first}/${first + 1}`
    years.push({ value, label: value })
  }
  return years
}

const DATE_FORMAT = new Intl.DateTimeFormat('ru-RU', {
  day: '2-digit',
  month: '2-digit',
  year: 'numeric',
})

export function formatDate(value: string | null | undefined): string {
  if (!value) return '—'
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? value : DATE_FORMAT.format(parsed)
}

const SIZE_UNITS = ['Б', 'КБ', 'МБ', 'ГБ']

export function formatSize(bytes: number): string {
  if (!bytes) return ''
  let value = bytes
  let unit = 0
  while (value >= 1024 && unit < SIZE_UNITS.length - 1) {
    value /= 1024
    unit += 1
  }
  return `${value < 10 && unit > 0 ? value.toFixed(1) : Math.round(value)} ${SIZE_UNITS[unit]}`
}

/** «2 из 70» читается хуже, чем «3%», но точнее: долю показываем рядом. */
export function formatRatio(value: number | null): string {
  if (value === null || value === undefined) return '—'
  return `${Math.round(value * 100)}%`
}

/** Русские подписи видов документов для мест, где их не прислал бэкенд. */
export const DOCUMENT_TITLES: Record<string, string> = {
  order: 'Распоряжение или приказ',
  order_draft: 'Проект распоряжения',
  participants: 'Список участников',
  memo: 'Служебная записка',
  other: 'Прочее',
  news_url: 'Ссылка на новость',
}

/**
 * «Иванов Иван Иванович» → «Иванов И.И.». Уже сокращённое («Иванов И. И.»)
 * приводится к тому же виду, а всё, что на ФИО не похоже (несколько человек
 * через запятую, одно слово, должность строчными), показывается как есть:
 * исказить чужую запись хуже, чем не сократить её.
 */
export function shortPersonName(value: string | null | undefined): string {
  const text = (value ?? '').trim().replace(/\s+/g, ' ')
  if (!text || /[,;]/.test(text)) return text
  const [surname, ...rest] = text.split(' ')
  if (!surname || !rest.length || !/^\p{Lu}/u.test(surname)) return text
  const initials: string[] = []
  for (const part of rest) {
    // «И.И.» в одном слове — это два инициала, «Иван» — один.
    const letters = part.includes('.') ? part.split('.').filter(Boolean) : [part]
    for (const letter of letters) {
      if (!/^\p{Lu}/u.test(letter)) return text
      initials.push(`${letter[0]}.`)
    }
  }
  return initials.length ? `${surname} ${initials.slice(0, 2).join('')}` : text
}

/** Русское согласование с числом: plural(1, 'строка', 'строки', 'строк') → «строка». */
export function plural(count: number, one: string, few: string, many: string): string {
  const mod10 = Math.abs(count) % 10
  const mod100 = Math.abs(count) % 100
  if (mod10 === 1 && mod100 !== 11) return one
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return few
  return many
}

const DATE_TIME_FORMAT = new Intl.DateTimeFormat('ru-RU', {
  day: '2-digit',
  month: '2-digit',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
})

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return '—'
  const parsed = new Date(value)
  return Number.isNaN(parsed.getTime()) ? value : DATE_TIME_FORMAT.format(parsed)
}

const MONTH_LONG = new Intl.DateTimeFormat('ru-RU', { month: 'long' })
// Свои сокращения, а не Intl: у него «сент.», «нояб.» — разной длины и с точкой.
const MONTH_SHORT = ['Янв', 'Фев', 'Мар', 'Апр', 'Май', 'Июн', 'Июл', 'Авг', 'Сен', 'Окт', 'Ноя', 'Дек']

/**
 * Плановый срок для колонки таблицы — одной строкой.
 * Один месяц: «Сентябрь 2026». Диапазон: «Сен 26 – Ноя 26».
 * Без разобранных дат — null: тогда показывают текст из плана как есть.
 */
export function planPeriodLabel(from: string | null, to: string | null): string | null {
  const parse = (value: string | null) => {
    const match = /^(\d{4})-(\d{2})/.exec(value ?? '')
    return match ? new Date(Number(match[1]), Number(match[2]) - 1, 1) : null
  }
  const start = parse(from)
  if (!start) return null
  const end = parse(to) ?? start
  if (start.getFullYear() === end.getFullYear() && start.getMonth() === end.getMonth()) {
    const month = MONTH_LONG.format(start)
    return `${month[0]!.toUpperCase()}${month.slice(1)} ${start.getFullYear()}`
  }
  const short = (date: Date) => `${MONTH_SHORT[date.getMonth()]} ${String(date.getFullYear()).slice(-2)}`
  return `${short(start)} – ${short(end)}`
}
