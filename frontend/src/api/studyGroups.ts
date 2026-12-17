// Учебные группы направления и их кураторы из users-service.
import { getJson, postJson, putJson } from './client'
import type { DownloadPayload } from '@/utils/downloads'

export interface StudyGroupCurator {
  id: number
  full_name: string
}

export interface StudyGroup {
  id: number
  title: string
  slug: string
  direction_id: number
  direction_name: string | null
  direction_code: string | null
  profile_id: number | null
  profile_name: string | null
  subdivision_id: number | null
  subdivision_name: string | null
  /** Курс обучения (1..N); null — неизвестен. */
  course: number | null
  /** Уровень образования: 'bachelor' | 'master' | 'specialist' | 'postgraduate' | ''. */
  education_level: string
  /**
   * Ссылка-приглашение в чат группы в MAX. Это не привязанная к группе беседа из
   * sender-service: та существует только там, где уже есть бот, а ссылку бот
   * отправляет первокурснику в конце опроса и подставляет в рассылки как
   * `{chat_link}`. Пустая строка — ссылки нет.
   */
  max_chat_link: string
  mailing_email: string
  /** Broadcast-only policy; records remain available in the general directory. */
  broadcast_eligible?: boolean
  broadcast_ineligibility_reason?: string
  reference_notes: string
  /** Кураторы-преподаватели. Интерфейс берёт отсюда «куратора группы». */
  curators: StudyGroupCurator[]
  /**
   * Кураторы-студенты — «младшие» кураторы группы. Связь в БД у них та же
   * (`curator_groups`), разводит их роль человека, поэтому и в выдаче они
   * отдельным списком: иначе студент занял бы место преподавателя в
   * `curators[0]`.
   */
  student_curators: StudyGroupCurator[]
  /** Староста группы — студент из её состава; null, если не назначен. */
  headman: StudyGroupCurator | null
}

/** Студент в составе группы (срезанный профиль без учётных данных). */
export interface StudyGroupStudent {
  id: number
  full_name: string
  surname: string
  first_name: string
  patronymic: string
  // Временно всегда пуст: сокрытие персональных данных (`config/privacy.ts` и
  // `USERS_HIDE_PERSONAL_FIELDS`). Колонки с ним в составе группы тоже нет.
  personal_number: string
  is_active: boolean
  /** Привязан ли хотя бы один мессенджер (MAX или Telegram) — достижим ли рассылкой. */
  has_bot: boolean
  is_headman: boolean
}

export interface StudyGroupPayload {
  title: string
  direction_id: number
  profile_id?: number | null
  slug?: string
  /**
   * Кураторы-преподаватели: список заменяет прежний целиком. Кураторов-студентов
   * тут нет — у них своё поле; вид, которого в payload нет, сервер переносит из
   * текущего состава, а пустой список снимает назначение.
   */
  curator_ids?: number[]
  /** Кураторы-студенты. Отдельный список по той же логике, что и `curator_ids`. */
  student_curator_ids?: number[]
  course?: number | null
  education_level?: string
  /** Ссылка на чат группы в MAX; пустая строка снимает её, отсутствие поля — оставляет. */
  max_chat_link?: string
  mailing_email?: string
  reference_notes?: string
  /** null снимает назначение; отсутствие поля оставляет текущего старосту. */
  headman_profile_id?: number | null
}

export interface StudyGroupsQuery {
  directionId?: number
  /** Без limit сервер отдаёт весь доступный список — на этом держится кеш структуры. */
  limit?: number
  offset?: number
}

/** `total` — размер выборки в области доступа пользователя, до применения limit. */
export async function fetchStudyGroups(
  query: StudyGroupsQuery = {},
): Promise<{ items: StudyGroup[]; total: number }> {
  const params = new URLSearchParams()
  if (query.directionId != null) params.set('direction_id', String(query.directionId))
  if (query.limit != null) params.set('limit', String(query.limit))
  if (query.offset) params.set('offset', String(query.offset))
  const suffix = params.size ? `?${params}` : ''
  return getJson(`/api/users/study-groups${suffix}`)
}

/** Состав группы. Отдельно от `/profiles?study_group_id=`: тот эндпоинт закрыт
 *  правами управления людьми, а карточка группы открыта всем, кто видит структуру. */
export async function fetchStudyGroupStudents(id: number): Promise<{ items: StudyGroupStudent[] }> {
  return getJson(`/api/users/study-groups/${id}/students`)
}

/** Список группы одним XLSX: № по порядку, ФИО, вид затрат и одинаковые для всех
 *  строк группа, направление, кафедра и курс. Права — те же, что и у состава. */
export async function exportStudyGroupStudents(id: number): Promise<DownloadPayload> {
  return postJson(`/api/users/study-groups/${id}/students/export`)
}

/** Перечень групп одним XLSX. Фильтры и сортировка перечня клиентские, поэтому
 *  передаём id видимых строк в порядке таблицы; группы вне области доступа
 *  сервер отбрасывает сам. */
export async function exportStudyGroups(ids: number[]): Promise<DownloadPayload> {
  return postJson('/api/users/study-groups/export', { ids })
}

export async function createStudyGroup(data: StudyGroupPayload): Promise<StudyGroup> {
  return postJson('/api/users/study-groups', data)
}

export async function updateStudyGroup(id: number, data: Partial<StudyGroupPayload>): Promise<StudyGroup> {
  return putJson(`/api/users/study-groups/${id}`, data)
}

