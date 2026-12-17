export interface StudentCatalogGroup {
  id: number
  title: string
  subdivision_id: number | null
  subdivision_name: string
  subdivision_short_name?: string
  education_level: string
  course: number | null
  direction_id: number | null
  direction_name: string
  direction_code?: string
  program_id?: number | null
  program_name?: string
}
export interface StudentFilters {
  departments: number[] | null
  levels: string[] | null
  courses: string[] | null
  directions: number[] | null
  programs: number[] | null
  groups: number[] | null
}
export const emptyStudentFilters = (): StudentFilters => ({ departments: null, levels: null, courses: null, directions: null, programs: null, groups: null })
const levels: Record<string, string> = { bachelor: 'Бакалавриат', specialist: 'Специалитет', master: 'Магистратура', postgraduate: 'Аспирантура' }
const collator = new Intl.Collator('ru', { numeric: true, sensitivity: 'base' })
export const studentCourseKey = (group: StudentCatalogGroup) => `${group.education_level}:${group.course}`
const includes = <T>(values: T[] | null, value: T | null) => values === null || (value !== null && values.includes(value))
export function matchingStudentGroups(groups: StudentCatalogGroup[], filters: StudentFilters) {
  return groups.filter(group => includes(filters.departments, group.subdivision_id)
    && includes(filters.levels, group.education_level)
    && includes(filters.courses, studentCourseKey(group))
    && includes(filters.directions, group.direction_id)
    && includes(filters.programs, group.program_id ?? null)
    && includes(filters.groups, group.id))
}
export function studentFilterOptions(groups: StudentCatalogGroup[], filters: StudentFilters) {
  const unique = <T extends string | number>(items: { value: T; label: string }[]) => [...new Map(items.map(item => [item.value, item])).values()]
    .sort((a, b) => collator.compare(a.label, b.label))
  const departments = unique(groups.filter(group => group.subdivision_id !== null).map(group => ({ value: group.subdivision_id!, label: group.subdivision_name })))
  const departmentRank = (id: number) => {
    const group = groups.find(item => item.subdivision_id === id)!
    if ((group.subdivision_short_name || '').toUpperCase() === 'ГИС' || /геоинформационных систем/i.test(group.subdivision_name)) return 0
    return /институт|дополнительн.*образован/i.test(group.subdivision_name) ? 2 : 1
  }
  departments.sort((a, b) => departmentRank(a.value) - departmentRank(b.value) || collator.compare(a.label, b.label))
  const departmentGroups = matchingStudentGroups(groups, { ...emptyStudentFilters(), departments: filters.departments })
  const levelOptions = unique(departmentGroups.filter(group => group.education_level).map(group => ({ value: group.education_level, label: levels[group.education_level] || group.education_level })))
  const levelGroups = matchingStudentGroups(departmentGroups, { ...emptyStudentFilters(), levels: filters.levels })
  // Only courses present in the catalog: no hypothetical specialty years.
  const courses = unique(levelGroups.filter(group => group.course !== null).map(group => ({ value: studentCourseKey(group), label: `${levels[group.education_level] || group.education_level}: ${group.course} курс` })))
  const courseGroups = matchingStudentGroups(levelGroups, { ...emptyStudentFilters(), courses: filters.courses })
  const directions = unique(courseGroups.filter(group => group.direction_id !== null).map(group => ({ value: group.direction_id!, label: group.direction_code && !group.direction_name.startsWith(group.direction_code) ? `${group.direction_code} · ${group.direction_name}` : group.direction_name })))
  const directionGroups = matchingStudentGroups(courseGroups, { ...emptyStudentFilters(), directions: filters.directions })
  const programs = unique(directionGroups.filter(group => group.program_id != null).map(group => ({ value: group.program_id!, label: group.program_name || 'Программа не указана' })))
  const programGroups = matchingStudentGroups(directionGroups, { ...emptyStudentFilters(), programs: filters.programs })
  return { departments, levels: levelOptions, courses, directions, programs, groups: unique(programGroups.map(group => ({ value: group.id, label: group.title }))) }
}
export function reconcileStudentFilters(groups: StudentCatalogGroup[], filters: StudentFilters): StudentFilters {
  const next = { ...filters }
  const keep = <T>(values: T[] | null, options: { value: T }[]) => values === null ? null : values.filter(value => options.some(option => option.value === value))
  next.departments = keep(next.departments, studentFilterOptions(groups, next).departments)
  next.levels = keep(next.levels, studentFilterOptions(groups, next).levels)
  next.courses = keep(next.courses, studentFilterOptions(groups, next).courses)
  next.directions = keep(next.directions, studentFilterOptions(groups, next).directions)
  next.programs = keep(next.programs, studentFilterOptions(groups, next).programs)
  next.groups = keep(next.groups, studentFilterOptions(groups, next).groups)
  return next
}

export interface StudentFilterDefaults {
  department_ids?: number[]
  education_levels?: string[]
  courses?: string[]
}
export function initialStudentFilters(groups: StudentCatalogGroup[], defaults?: StudentFilterDefaults): StudentFilters {
  if (!defaults) return emptyStudentFilters()
  const filters = emptyStudentFilters()
  filters.departments = defaults.department_ids ?? null
  const available = studentFilterOptions(groups, filters)
  filters.levels = available.levels.filter(option => ['bachelor', 'specialist'].includes(option.value)).map(option => option.value)
  filters.courses = studentFilterOptions(groups, filters).courses.filter(option => option.value.endsWith(':1')).map(option => option.value)
  return reconcileStudentFilters(groups, filters)
}
