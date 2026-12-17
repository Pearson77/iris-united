// Ищет получателей по группам и ФИО в пределах области автора рассылки.
import { getJson, postForm, postJson } from './client'

/** Учебная группа, доступная автору рассылки. */
export interface AudienceOptionGroup {
  id: number
  title: string
  course: number | null
  education_level: string
  direction_id: number | null
  subdivision_id: number | null
}

export interface AudienceOptionDirection {
  id: number
  name: string
  subdivision_id: number | null
}

export interface AudienceOptionDepartment {
  id: number
  name: string
  short_name: string
  type: string
}

/**
 * Справочники конструктора аудитории, суженные до зоны доступа автора.
 * Отдельно от общей структуры (`/api/users/study-groups` и соседей): право
 * видеть справочник шире права рассылать по нему, и куратору там видны все
 * группы института.
 */
export interface AudienceOptions {
  study_groups: AudienceOptionGroup[]
  directions: AudienceOptionDirection[]
  departments: AudienceOptionDepartment[]
  /** Закодированные цели «По курсу» (rank*10 + course). */
  courses: number[]
}

export interface AudienceLookupGroup {
  id: number
  title: string
}

export interface AudienceLookupPerson {
  id: number
  full_name: string
  kind: 'student' | 'staff'
  max_user_id: number | null
  telegram_user_id: number | null
}

export interface AudienceLookupResult {
  groups: AudienceLookupGroup[]
  people: AudienceLookupPerson[]
  unmatched: string[]
}

export interface AudienceImportColumn {
  header: string
  key: string
}

export type AudienceImportStatus = 'matched' | 'unmatched' | 'ambiguous' | 'duplicate'

export interface AudienceImportRow {
  row_number: number
  source_name: string
  status: AudienceImportStatus
  values: Record<string, string>
  profile?: AudienceLookupPerson
  candidates: Array<{ id: number; full_name: string }>
}

export interface AudienceImportResult {
  filename: string
  full_name_column: string
  columns: AudienceImportColumn[]
  rows: AudienceImportRow[]
  summary: Record<AudienceImportStatus | 'total', number>
}

export async function lookupAudience(
  queries: string[],
  profileIds: number[] = [],
): Promise<AudienceLookupResult> {
  return postJson('/api/users/audience/lookup', { queries, profile_ids: profileIds })
}

export async function fetchAudienceOptions(): Promise<AudienceOptions> {
  return getJson('/api/users/audience/options')
}

export async function importAudience(file: File): Promise<AudienceImportResult> {
  const form = new FormData()
  form.append('file', file)
  return postForm('/api/users/audience/import', form)
}
