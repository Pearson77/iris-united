import { deleteJson, getJson, patchJson, postForm, postJson, putJson } from './client'

// Раздел «Инициативный студент» (proactive-students). Баллы за мероприятия,
// опросы за баллы из рассылок и подтверждённые достижения; рейтинг и категории активности за
// семестр; каталог призов. Сам обмен баллов на приз — заявка в requests-service
// (вид `prize_exchange`), здесь только каталог и остатки.

export type SemesterStatus = 'active' | 'closed'
export type AchievementStatus = 'pending' | 'approved' | 'rejected' | 'withdrawn'
export type PointSource = 'event' | 'survey' | 'achievement' | 'manual'
export type ReservationState = 'held' | 'committed' | 'released'

export interface Semester {
  id: number
  title: string
  starts_on: string
  ends_on: string
  status: SemesterStatus
  status_title: string
  closed_at: string | null
}

export interface ActivityLevel {
  id: number | null
  title: string
  min_points: number | null
  description: string
}

export interface AchievementCategory {
  scoring_kind: 'weighted' | 'subtypes' | 'manual'
  subtypes: AchievementSubtype[]
  code?: string | null
  id: number
  title: string
  description: string
  default_points: number | null
  is_active: boolean
  sort: number
}

export interface AchievementSubtype {
  code: string
  title: string
  points: number | null
}

export interface ProactiveMeta {
  activity_categories: string[]
  activity_classification: 'not_implemented'
  can_award_manually: boolean
  achievement_levels: AchievementCriterion[]
  involvements: AchievementCriterion[]
  can_participate: boolean
  can_review: boolean
  can_view_reports: boolean
  can_issue: boolean
  can_manage: boolean
  active_semester: Semester | null
  semesters: Semester[]
  levels: ActivityLevel[]
  categories: AchievementCategory[]
}

export interface AchievementCriterion {
  code: string
  title: string
  coefficient: number | null
}

export interface Balance {
  earned: number
  held: number
  spent: number
  available: number
}

export interface PointTransaction {
  source_url?: string
  id: number
  semester_id: number
  profile_id: number
  full_name: string
  study_group_title: string
  source: PointSource
  source_title: string
  source_ref: string
  points: number
  title: string
  comment: string
  actor_name: string
  created_at: string
}

export interface Reservation {
  id: number
  request_id: number
  semester_id: number
  prize_id: number
  prize_title: string
  quantity: number
  points: number
  state: ReservationState
  state_title: string
  created_at: string
  updated_at: string
}

export interface MyPoints {
  semester: Semester | null
  balance: Balance | null
  level: ActivityLevel | null
  next_level: ActivityLevel | null
  points_to_next_level: number | null
  place: number | null
  transactions: PointTransaction[]
  reservations: Reservation[]
}

export interface Standing {
  place: number
  profile_id: number
  full_name: string
  study_group_id: number | null
  study_group_title: string
  earned: number
  level_title: string
}

export interface GroupOption {
  id: number
  title: string
}

export interface RatingResponse {
  semester: Semester | null
  items: Standing[]
  total: number
  me: Standing | null
  groups: GroupOption[]
}

export interface AchievementAttachment {
  id: number
  file_name: string
  content_type: string
  size_bytes: number
  url: string
}

export interface AchievementSummary {
  scoring_mode: 'fixed' | 'weighted' | 'manual' | null
  subtype_code: string | null
  subtype_title: string
  base_points: number | null
  level_code: string | null
  level_title: string
  involvement_code: string | null
  involvement_title: string
  level_coefficient: number | null
  involvement_coefficient: number | null
  calculated_points: number | null
  id: number
  semester_id: number
  profile_id: number
  full_name: string
  study_group_title: string
  category_id: number | null
  category_title: string
  title: string
  activity_date: string | null
  status: AchievementStatus
  status_title: string
  awarded_points: number | null
  attachments_count: number
  created_at: string
  reviewed_at: string | null
}

export interface AchievementDetail extends AchievementSummary {
  description: string
  reviewer_name: string
  review_comment: string
  suggested_points: number | null
  attachments: AchievementAttachment[]
  can_review: boolean
  can_withdraw: boolean
}

export interface AchievementList {
  items: AchievementSummary[]
  total: number
  scope: 'mine' | 'all'
  status_counts: Partial<Record<AchievementStatus, number>>
  statuses: Array<{ code: AchievementStatus; title: string }>
}

export interface Prize {
  id: number
  title: string
  description: string
  price: number
  stock: number | null
  in_stock: boolean
  image_url: string | null
  is_active: boolean
  sort: number
}

export interface PrizeCatalog {
  items: Prize[]
  semester: Semester | null
  available: number | null
  exchange_open: boolean
}

export interface StudentCandidate {
  profile_id: number
  full_name: string
  study_group_id: number | null
  study_group_title: string
}

export interface StudentCard {
  all_time_earned?: number
  profile_id: number
  full_name: string
  study_group_title: string
  semester: Semester
  balance: Balance
  level: ActivityLevel | null
  transactions: PointTransaction[]
  reservations: Reservation[]
  achievements: AchievementSummary[]
}

export interface SemesterReport {
  semester: Semester | null
  items: Standing[]
  levels: Array<{ title: string; count: number }>
  groups: GroupOption[]
}

export interface ExportFile {
  file_name: string
  format: string
  content_base64: string
}

export interface SettingItem {
  key: string
  title: string
  value: number
  default: number
}

export interface TrackedEvent {
  event_id: number
  title: string
  held_on: string | null
  semester_id: number | null
  points: number | null
  effective_points: number
  participants_count: number
  updated_at: string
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

export const PROACTIVE_BASE = '/api/proactive'
const BASE = PROACTIVE_BASE

// --- Общее и мои баллы ---

export function getProactiveMeta(): Promise<ProactiveMeta> {
  return getJson<ProactiveMeta>(`${BASE}/meta`)
}

export function getMyPoints(semesterId?: number | null): Promise<MyPoints> {
  return getJson<MyPoints>(`${BASE}/me${query({ semester_id: semesterId })}`)
}

export function getRating(params: {
  semester_id?: number | null
  study_group_id?: number | null
  search?: string
  limit?: number
} = {}): Promise<RatingResponse> {
  return getJson<RatingResponse>(`${BASE}/rating${query(params)}`)
}

// --- Достижения ---

export function listAchievements(params: {
  scope?: 'mine' | 'all'
  status?: AchievementStatus | ''
  semester_id?: number | null
  search?: string
  limit?: number
  offset?: number
} = {}): Promise<AchievementList> {
  return getJson<AchievementList>(`${BASE}/achievements${query(params)}`)
}

export function getAchievement(id: number | string): Promise<AchievementDetail> {
  return getJson<AchievementDetail>(`${BASE}/achievements/${id}`)
}

export function createAchievement(form: {
  title: string
  description: string
  category_id: number | null
  subtype_code: string
  level_code: string
  involvement_code: string
  activity_date: string
  files: File[]
}): Promise<AchievementDetail> {
  const body = new FormData()
  body.set('title', form.title)
  body.set('description', form.description)
  if (form.category_id) body.set('category_id', String(form.category_id))
  if (form.subtype_code) body.set('subtype_code', form.subtype_code)
  body.set('level_code', form.level_code)
  body.set('involvement_code', form.involvement_code)
  if (form.activity_date) body.set('activity_date', form.activity_date)
  for (const file of form.files) body.append('files', file, file.name)
  return postForm<AchievementDetail>(`${BASE}/achievements`, body)
}

export function withdrawAchievement(id: number | string): Promise<AchievementDetail> {
  return postJson<AchievementDetail>(`${BASE}/achievements/${id}/withdraw`)
}

export function reviewAchievement(
  id: number | string,
  body: { decision: 'approve' | 'reject'; points?: number | null; comment?: string },
): Promise<AchievementDetail> {
  return postJson<AchievementDetail>(`${BASE}/achievements/${id}/review`, body)
}

// --- Каталог ---

export function getPrizeCatalog(includeInactive = false): Promise<PrizeCatalog> {
  return getJson<PrizeCatalog>(`${BASE}/prizes${query({ include_inactive: includeInactive })}`)
}

export interface PrizeInput {
  title: string
  description: string
  price: number
  stock: number | null
  is_active: boolean
  sort: number
}

export function createPrize(body: PrizeInput): Promise<Prize> {
  return postJson<Prize>(`${BASE}/prizes`, body)
}

export function updatePrize(id: number, body: Partial<PrizeInput>): Promise<Prize> {
  return patchJson<Prize>(`${BASE}/prizes/${id}`, body)
}

export function uploadPrizeImage(id: number, file: File): Promise<Prize> {
  const body = new FormData()
  body.set('file', file, file.name)
  return postForm<Prize>(`${BASE}/prizes/${id}/image`, body)
}

export function deletePrize(id: number): Promise<void> {
  return deleteJson<void>(`${BASE}/prizes/${id}`)
}

// --- Студенты и ручные начисления ---

export function searchStudents(fullName: string, groupTitle = ''): Promise<{ items: StudentCandidate[] }> {
  return getJson(`${BASE}/students/search${query({ full_name: fullName, group_title: groupTitle })}`)
}

export function getStudentCard(profileId: number | string, semesterId?: number | null): Promise<StudentCard> {
  return getJson<StudentCard>(`${BASE}/students/${profileId}${query({ semester_id: semesterId })}`)
}

export function awardPoints(body: {
  profile_id: number
  points: number
  title: string
  comment?: string
}): Promise<PointTransaction> {
  return postJson<PointTransaction>(`${BASE}/transactions`, body)
}

export function cancelAward(id: number): Promise<void> {
  return deleteJson<void>(`${BASE}/transactions/${id}`)
}

// --- Итоги ---

export function getSemesterReport(params: {
  semester_id?: number | null
  study_group_id?: number | null
  level?: string
} = {}): Promise<SemesterReport> {
  return getJson<SemesterReport>(`${BASE}/reports/semester${query(params)}`)
}

export function exportSemesterReport(params: {
  semester_id?: number | null
  study_group_id?: number | null
  level?: string
} = {}): Promise<ExportFile> {
  return getJson<ExportFile>(`${BASE}/reports/semester/export${query(params)}`)
}

// --- Настройки раздела ---

export function listCategories(): Promise<{ items: AchievementCategory[] }> {
  return getJson(`${BASE}/categories`)
}

export function createCategory(body: Omit<AchievementCategory, 'id' | 'code' | 'scoring_kind' | 'subtypes'>): Promise<AchievementCategory> {
  return postJson<AchievementCategory>(`${BASE}/categories`, body)
}

export function updateCategory(id: number, body: Partial<Omit<AchievementCategory, 'id' | 'code' | 'scoring_kind' | 'subtypes'>>): Promise<AchievementCategory> {
  return patchJson<AchievementCategory>(`${BASE}/categories/${id}`, body)
}

export function deleteCategory(id: number): Promise<void> {
  return deleteJson<void>(`${BASE}/categories/${id}`)
}

export function getSettings(): Promise<{ items: SettingItem[] }> {
  return getJson(`${BASE}/settings`)
}

export function saveSettings(values: Record<string, number>): Promise<{ items: SettingItem[] }> {
  return putJson(`${BASE}/settings`, { values })
}

export function openSemester(body: { title: string; starts_on: string; ends_on: string }): Promise<Semester> {
  return postJson<Semester>(`${BASE}/semesters`, body)
}

export function updateSemester(
  id: number,
  body: Partial<{ title: string; starts_on: string; ends_on: string }>,
): Promise<Semester> {
  return patchJson<Semester>(`${BASE}/semesters/${id}`, body)
}

export function closeSemester(id: number): Promise<Semester & { students: number }> {
  return postJson(`${BASE}/semesters/${id}/close`)
}

export function listTrackedEvents(semesterId?: number | null): Promise<{ items: TrackedEvent[]; default_points: number }> {
  return getJson(`${BASE}/events${query({ semester_id: semesterId })}`)
}

export function setEventPoints(eventId: number, points: number | null): Promise<TrackedEvent> {
  return putJson<TrackedEvent>(`${BASE}/events/${eventId}/points`, { points })
}

export function getStudentPointsSummary(profileIds: number[]) {
  return postJson<{ items: Array<{ profile_id: number; earned: number }> }>('/api/proactive/students/summary', { profile_ids: profileIds })
}
