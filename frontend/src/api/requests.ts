import { getJson, postForm, postJson } from './client'

// Раздел «Заявки» (requests-service). Виды заявок описывает бэкенд: форма
// подачи строится по `RequestTypeInfo`, поэтому новый вид появится здесь без
// правки интерфейса, если ему хватает известных полей (текст, число, приз из
// каталога «Инициативного студента») и вложений.

export type RequestStatus = 'pending' | 'in_progress' | 'done' | 'cancelled'
export type AuthorKind = 'student' | 'employee'
export type RequestScope = 'mine' | 'all'

export interface RequestFieldInfo {
  code: string
  title: string
  kind: 'text' | 'textarea' | 'number' | 'prize' | 'select'
  options?: Array<{ value: string; label: string }>
  required: boolean
  max_length: number
  hint: string
  min_value?: number
  max_value?: number
  /** Откуда брать варианты (у `prize` — каталог призов). */
  options_url?: string
}

export interface RequestTypeInfo {
  code: string
  title: string
  description: string
  title_label: string
  title_max_length: number
  /** Заголовок собирает сервис — поле в форме не нужно. */
  auto_title: boolean
  /** Заявка тратит баллы «Инициативного студента». */
  reserves_points: boolean
  fields: RequestFieldInfo[]
  attachments: {
    allowed: boolean
    title: string
    content_types: string[]
    required: boolean
  }
  result_label: string
}

export interface RequestTypesResponse {
  items: RequestTypeInfo[]
  max_attachments: number
  max_attachment_bytes: number
}

export interface Option<T extends string = string> {
  code: T
  title: string
}

export interface RequestsMeta {
  statuses: Option<RequestStatus>[]
  author_kinds: Option<AuthorKind>[]
  types: Option[]
  can_create: boolean
  can_manage: boolean
  /** Какие виды человек рассматривает; null — все. */
  manage_types: string[] | null
}

export interface RequestSummary {
  id: number
  type: string
  type_title: string
  status: RequestStatus
  status_title: string
  title: string
  author_profile_id: number
  author_name: string
  author_kind: AuthorKind
  author_kind_title: string
  assignee_name: string
  result_url: string
  attachments_count: number
  created_at: string
  updated_at: string
  resolved_at: string | null
}

export interface RequestAttachment {
  id: number
  file_name: string
  content_type: string
  size_bytes: number
  url: string
}

export interface RequestHistoryItem {
  id: number
  from_status: RequestStatus | ''
  from_status_title: string
  to_status: RequestStatus
  to_status_title: string
  actor_profile_id: number | null
  actor_name: string
  comment: string
  created_at: string
}

export interface RequestDetail extends RequestSummary {
  fields: Array<{ code: string; title: string; kind: string; value: string }>
  title_label: string
  result_label: string
  resolution_comment: string
  attachments: RequestAttachment[]
  history: RequestHistoryItem[]
  can_manage: boolean
  can_withdraw: boolean
}

export interface RequestFilters {
  scope?: RequestScope | ''
  status?: RequestStatus | ''
  type?: string
  author_kind?: AuthorKind | ''
  search?: string
  created_from?: string
  created_to?: string
  limit?: number
  offset?: number
}

export interface RequestListResponse {
  items: RequestSummary[]
  total: number
  limit: number
  offset: number
  scope: RequestScope
  status_counts: Partial<Record<RequestStatus, number>>
}

export interface StatusChange {
  status: RequestStatus
  result_url?: string | null
  comment?: string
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

const BASE = '/api/requests'

export function getRequestTypes(): Promise<RequestTypesResponse> {
  return getJson<RequestTypesResponse>(`${BASE}/requests/types`)
}

export function getRequestsMeta(): Promise<RequestsMeta> {
  return getJson<RequestsMeta>(`${BASE}/requests/meta`)
}

export function listRequests(filters: RequestFilters = {}): Promise<RequestListResponse> {
  return getJson<RequestListResponse>(`${BASE}/requests${query({ ...filters })}`)
}

export function getRequest(id: number | string): Promise<RequestDetail> {
  return getJson<RequestDetail>(`${BASE}/requests/${id}`)
}

/** Подача заявки: поля вида, заголовок и файлы одной multipart-формой. */
export function createRequest(
  type: string,
  title: string,
  fields: Record<string, string>,
  files: File[],
): Promise<RequestDetail> {
  const body = new FormData()
  body.set('type', type)
  body.set('title', title)
  for (const [code, value] of Object.entries(fields)) body.set(code, value)
  for (const file of files) body.append('files', file, file.name)
  return postForm<RequestDetail>(`${BASE}/requests`, body)
}

export function changeRequestStatus(id: number | string, change: StatusChange): Promise<RequestDetail> {
  return postJson<RequestDetail>(`${BASE}/requests/${id}/status`, change)
}

export function withdrawRequest(id: number | string): Promise<RequestDetail> {
  return postJson<RequestDetail>(`${BASE}/requests/${id}/withdraw`)
}
