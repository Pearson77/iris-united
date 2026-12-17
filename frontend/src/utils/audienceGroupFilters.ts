import { courseWithLevelLabel, encodeCourseTarget, type EducationLevel } from './course'

export interface FilterGroup {
  title: string
  subdivision_id: number | null
  direction_id: number | null
  course: number | null
  education_level?: string
}

export interface GroupFilters {
  departments: number[] | null
  directions: number[] | null
  levels: string[] | null
  courses: number[] | null
}

export const EDUCATION_OPTIONS = [
  { value: 'bachelor', label: 'Бакалавриат' },
  { value: 'specialist', label: 'Специалитет' },
  { value: 'master', label: 'Магистратура' },
  { value: 'postgraduate', label: 'Аспирантура' },
]

export function groupEducationLevel(group: FilterGroup): EducationLevel {
  // Quotes and hyphens may be present in imported titles. Only inspect the
  // letter prefix, never the admission year or the group sequence number.
  const prefix = group.title.trim().replace(/^['"«\s]+/, '').split(/[-–—\s\d]/)[0].toUpperCase()
  if (/БО$/.test(prefix)) return 'bachelor'
  if (/СО$/.test(prefix)) return 'specialist'
  if (/МО$/.test(prefix)) return 'master'
  return ['bachelor', 'specialist', 'master', 'postgraduate'].includes(group.education_level || '')
    ? group.education_level as EducationLevel : ''
}

export function hasGroupFilters(filters: GroupFilters): boolean {
  return Object.values(filters).some(value => value !== null)
}

export function matchesGroupFilters(group: FilterGroup | null, filters: GroupFilters): boolean {
  if (!hasGroupFilters(filters)) return true
  if (!group) return false
  const level = groupEducationLevel(group)
  return (filters.departments === null || (group.subdivision_id !== null && filters.departments.includes(group.subdivision_id)))
    && (filters.directions === null || (group.direction_id !== null && filters.directions.includes(group.direction_id)))
    && (filters.levels === null || filters.levels.includes(level))
    && (filters.courses === null || (group.course !== null && filters.courses.includes(encodeCourseTarget(group.course, level))))
}

export function groupCourseOptions(_groups: FilterGroup[], levels: string[] = EDUCATION_OPTIONS.map(item => item.value)) {
  const options = new Map<number, { value: number; label: string; level: string }>()
  for (const { value: level } of EDUCATION_OPTIONS) {
    if (!levels.includes(level)) continue
    const count = level === 'master' ? 2 : level === 'bachelor' || level === 'postgraduate' ? 4 : 6
    for (let course = 1; course <= count; course++) {
      const value = encodeCourseTarget(course, level)
      options.set(value, { value, label: courseWithLevelLabel(course, level), level })
    }
  }
  return [...options.values()]
}

/** Options flow only downstream: department → education → course → direction. */
export function cascadingGroupOptions(groups: FilterGroup[], filters: GroupFilters) {
  const inDepartments = groups.filter(group => matchesGroupFilters(group, {
    departments: filters.departments, levels: null, courses: null, directions: null,
  }))
  const presentLevels = new Set<string>(inDepartments.map(groupEducationLevel))
  const levels = EDUCATION_OPTIONS.filter(option => presentLevels.has(option.value))
  const selectedLevels = levels.map(option => option.value)
    .filter(level => filters.levels === null || filters.levels.includes(level))
  const courses = groupCourseOptions(inDepartments, selectedLevels)
  const directionIds = new Set(groups.filter(group => matchesGroupFilters(group, {
    ...filters, directions: null,
  })).map(group => group.direction_id).filter((id): id is number => id !== null))
  return { levels, courses, directionIds }
}

/**
 * Число учебных групп у каждого варианта фильтра `key` — как в автофильтре
 * Excel. Считается с учётом фильтров левее (каскад идёт вниз:
 * кафедра → уровень → курс → направление), группа считается один раз.
 */
export function groupFilterCounts(groups: FilterGroup[], filters: GroupFilters, key: keyof GroupFilters): Map<string | number, number> {
  const upstream: GroupFilters = { departments: null, levels: null, courses: null, directions: null }
  for (const name of ['departments', 'levels', 'courses', 'directions'] as const) {
    if (name === key) break
    ;(upstream as unknown as Record<string, unknown>)[name] = filters[name]
  }
  const counts = new Map<string | number, number>()
  const seen = new Set<FilterGroup>()
  for (const group of groups) {
    if (seen.has(group) || !matchesGroupFilters(group, upstream)) continue
    seen.add(group)
    const level = groupEducationLevel(group)
    const value = key === 'departments' ? group.subdivision_id
      : key === 'levels' ? level
        : key === 'courses' ? (group.course === null ? null : encodeCourseTarget(group.course, level))
          : group.direction_id
    if (value !== null) counts.set(value, (counts.get(value) ?? 0) + 1)
  }
  return counts
}

export function reconcileGroupFilters(groups: FilterGroup[], filters: GroupFilters): GroupFilters {
  const next = { ...filters }
  const keep = <T>(values: T[] | null, allowed: Set<T>) => values === null ? null : values.filter(value => allowed.has(value))
  next.levels = keep(next.levels, new Set(cascadingGroupOptions(groups, next).levels.map(option => option.value)))
  next.courses = keep(next.courses, new Set(cascadingGroupOptions(groups, next).courses.map(option => option.value)))
  next.directions = keep(next.directions, cascadingGroupOptions(groups, next).directionIds)
  return next
}
