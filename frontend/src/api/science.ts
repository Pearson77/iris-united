import { deleteJson, getJson, postJson, putJson } from './client'

// Раздел «Наука» (science-service): научные статьи сотрудников. Свои статьи
// ведёт каждый сотрудник; руководство подразделений и дирекция видят все
// статьи своей области и запускают поиск статей во внешних источниках.
// Найденное поиском ждёт подтверждения автором на странице «Найденные статьи».

export type FoundStatus = 'PENDING' | 'CONFIRMED' | 'REJECTED'
export type ConfidenceBand = 'high' | 'medium' | 'low'
export type ScienceScope = '' | 'own' | 'unit' | 'global'

export interface Option {
  code: string
  title: string
}

export interface ScienceMeta {
  can_manage_own: boolean
  can_view_all: boolean
  can_run_search: boolean
  view_scope: ScienceScope
  manage_scope: ScienceScope
  publication_types: Option[]
  indexing_databases: Option[]
}

export interface StaffAuthor {
  profile_id: number
  full_name: string
}

export interface Publication {
  id: number
  title: string
  title_en: string
  publication_type: string
  publication_type_title: string
  authors: string
  author_count: number
  year: number | null
  journal: string
  volume: string
  issue: string
  pages_from: number | null
  pages_to: number | null
  publisher: string
  doi: string
  issn: string
  isbn: string
  full_citation: string
  annotation: string
  indexing: Option[]
  data_source: string
  data_source_title: string
  needs_review: boolean
  staff_authors: StaffAuthor[]
  created_at: string
  can_delete: boolean
}

export interface PublicationList {
  items: Publication[]
  total: number
  page: number
  page_size: number
}

export interface PublicationFilters {
  search?: string
  year_from?: number
  year_to?: number
  type?: string
  database?: string
  author_profile_id?: number
  page?: number
  page_size?: number
}

export interface PublicationCreate {
  title: string
  doi: string
  authors: string
  journal: string
  year: number | null
  publication_type: string
  indexing: string[]
  full_citation: string
  annotation: string
}

export interface FoundPublication {
  id: number
  profile_id: number
  full_name: string
  title: string
  authors: string
  doi: string
  journal: string
  year: number | null
  source: string
  source_title: string
  confidence_score: number
  match_method: string
  status: FoundStatus
  publication_id: number | null
  created_at: string
  decided_at: string | null
  can_decide: boolean
  can_confirm?: boolean
  can_reject?: boolean
  can_edit?: boolean
}

export interface FoundList {
  items: FoundPublication[]
  total: number
  page: number
  page_size: number
}

export interface FoundUpdate {
  title: string
  authors: string
  doi: string
  journal: string
  year: number | null
}

export interface Identifiers {
  orcid: string
  scopus_author_id: string
  elibrary_author_id: string
  wos_researcher_id: string
  spin_code: string
  rinc_id: string
  google_scholar_id: string
  zbmath_id: string
  arxiv_id: string
  researchgate_id: string
}

export type SourceId = 'openalex' | 'crossref' | 'orcid' | 'cyberleninka'

export interface SearchSource {
  id: SourceId
  name: string
  description: string
  paid: boolean
  needs_id: boolean
  status: 'connected' | 'not-set'
  identifier: string | null
}

export interface SearchJob {
  id: number
  kind: 'openalex' | 'orcid' | 'orcid_all' | 'crossref' | 'crossref_search' | 'cyberleninka' | 'enrich'
  status: 'queued' | 'running' | 'done' | 'failed'
  result: Record<string, unknown>
  error: string
  created_at: string
  started_at: string | null
  finished_at: string | null
}

export interface SearchStatus {
  sources: SearchSource[]
  staff_with_orcid: number
  staff_total: number | null
  doi_coverage_pct: number | null
  last_sync_at: string | null
  recent: FoundPublication[]
  jobs: SearchJob[]
  scope: ScienceScope
}

function query(params: Record<string, unknown>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '' || value === false) continue
    search.set(key, String(value))
  }
  const text = search.toString()
  return text ? `?${text}` : ''
}

export const SCIENCE_BASE = '/api/science'
const BASE = SCIENCE_BASE

export function getScienceMeta(): Promise<ScienceMeta> {
  return getJson<ScienceMeta>(`${BASE}/meta`)
}

// --- Статьи ---

export function listMyPublications(filters: PublicationFilters = {}): Promise<PublicationList> {
  return getJson<PublicationList>(`${BASE}/publications/mine${query({ ...filters })}`)
}

export function listAllPublications(filters: PublicationFilters = {}): Promise<PublicationList> {
  return getJson<PublicationList>(`${BASE}/publications${query({ ...filters })}`)
}

export function getPublication(id: number): Promise<Publication> {
  return getJson<Publication>(`${BASE}/publications/${id}`)
}

export function createPublication(body: PublicationCreate): Promise<Publication> {
  return postJson<Publication>(`${BASE}/publications`, body)
}

export function deletePublication(id: number): Promise<void> {
  return deleteJson<void>(`${BASE}/publications/${id}`)
}

// --- Найденные статьи ---

export function listFound(params: {
  status?: FoundStatus | 'ALL'
  search?: string
  confidence?: ConfidenceBand | ''
  mine?: boolean
  page?: number
  page_size?: number
}): Promise<FoundList> {
  // Без статуса бэкенд отдаёт ждущие решения; 'ALL' -- все находки.
  return getJson<FoundList>(`${BASE}/found${query({ ...params })}`)
}

export function confirmFound(id: number): Promise<{ found: FoundPublication; publication: Publication }> {
  return postJson(`${BASE}/found/${id}/confirm`)
}

export function rejectFound(id: number): Promise<{ found: FoundPublication }> {
  return postJson(`${BASE}/found/${id}/reject`)
}

export function updateFound(id: number, body: FoundUpdate): Promise<{ found: FoundPublication }> {
  return putJson(`${BASE}/found/${id}`, body)
}

export function bulkFound(ids: number[], action: 'confirm' | 'reject'): Promise<{ done: number[]; skipped: number[] }> {
  return postJson(`${BASE}/found/bulk`, { ids, action })
}

// --- Идентификаторы и поиск ---

export interface StaffMember {
  profile_id: number
  full_name: string
}

export function listPublicationAuthors(): Promise<{ items: StaffMember[] }> {
  return getJson(`${BASE}/publications/authors`)
}

export function getMyIdentifiers(): Promise<Identifiers> {
  return getJson<Identifiers>(`${BASE}/identifiers/me`)
}

export function saveMyIdentifiers(body: Identifiers): Promise<Identifiers & { search_started: boolean }> {
  return putJson(`${BASE}/identifiers/me`, body)
}

export function getSearchStatus(): Promise<SearchStatus> {
  return getJson<SearchStatus>(`${BASE}/search/status`)
}

export function runSearch(source: SourceId, doi = ''): Promise<{ status: string; job: SearchJob; source: SourceId }> {
  return postJson(`${BASE}/search/run`, { source, doi })
}
