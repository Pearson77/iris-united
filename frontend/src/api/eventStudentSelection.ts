import { getJson, postJson, putJson } from './client'
import type { StudentCatalogGroup, StudentFilterDefaults, StudentFilters } from '@/utils/eventStudentFilters'

export interface SelectionStudent {
  profile_id: number
  full_name: string
  study_group_id: number
  study_group_title: string
  subdivision_id: number
  memo_subdivision_id?: number
}
export interface StudentSelection {
  version: number
  rows: SelectionStudent[]
  departments: Array<{ subdivision_id: number; status: string; comparison_status?: string; comparison_error?: string; added?: Array<{ full_name: string; study_group_title: string }>; removed?: Array<{ full_name: string; study_group_title: string }> }>
  template_status: { status: string; error?: string }
}
export interface StudentCandidates { items: SelectionStudent[]; total: number; page: number; page_size: number }
export type StudentSort = 'full_name' | 'group' | 'selected'
const base = (id: number) => `/api/events/events/${id}/student-selection`
const localErrors = { skipServerErrorRedirect: true }
export const getStudentCatalog = (id: number): Promise<{ groups: StudentCatalogGroup[]; defaults?: StudentFilterDefaults }> => getJson(`${base(id)}/catalog`, localErrors)
export const getStudentSelection = (id: number): Promise<StudentSelection> => getJson(base(id), localErrors)
export const saveStudentSelection = (id: number, version: number, rows: SelectionStudent[]): Promise<StudentSelection> => putJson(base(id), {
  expected_version: version, rows: rows.map(row => ({ profile_id: row.profile_id, study_group_id: row.study_group_id, memo_subdivision_id: row.memo_subdivision_id })),
}, localErrors)
export function getStudentCandidates(id: number, filters: StudentFilters, search: string, sort: StudentSort, order: 'asc' | 'desc', page: number, selected: SelectionStudent[]): Promise<StudentCandidates> {
  return postJson(`${base(id)}/candidates/query`, candidateBody(filters, search, sort, order, page, selected), localErrors)
}
function candidateBody(filters: StudentFilters, search: string, sort: StudentSort, order: 'asc' | 'desc', page: number, selected: SelectionStudent[]) {
  const body: Record<string, unknown> = { search, sort, order, page, page_size: 50 }
  const values: Record<string, (string | number)[] | null> = {
    department_ids: filters.departments, education_levels: filters.levels, courses: filters.courses,
    direction_ids: filters.directions, program_ids: filters.programs, group_ids: filters.groups,
  }
  for (const [key, value] of Object.entries(values)) if (value !== null) body[key] = value
  if (sort === 'selected') body.selected_rows = selected.map(row => ({ profile_id: row.profile_id, study_group_id: row.study_group_id }))
  return body
}
export function getStudentBulkCandidates(id: number, filters: StudentFilters, search: string, selected: SelectionStudent[], selectedOnly = false): Promise<{ items: SelectionStudent[]; too_many: boolean; limit: number }> {
  const body = candidateBody(filters, search, 'selected', 'desc', 1, selected)
  body.selected_only = selectedOnly
  return postJson(`${base(id)}/candidates/bulk`, body, localErrors)
}
