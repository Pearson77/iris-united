// Мероприятия института из events-service.
//
// Русские подписи справочников (направленность, уровень, статус) приходят с
// бэкенда рядом с кодами: перечислять их здесь во второй раз значит однажды их
// рассогласовать.
import { deleteJson, getJson, postForm, postJson, putJson, patchJson } from './client'
import { eventUploadError } from './eventNews'

export type EventStatus = 'planned' | 'held' | 'closed' | 'cancelled'
export type ReviewStatus = '' | 'pending' | 'accepted' | 'rework'
export type DocumentKind = 'order' | 'order_draft' | 'participants' | 'memo' | 'other'
/** Распоряжение проходит через проект в Word и подпись, приказ приходит готовым. */
export type OrderType = 'directive' | 'decree'
/** Где распорядительный документ: нет, проект ждёт подписания, скан без реквизитов, готов. */
export type OrderStage = 'none' | 'draft' | 'unconfirmed' | 'done'
export type MatchStatus = 'matched' | 'ambiguous' | 'not_found' | 'manual'

export interface MissingArtifact {
  /** Вид документа либо `news_url` — ссылка на новость документом не является. */
  kind: DocumentKind | 'news_url'
  title: string
}

export interface DocumentaryEvidence {
  status: 'queued' | 'processing' | 'error' | 'confirmed' | 'needs_review'
  server_ai_verified?: boolean
  roles: string[]
  reasons: string[]
  source_pages: number[]
  subdivision_ids?: number[]
  participants?: number
  unresolved?: number
}

export interface EventDocument {
  scan_preview?: ScanPreview
  documentary_evidence?: DocumentaryEvidence
  reporting_evidence?: {
    status: 'confirmed' | 'stale'
    evidence_role?: ReportingEvidenceRole
    participants?: number
    confirmed_at?: string
    confirmed_by_name?: string
    coverage_subdivision_ids?: number[]
  }

  memo_confirmed?: boolean
  subdivision_ids?: number[]
  id: number
  kind: DocumentKind
  kind_title: string
  file_id: number | null
  file_name: string
  content_type: string
  size_bytes: number
  /** Ссылка на файл в cloud.mirea.ru — только у документов, загруженных туда. */
  cloud_url: string
  /** Куда вести за файлом: облако либо скачивание через events-service (S3). */
  url: string
  /** Вид распорядительного документа — только у `order` и `order_draft`. */
  order_type: OrderType | ''
  order_type_title: string
  /** Реквизиты распоряжения/приказа — подтверждённые человеком. */
  doc_number: string
  doc_title: string
  doc_date: string | null
  requisites_confirmed: boolean
  confirmed_by_name: string
  confirmed_at: string | null
  recognition_status: '' | 'pending' | 'done' | 'failed'
  /** Что прочитала нейросеть: окно подтверждения открывается с этими значениями. */
  recognition: Recognition | null
  uploaded_by_name: string
  uploaded_at: string | null
}

/** Подсказка нейросети по скану. `error` непустой — распознать не удалось. */
export interface ScanPreview {
  source: 'scan'; source_sha256?: string; source_pages?: number[]; event_title?: string;
  held_on?: string | null; held_on_quote?: string; departments?: string[]; student_rows?: number;
  participants?: Array<{ full_name: string; group_title: string; page?: number; quote?: string }>;
  identity_conflicts?: Array<{ field: string; scan?: string; card?: string; scan_value?: string; card_value?: string }>;
  missing_student_appendix?: boolean;
}
export interface Recognition {
  participants_source?: 'scan' | 'raw' | 'manual' | 'draft' | string
  scan_preview?: ScanPreview
  error: string
  auto_apply?: {
    status: 'applied' | 'needs_review' | 'pending_order' | 'preserved' | 'processing'
    reasons: string[]
  }
  /** Сопровождающие сотрудники из СЗ, не строки списка студентов. */
  companions?: Array<{ full_name: string; position: string; department: string }>
  accompanying_auto_apply?: {
    status: 'applied' | 'needs_review' | 'preserved'
    reasons: string[]
  }
  /** Распоряжение или приказ: номер и дата из шапки. */
  number?: string
  date?: string | null
  date_text?: string
  document_type?: string
  title?: string
  /** Служебная записка: строки таблицы участников с предложением матчинга. */
  participants?: RecognizedParticipant[]
  matching_available?: boolean
  /** Дата проведения мероприятия из текста записки. */
  held_on?: string | null
}

export interface RecognizedParticipant {
  memo_subdivision_id?: number | null
  memo_department?: string
  row_number: number
  /** Как написано в записке. */
  source_name: string
  source_group: string
  /** Как предлагает профиль (если сопоставился). */
  full_name: string
  group_title: string
  match_status: MatchStatus
  profile_id: number | null
  study_group_id: number | null
  candidates: ParticipantCandidate[]
}

export interface UploadResult {
  event: EventDetail
  document_id: number
  recognition: Recognition | null
}

export interface EventParticipant {
  source_full_name?: string
  participant_changed?: boolean
  source_study_group_id?: number | null
  source_study_group_title?: string
  group_source?: 'source' | 'missing' | 'manual_event' | 'profile_current'
  group_override_version?: string
  group_source_kind?: 'source' | 'manual' | 'document' | 'excel' | 'profile'
  event_group_status?: 'catalog' | 'text_only' | 'missing'
  id: number
  /** null — строку не удалось сопоставить с профилем. В подсчёт уникальных не идёт. */
  profile_id: number | null
  full_name: string
  study_group_id: number | null
  study_group_title: string
  match_status: MatchStatus
  source: 'import' | 'manual' | 'memo'
  row_number: number
}

export interface EventSummary {
  template_preparation?: { status: string; error?: string }
  curator_reporting_enabled?: boolean
  reporting_settings_version?: number
  can_manage_reporting?: boolean
  id: number
  title: string
  subdivision_ids?: number[]
  start_date?: string
  subdivisions?: Array<{ id: number; name: string; short_name: string }>
  templates?: Record<string, {
    file_id?: number; url?: string; filename?: string; version?: number; edit_url?: string
    retired?: boolean; signed_document_id?: number
    submitted_at?: string; submitted_by?: string; submitted_document_id?: number
    requisites_status?: string; requisites_error?: string; order_reference?: string
  }>
  subdivision_id: number | null
  subdivision_name: string
  direction: string
  direction_title: string
  level: string
  level_title: string
  level_rank: number
  period_text: string
  planned_from: string | null
  planned_to: string | null
  target_headcount: number
  /** Мероприятие по фундаментальной дисциплине — отметка кафедры в карточке. */
  is_fundamental: boolean
  industrial_partner: string
  venue: string
  responsible_profile_id: number | null
  responsible_name: string
  academic_year: string
  held_on: string | null
  historical_actual_dates?: { kind: 'single' | 'range' | 'disjoint'; dates: string[]; held_on_index: string } | null
  actual_dates_text?: string
  documentary_roster_complete?: boolean
  status: EventStatus
  status_title: string
  cancel_reason: string
  news_url: string
  order_stage: OrderStage
  cloud_folder_url: string
  review_status: ReviewStatus
  review_title: string
  review_comment: string
  reviewed_by_name: string
  reviewed_at: string | null
  /** Сколько артефактов собрано из четырёх и каких именно не хватает. */
  artifacts_required: number
  artifacts_present: number
  missing_artifacts: MissingArtifact[]
  participants_total: number
  participants_resolved: number
  participants_unresolved: number
}

export interface EventAccompanyingStaff {
  source?: 'scan' | 'card'
  needs_review?: boolean
  profile_id: number | null
  full_name: string
  position: string
  subdivision_id: number | null
  subdivision_name: string
}

export interface EventDetail extends EventSummary {
  /** Сотрудники, сопровождающие участников; отдельны от ответственного и студентов. */
  accompanying_staff?: EventAccompanyingStaff[]
  memo_coverage_complete?: boolean
  participant_candidates?: Record<string, ParticipantCandidate[]>
  documents: EventDocument[]
  participants: EventParticipant[]
  can_manage: boolean
  can_manage_plan: boolean
  can_review: boolean
}

export interface EventListResponse {
  allowed_subdivision_ids?: number[] | null
  items: EventSummary[]
  total: number
  limit: number
  offset: number
  scope: '' | 'own' | 'unit' | 'global'
  can_manage: boolean
  can_manage_plan: boolean
  can_review: boolean
}

export interface EventFilters {
  /** Only staff-activity projection; the general event catalog stays complete. */
  activity_projection?: boolean
  responsible_profile_id?: number
  academic_year?: string
  subdivision_id?: number | null
  status?: string
  review_status?: string
  direction?: string
  level?: string
  /** Строкой: `false` в query() означает «фильтр не задан», а здесь это значение. */
  is_fundamental?: '' | 'true' | 'false'
  search?: string
  incomplete_only?: boolean
  limit?: number
  offset?: number
  sort?: string
  sort_dir?: 'asc' | 'desc'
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

const BASE = '/api/events'

export function listEvents(filters: EventFilters = {}): Promise<EventListResponse> {
  return getJson(`${BASE}/events${query(filters as Record<string, unknown>)}`, { timeoutMs: 15000, skipServerErrorRedirect: true })
}

/** Перечень мероприятий в XLSX — под теми же фильтрами, что и список, без пагинации. */
export function exportEvents(filters: Omit<EventFilters, 'limit' | 'offset'> = {}): Promise<ExportPayload> {
  return postJson(`${BASE}/events/export${query(filters as Record<string, unknown>)}`)
}

export interface MonthlyEventExport extends ExportPayload {
  events_count: number
  excluded_count: number
  excluded_events: Array<{ event_id: number; title: string; reasons: string[] }>
  period_start: string
  period_end: string
}
export function exportMonthlyEvents(year: number,month: number,endYear?: number,endMonth?: number, uniqueOnly = false): Promise<MonthlyEventExport> {
  return postJson(`${BASE}/reports/monthly-export${query({year,month,end_year:endYear,end_month:endMonth,unique_only:uniqueOnly})}`)
}

export function getEvent(id: number): Promise<EventDetail> {
  return getJson(`${BASE}/events/${id}`)
}

export function prepareEventTemplates(id: number): Promise<EventDetail> {
  return postJson(BASE + '/events/' + id + '/templates/prepare')
}

export function submitOrderTemplate(id: number): Promise<EventDetail> {
  return postJson(BASE + '/events/' + id + '/templates/directive/submit')
}

export function createEvent(body: Partial<EventSummary>): Promise<EventDetail> {
  return postJson(`${BASE}/events`, body)
}

export interface EventCreateOptions {
  /** null — любая кафедра; массив — только перечисленные кафедры. */
  subdivision_ids: number[] | null
  default_subdivision_ids?: number[]
  directions: { value: string; label: string }[]
  levels: { value: string; label: string }[]
}

export function getEventCreateOptions(): Promise<EventCreateOptions> {
  return getJson(`${BASE}/events/create-options`)
}

export function updateEvent(id: number, body: Record<string, unknown>): Promise<EventDetail> {
  return putJson(`${BASE}/events/${id}`, body)
}

/** «Провести»: фактическая дата проведения. */
export function holdEvent(id: number, heldOn: string): Promise<EventDetail> {
  return postJson(`${BASE}/events/${id}/hold`, { held_on: heldOn })
}

export function cancelEvent(id: number, reason: string): Promise<EventDetail> {
  return postJson(`${BASE}/events/${id}/cancel`, { reason })
}

export function restoreEvent(id: number): Promise<EventDetail> {
  return postJson(`${BASE}/events/${id}/restore`, {})
}

/** Приёмка дирекцией. При возврате комментарий обязателен. */
export function reviewEvent(id: number, accepted: boolean, comment = ''): Promise<EventDetail> {
  return postJson(`${BASE}/events/${id}/review`, { accepted, comment })
}

export interface EventHistoryItem {
  id: number
  created_at: string | null
  action: string
  /** Готовая подпись действия («Загружен документ»); неизвестное — код как есть. */
  action_title: string
  summary: string
  actor_id: number | null
  /** ФИО из профиля, если его удалось найти; иначе то, что записано в журнале. */
  actor_name: string
}

/** История действий из журнала. `available: false` — журнал сейчас не ответил. */
export function getEventHistory(id: number): Promise<{ items: EventHistoryItem[]; available: boolean }> {
  return getJson(`${BASE}/events/${id}/history`, { skipServerErrorRedirect: true })
}

export function deleteEvent(id: number): Promise<void> {
  return deleteJson(`${BASE}/events/${id}`)
}

// --- документы -------------------------------------------------------------

export function uploadDocument(
  eventId: number,
  file: File,
  kind: DocumentKind,
  orderType?: OrderType,
): Promise<UploadResult> {
  const issue = eventUploadError([file])
  if (issue) return Promise.reject(new Error(issue))
  const form = new FormData()
  form.append('file', file)
  form.append('kind', kind)
  if (orderType) form.append('order_type', orderType)
  return postForm(`${BASE}/events/${eventId}/documents`, form)
}

/** Распознать загруженный скан ещё раз — без повторной загрузки файла. */
export function recognizeDocument(eventId: number, documentId: number): Promise<UploadResult> {
  return postJson(`${BASE}/events/${eventId}/documents/${documentId}/recognize`, {})
}

export type ReportingEvidenceRole = 'program' | 'theses' | 'participant_appendix' | 'report' | 'signed_memo' | 'other_report'
export interface ReportingEvidenceSnapshot {
  evidence_role?: ReportingEvidenceRole
  coverage_subdivision_ids?: number[]
  event_id: number
  document_id: number
  expected_event_fingerprint: string
  expected_roster_fingerprint: string
  expected_document_sha256: string
  participants: number
  unresolved: number
  subdivision_ids: number[]
}
export interface ReportingEvidenceConfirmation {
  evidence_role?: ReportingEvidenceRole
  coverage_subdivision_ids: number[]
  confirm_document_supports_event: true
  confirm_roster_is_actual: true
  note?: string
}
export function getReportingEvidence(eventId: number, documentId: number): Promise<ReportingEvidenceSnapshot> {
  return getJson(`${BASE}/events/${eventId}/documents/${documentId}/reporting-evidence`)
}
export function confirmReportingEvidence(
  eventId: number,
  documentId: number,
  snapshot: ReportingEvidenceSnapshot,
  body: ReportingEvidenceConfirmation,
): Promise<{ confirmation: { status: 'confirmed' | 'preserved'; document_id: number; participants: number }; event: EventDetail }> {
  return postJson(`${BASE}/events/${eventId}/documents/${documentId}/reporting-evidence`, {
    expected_event_fingerprint: snapshot.expected_event_fingerprint,
    expected_roster_fingerprint: snapshot.expected_roster_fingerprint,
    expected_document_sha256: snapshot.expected_document_sha256,
    ...body,
  })
}

/** Номер и дата распоряжения/приказа, проверенные человеком. */
export function confirmRequisites(
  eventId: number,
  documentId: number,
  body: { doc_number: string; doc_date: string; doc_title?: string; order_type?: OrderType },
): Promise<EventDetail> {
  return putJson(`${BASE}/events/${eventId}/documents/${documentId}/requisites`, body)
}

export interface MemoParticipantRow {
  memo_subdivision_id?: number | null
  memo_department?: string
  full_name: string
  group_title: string
  profile_id: number | null
  study_group_id: number | null
  match_status: MatchStatus | ''
}

/** Подтверждает вклад этой записки, сохраняя остальных участников мероприятия. */
export function confirmMemoParticipants(
  eventId: number,
  documentId: number,
  rows: MemoParticipantRow[],
  heldOn: string | null = null,
  subdivisionIds: number[] = [],
): Promise<EventDetail> {
  // Дату сервер применит, только если мероприятие ещё не проведено.
  return postJson(`${BASE}/events/${eventId}/documents/${documentId}/participants`, {
    rows,
    held_on: heldOn || null,
    subdivision_ids: subdivisionIds,
  })
}

export function deleteDocument(eventId: number, documentId: number): Promise<EventDetail> {
  return deleteJson(`${BASE}/events/${eventId}/documents/${documentId}`)
}

// --- участники -------------------------------------------------------------

export interface ParticipantCandidate {
  profile_id: number
  full_name: string
  study_group_id: number | null
  study_group_title: string
}

export interface ParticipantListResponse {
  items: EventParticipant[]
  total: number
  resolved: number
  unresolved: EventParticipant[]
}

export interface ParticipantImportResult {
  rows_total: number
  stored: number
  resolved: number
  duplicates_dropped: number
  matching_available: boolean
  candidates: Record<string, ParticipantCandidate[]>
  event: EventDetail
}

export function participantsTemplateUrl(eventId: number): string {
  return `${BASE}/events/${eventId}/participants/template`
}

export function importParticipants(eventId: number, file: File): Promise<ParticipantImportResult> {
  const issue = eventUploadError([file])
  if (issue) return Promise.reject(new Error(issue))
  const form = new FormData()
  form.append('file', file)
  return postForm(`${BASE}/events/${eventId}/participants/import`, form)
}

export function listParticipants(eventId: number): Promise<ParticipantListResponse> {
  return getJson(`${BASE}/events/${eventId}/participants`)
}

export function addParticipant(
  eventId: number,
  fullName: string,
  groupTitle: string,
): Promise<EventParticipant> {
  return postJson(`${BASE}/events/${eventId}/participants`, {
    full_name: fullName,
    group_title: groupTitle,
  })
}

export function resolveParticipant(
  eventId: number,
  participantId: number,
  body: Record<string, unknown>,
): Promise<EventParticipant> {
  return putJson(`${BASE}/events/${eventId}/participants/${participantId}`, body)
}

export function removeParticipant(eventId: number, participantId: number): Promise<void> {
  return deleteJson(`${BASE}/events/${eventId}/participants/${participantId}`)
}

/** Удаляет выбранных участников одним запросом; в ответе — обновлённая карточка. */
export function removeParticipants(eventId: number, ids: number[]): Promise<EventDetail> {
  return postJson(`${BASE}/events/${eventId}/participants/delete`, { ids })
}

/** Участники мероприятия в XLSX: №, ФИО, Группа, Сопоставление. */
export function exportParticipants(eventId: number): Promise<ExportPayload> {
  return postJson(`${BASE}/events/${eventId}/participants/export`)
}

// --- план ------------------------------------------------------------------

export interface PlanImportRow {
  row_number: number
  title: string
  subdivision_name: string
  subdivision_id: number | null
  direction: string
  level: string
  period_text: string
  planned_from: string | null
  planned_to: string | null
  target_headcount: number
  responsible_name: string
  academic_year: string
  outcome: 'created' | 'updated' | 'skipped'
  issues: string[]
}

export interface PlanImportResult {
  dry_run: boolean
  academic_year: string
  file_name: string
  rows_total: number
  created: number
  updated: number
  skipped: number
  issues_total: number
  directory_warning: string
  rows: PlanImportRow[]
}

export function importPlan(file: File, dryRun: boolean, academicYear: string): Promise<PlanImportResult> {
  const form = new FormData()
  form.append('file', file)
  form.append('dry_run', String(dryRun))
  form.append('academic_year', academicYear)
  return postForm(`${BASE}/plan/import`, form)
}

// --- отчёты ----------------------------------------------------------------

export interface Overview {
  academic_year: string
  scope: string
  events_planned: number
  events_held: number
  events_closed: number
  events_accepted: number
  events_cancelled: number
  unique_students: number
  unresolved_rows: number
  participations: number
  target_headcount: number
  overdue_documents: number
  overdue_plan: number
  /** Проекты распоряжений, которые ждут подписания и регистрации. */
  awaiting_signature: number
  review_pending: number
  review_rework: number
}

export interface SubdivisionStat {
  subdivision_id: number | null
  subdivision_name: string
  events_total: number
  events_held: number
  events_closed: number
  events_accepted: number
  events_major: number
  participations: number
  target_headcount: number
  unique_students: number
  /** null — целевая численность не указана, доля неопределена. */
  plan_ratio: number | null
  closed_ratio: number
}

export interface ParticipationRow {
  full_name: string
  study_group_title: string
  profile_id: number | null
  resolved: boolean
  event_id: number
  event_title: string
  subdivision_name: string
  held_on: string
  news_url: string
  memo_url: string
  order_type_title: string
  order_number: string
  order_date: string
}

export interface StudentRow {
  profile_id: number
  full_name: string
  study_group_title: string
  events_count: number
  events: { event_id: number; title: string; held_on: string }[]
}

export interface OverdueDocumentRow {
  event_id: number
  title: string
  subdivision_name: string
  responsible_name: string
  responsible_profile_id: number | null
  held_on: string
  days_since: number
  missing: string[]
}

export interface OverduePlanRow {
  event_id: number
  title: string
  subdivision_name: string
  responsible_name: string
  responsible_profile_id: number | null
  period_text: string
  planned_to: string
}

export interface AwaitingSignatureRow {
  event_id: number
  title: string
  subdivision_name: string
  responsible_name: string
  responsible_profile_id: number | null
  draft_document_id: number
  draft_uploaded_at: string
  planned_from: string
}

export interface CompletenessResponse {
  academic_year: string
  grace_days: number
  overdue_documents: OverdueDocumentRow[]
  overdue_plan: OverduePlanRow[]
  awaiting_signature: AwaitingSignatureRow[]
  missing_counts: Record<string, number>
}

export function getOverview(academicYear = '', subdivisionId?: number | null): Promise<Overview> {
  return getJson(`${BASE}/stats/overview${query({ academic_year: academicYear, subdivision_id: subdivisionId })}`)
}

export function getSubdivisionStats(academicYear = ''): Promise<{ items: SubdivisionStat[]; total: number }> {
  return getJson(`${BASE}/stats/subdivisions${query({ academic_year: academicYear })}`)
}

export function getBreakdown(
  by: 'direction' | 'level',
  academicYear = '',
): Promise<{ items: { code: string; title: string; events_total: number; participations: number; unique_students: number }[] }> {
  return getJson(`${BASE}/stats/breakdown${query({ by, academic_year: academicYear })}`)
}

export function getCompleteness(academicYear = '', subdivisionId?: number | null): Promise<CompletenessResponse> {
  return getJson(
    `${BASE}/stats/completeness${query({ academic_year: academicYear, subdivision_id: subdivisionId })}`,
    { timeoutMs: 15000, skipServerErrorRedirect: true },
  )
}

export function getParticipationReport(
  academicYear = '',
): Promise<{ academic_year: string; total: number; unresolved: number; items: ParticipationRow[] }> {
  return getJson(`${BASE}/reports/participation${query({ academic_year: academicYear })}`)
}

export function getStudentsReport(
  academicYear = '',
): Promise<{ academic_year: string; total: number; unresolved_rows: number; items: StudentRow[] }> {
  return getJson(`${BASE}/reports/students${query({ academic_year: academicYear })}`)
}

export interface ExportPayload {
  report_type: string
  format: string
  academic_year: string
  file_name: string
  created_at: string
  content_base64: string
}

export function exportReport(
  report: 'participation' | 'students' | 'subdivisions' | 'events',
  academicYear = '',
): Promise<ExportPayload> {
  return postJson(`${BASE}/exports/${report}${query({ academic_year: academicYear })}`)
}

/** Group correction belongs only to the event participation row. */
export function getEventParticipantGroupCatalog(eventId: number): Promise<{ items: Array<{ id: number; title: string }> }> {
  return getJson(`${BASE}/events/${eventId}/participants/group-catalog`)
}
export function patchEventParticipantGroup(eventId: number, participantId: number, body: {
  expected_version: string; mode: 'manual' | 'profile_current' | 'profile_verified' | 'reset'; group_id?: number | null; group_title?: string; full_name?: string; confirm_same_student?: boolean; source_note?: string
}): Promise<{ changed: boolean; participant: EventParticipant; event: EventDetail }> {
  return patchJson(`${BASE}/events/${eventId}/participants/${participantId}/group`, body)
}


export interface ExcelRosterProfile { profile_id: number; full_name: string; study_group_id: number | null; study_group_title: string }
export interface ExcelRosterRow { row_number: number; original_full_name: string; original_group_title: string; original_group_id: number | null; historical?: boolean; historical_group_priority?: boolean; source_cohort_future?: boolean; temporal_warning?: string; suggestion: ExcelRosterProfile | null; candidates: ExcelRosterProfile[]; status: string }
export interface ExcelRosterPreview { token: string; version: number; source: { filename: string; sha256: string; rows: number }; rows: ExcelRosterRow[]; matching_available: boolean }
export interface ExcelRosterDecision { row_number: number; action: 'base' | 'manual' | 'original'; profile_id?: number; full_name?: string; group_title?: string }
export function previewExcelRoster(eventId: number, file: File): Promise<ExcelRosterPreview> {
  const issue = eventUploadError([file])
  if (issue) return Promise.reject(new Error(issue))
  const form = new FormData(); form.append('file', file)
  return postForm(`${BASE}/events/${eventId}/student-selection/excel-preview`, form)
}
export function confirmExcelRoster(eventId: number, body: { token: string; expected_version: number; memo_subdivision_id: number; rows: ExcelRosterDecision[] }): Promise<{ version: number }> {
  return postJson(`${BASE}/events/${eventId}/student-selection/excel-confirm`, body)
}


export interface DraftReportingPreview {
  source?: 'draft'; evidence_role?: string;
  event_id: number; document_id: number; expected_selection_version: number; expected_draft_fingerprint: string; expected_document_sha256: string;
  coverage_subdivision_ids: number[]; participants: number;
  rows: Array<{ full_name: string; study_group_title: string; original_full_name: string; original_group_title: string }>;
}
export const getDraftReportingPreview = (eventId: number, documentId: number): Promise<DraftReportingPreview> => getJson(`${BASE}/events/${eventId}/student-selection/reporting-fallback/${documentId}`)
export const confirmDraftReporting = (eventId: number, documentId: number, body: Omit<DraftReportingPreview, 'event_id' | 'document_id' | 'participants' | 'rows' | 'source' | 'evidence_role'> & { evidence_role?: string; confirm_document_supports_event: true; confirm_roster_is_actual: true }): Promise<unknown> => postJson(`${BASE}/events/${eventId}/student-selection/reporting-fallback/${documentId}`, body)

export interface EventParticipationPoints { event_id: number; points: number | null; effective_points: number; default_points: number; locked: boolean; lock_reason: string; version: string }
export function saveEventReportingSettings(id: number, enabled: boolean, expectedVersion: number): Promise<EventDetail> { return patchJson(`${BASE}/events/${id}/reporting-settings`, { curator_reporting_enabled: enabled, expected_version: expectedVersion }) }
export function getEventParticipationPoints(id: number): Promise<EventParticipationPoints> { return getJson(`${BASE}/events/${id}/participation-points`, { skipServerErrorRedirect: true }) }
export function saveEventParticipationPoints(id: number, points: number | null, expectedVersion: string): Promise<EventParticipationPoints> { return putJson(`${BASE}/events/${id}/participation-points`, { points, expected_version: expectedVersion }) }

