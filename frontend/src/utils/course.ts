// Курс и уровень образования учебной группы: подписи, опции фильтра, разбивка на
// секции и кодировка курса в целочисленную цель рассылки.

// Значения education_level совпадают с users-service (EDUCATION_LEVELS).
export type EducationLevel = 'bachelor' | 'master' | 'specialist' | 'postgraduate' | ''

const LEVEL_LABEL: Record<string, string> = {
  bachelor: 'Бакалавриат',
  master: 'Магистратура',
  specialist: 'Специалитет',
  postgraduate: 'Аспирантура',
}

// rank для кодировки цели «По курсу» — совпадает с _COURSE_LEVEL_BY_RANK в
// users-service, src/services/audience_service.py.
const LEVEL_RANK: Record<string, number> = { bachelor: 1, master: 2, specialist: 3, postgraduate: 4 }

/** «2 курс», «—» для неизвестного курса. Без приставок уровня образования. */
export function courseLabel(course: number | null | undefined): string {
  if (course == null) return '—'
  return `${course} курс`
}

/** Уровни образования в порядке обучения: для фильтров, форм и сортировки. */
export const EDUCATION_LEVEL_ORDER: readonly string[] = ['bachelor', 'specialist', 'master', 'postgraduate']

/** Человекочитаемое название уровня образования (для форм/чипов/столбца «Образование»). */
export function educationLevelLabel(educationLevel = ''): string {
  return LEVEL_LABEL[educationLevel] ?? ''
}

/**
 * Подпись секции с уровнем и курсом: «Бакалавриат: 1 курс».
 * Без уровня — просто «1 курс»; без курса — «Курс не указан».
 */
export function courseWithLevelLabel(course: number | null | undefined, educationLevel = ''): string {
  if (course == null) return 'Курс не указан'
  const level = LEVEL_LABEL[educationLevel]
  return level ? `${level}: ${course} курс` : `${course} курс`
}

/**
 * Кодировка курса в целочисленный target_id рассылки: rank*10 + course.
 * Должна совпадать с encode_course/decode_course в users-service audience_service.py,
 * т.к. sender-service хранит только целые id.
 */
export function encodeCourseTarget(course: number, educationLevel = ''): number {
  return (LEVEL_RANK[educationLevel] ?? 0) * 10 + course
}

/** Уровень образования, выведенный из 3-го символа названия группы (Б/М/С). */
export function educationLevelFromTitle(title: string): EducationLevel {
  const ch = (title.trim()[2] || '').toUpperCase()
  if (ch === 'Б') return 'bachelor'
  if (ch === 'М') return 'master'
  if (ch === 'С') return 'specialist'
  return ''
}

export interface CourseOption {
  /** Закодированный target_id (rank*10 + course). */
  id: number
  course: number
  educationLevel: string
  label: string
}

/**
 * Уникальные курсы (course + education_level) по возрастанию из закодированных
 * целей рассылки (rank*10 + course). Используется вариантом «По курсу»; подпись
 * включает уровень, чтобы «1 курс» бакалавриата и магистратуры не выглядели
 * одинаково. Список целей приходит с бэкенда уже суженным зоной доступа автора —
 * восстанавливать его из общего справочника групп нельзя.
 */
export function courseOptionsFromTargets(targetIds: number[]): CourseOption[] {
  const levelByRank: Record<number, string> = Object.fromEntries(
    Object.entries(LEVEL_RANK).map(([level, rank]) => [rank, level]),
  )
  const seen = new Map<number, CourseOption>()
  for (const id of targetIds) {
    const course = id % 10
    if (course <= 0) continue
    const educationLevel = levelByRank[Math.floor(id / 10)] ?? ''
    if (!seen.has(id)) {
      seen.set(id, {
        id,
        course,
        educationLevel,
        label: courseWithLevelLabel(course, educationLevel),
      })
    }
  }
  return [...seen.values()].sort(
    (a, b) => a.course - b.course || a.educationLevel.localeCompare(b.educationLevel),
  )
}

export interface CourseSection<T> {
  /** Уникальный ключ секции (education_level + course). */
  key: string
  label: string
  rows: T[]
}

/**
 * Разбивка групп на секции по (уровень образования + курс) с подписью вида
 * «Бакалавриат: 1 курс». Секции сортируются по уровню, затем по курсу; группы
 * без курса собираются в секцию «Курс не указан» в конце.
 */
export function groupByCourseSection<T extends { course: number | null; education_level: string }>(
  groups: T[],
): CourseSection<T>[] {
  const sections = new Map<string, CourseSection<T> & { sortKey: number }>()
  for (const g of groups) {
    const key = `${g.education_level}|${g.course ?? ''}`
    let section = sections.get(key)
    if (!section) {
      section = {
        key,
        sortKey: g.course != null ? encodeCourseTarget(g.course, g.education_level) : Number.MAX_SAFE_INTEGER,
        label: courseWithLevelLabel(g.course, g.education_level),
        rows: [],
      }
      sections.set(key, section)
    }
    section.rows.push(g)
  }
  return [...sections.values()]
    .sort((a, b) => a.sortKey - b.sortKey)
    .map(({ key, label, rows }) => ({ key, label, rows }))
}
