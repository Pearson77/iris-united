import { postJson } from './client'
import type { DownloadPayload } from '@/utils/downloads'
export interface CuratorWorkRow {
  id: string; event_id: number; title: string; date: string; event_type: string; level: string; level_title: string
  group_id: number; group_title: string; curator_id: number | null; curator_name: string
  department_id: number | null; department_name: string; department_short_name: string
  participant_count: number; group_total: number; participation_percent: number | null
  event_url: string; group_url: string; curator_url: string | null; department_url: string | null
}
export interface CuratorWorkFacets {
  courses?: Array<{ code: string; title: string }>
  departments: Array<{ id: number; name: string; short_name: string }>
  curators: Array<{ id: number; name: string }>
  groups: Array<{ id: number; title: string; department_id: number | null; curator_ids: number[] }>
  event_types: Array<{ code: string; title: string }>
  levels: Array<{ code: string; title: string }>
}
export interface CuratorWorkQuery {
  academic_year: string; search: string; date_from: string | null; date_to: string | null; event_types: string[]; levels: string[]
  courses?: string[]; department_ids: number[]; curator_ids: number[]; group_ids: number[]; sort: string; order: 'asc' | 'desc'; page: number; page_size: number
}
export function queryInstituteCuratorWork(body: CuratorWorkQuery): Promise<{ items: CuratorWorkRow[]; total: number; page: number; page_size: number; facets: CuratorWorkFacets; academic_year: string; academic_years: string[] }> {
  return postJson('/api/users/event-curator-work/query', body, { skipServerErrorRedirect: true })
}
export interface CuratorWorkCard { kind: string; id: number; title: string; subtitle: string; facts: Array<{ label: string; value: string }>; row: CuratorWorkRow; related_rows: CuratorWorkRow[]; related_total: number }
export function getInstituteCuratorWorkCard(body: { kind: string; id: number; event_id: number; group_id: number; curator_id: number | null }): Promise<CuratorWorkCard> {
  return postJson('/api/users/event-curator-work/card', body, { skipServerErrorRedirect: true })
}

export function exportInstituteCuratorWork(body: CuratorWorkQuery): Promise<DownloadPayload & { rows_total: number; academic_year: string }> {
  return postJson('/api/users/event-curator-work/export', body, { skipServerErrorRedirect: true })
}
