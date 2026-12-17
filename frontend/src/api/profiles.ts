// Профили людей (включая бот-студентов без логина) — users-service. Область каждой
// операции определяет бэкенд по правам и подразделениям вызывающего; фронт лишь не
// показывает того, что заведомо недоступно.
import { deleteJson, deleteJsonWithBody, getJson, patchJson, postForm, postJson, putJson } from './client'
import type { DownloadPayload } from '@/utils/downloads'
import type { AcademicMetrics } from './academicStatistics'

export interface ProfilePermissions {
  direct_permissions: string[]
  denied_permissions: string[]
  inherited_permissions: string[]
  effective_permissions: string[]
}

export function fetchProfilePermissions(id: number): Promise<ProfilePermissions> {
  return getJson(`/api/users/profiles/${id}/permissions`)
}

export function updateProfilePermissions(id: number, permissions: string[], denied_permissions: string[]): Promise<ProfilePermissions> {
  return putJson(`/api/users/profiles/${id}/permissions`, { permissions, denied_permissions })
}

export interface ProfileRoleRef {
  id: number
  code: string
  name: string
  display_order?: number
}

export interface ProfileSubdivisionRef {
  id: number
  name: string
  type: string
}

export interface ProfileStudyGroupRef {
  id: number
  title: string
  direction_id: number
}

// Контактные данные профиля (почты и телефоны). `type` — 'email' | 'phone'.
export type ContactType = 'email' | 'phone' | 'telegram' | 'vk'

// Вид затрат обучающегося. Коды латиницей — как они лежат в БД; русские подписи
// собирает `utils/fundingType`. Пустая строка — не студент либо вид затрат неизвестен.
export type FundingType = 'budget' | 'contract'

export interface ProfileContact {
  id: number
  type: ContactType
  value: string
  email_kind?: 'work' | 'personal'
}

// То, что отправляется при сохранении: без id (сервер пересоздаёт контакты).
export interface ContactInput {
  type: ContactType
  value: string
}

export interface ProfileAcademicStatistics {
  metrics: AcademicMetrics | null
  initiative_points: number | null
}

export interface Profile {
  /** Included only when requested; unavailable academic data stays null. */
  academic_statistics?: ProfileAcademicStatistics | null
  staff_appointments?: Array<{ subdivision_id: number; subdivision_name: string; subdivision_type: string; position: string }>
  id: number
  surname: string
  first_name: string
  patronymic: string
  full_name: string
  // Идентификаторы мессенджеров — BIGINT. API отдаёт их строками, чтобы браузер
  // не округлял 64-битные значения при разборе JSON.
  max_user_id: string | null
  telegram_user_id: string | null
  is_active: boolean
  // Ссылка на аватар или null. Всегда ведёт в users-service, а не в S3: бакет
  // приватный, и кому видно фото — решает ViewScope на бэкенде. В ссылке есть
  // `?v=<id файла>`, поэтому после замены аватара браузер сразу видит новый.
  avatar_url: string | null
  highest_role: string | null
  roles: ProfileRoleRef[]
  // Видны ли роли вызывающему. Роли — сведение о человеке, а не о его учётной
  // записи, поэтому они идут под правом ВИДЕТЬ карточку (`profiles.view.*`), а
  // не управлять ей: куратору роли коллег по кафедре открыты. Флаг отличает
  // «ролей не назначено» от «вам не видно» — без него карточка писала первое
  // там, где верно второе.
  roles_visible: boolean
  permissions: string[]
  subdivisions: ProfileSubdivisionRef[]
  subdivision_ids: number[]
  // Временно всегда пуст: сокрытие персональных данных (`config/privacy.ts` и
  // `USERS_HIDE_PERSONAL_FIELDS` на бэкенде). Ключ остался в схеме, чтобы возврат
  // не требовал правок контракта.
  contacts: ProfileContact[]
  // Ссылка на личную папку человека во внешнем облаке (у кураторов — папка с
  // документами по их группам). Пустая строка — папки нет ИЛИ поле не видно:
  // бэкенд отдаёт его под той же маской, что и данные учётки (`account_visible`).
  personal_folder_url: string
  // Данные обучающегося из учебных ведомостей. Бэкенд отдаёт их под той же маской,
  // что и контакты (`contacts_visible`): пустые значения здесь означают либо «не
  // заполнено», либо «вам не видно» — различать помогает тот же флаг.
  // Дата рождения возвращается только по объектным правам на контакты;
  // личный номер остаётся под общей настройкой сокрытия персональных данных.
  birth_date: string | null
  birthday_greetings_enabled?: boolean | null
  can_edit_birthday_greetings?: boolean
  personal_number: string
  funding_type: FundingType | ''
  study_group_id: number | null
  study_group: ProfileStudyGroupRef | null
  current_study_groups?: (ProfileStudyGroupRef & { subdivision_id: number | null })[]
  has_account: boolean
  username: string | null
  account_active: boolean | null
  // Последний заход на сайт (вход по паролю ИЛИ обновление сессии из браузера) в
  // ISO-8601. `null` — либо учётка есть, но в портал ещё не входили, либо поле не
  // видно: отличает всё тот же `account_visible`. Показывать — `lastLoginLabel`.
  last_login_at: string | null
  // Были ли вообще заполнены четыре поля выше. Бэкенд отдаёт служебные данные учётки
  // только тем, кто вправе управлять этим человеком; для остальных они пустые, и
  // без этого флага «нет учётной записи» было бы не отличить от «вам не видно».
  account_visible: boolean
  // Привязан ли мессенджер. Сами идентификаторы — технические и видны только
  // системному администратору, а факт привязки нужен всем, кто управляет доступом:
  // по нему видно, зарегистрирован человек в боте или ему нужна ссылка. `null` —
  // поле закрыто той же маской, что и данные учётки (`account_visible`).
  has_max_binding: boolean | null
  has_telegram_binding: boolean | null
  max_profile_available: boolean
  // Можно ли править ЭТОТ профиль. Считает бэкенд: у руководителя кафедры право
  // упирается не только в подразделение, но и в ранг ролей, а этого фронтенд
  // знать не может. `null` — признак не пришёл (старый ответ или внутренний
  // вызов), тогда решение остаётся за общим правом.
  can_edit: boolean | null
}

export interface ProfilePayload {
  surname?: string
  first_name?: string
  patronymic?: string
  full_name?: string
  role_ids?: number[]
  // Начальные подразделения СОЗДАВАЕМОГО профиля. В `PUT /profiles/{id}` этого поля
  // нет — уже существующие memberships меняются только link-операциями ниже.
  subdivision_ids?: number[]
  // Пока действует сокрытие персональных данных, формы это поле не отправляют, а
  // бэкенд его игнорирует: пустой список стёр бы контакты в БД.
  contacts?: ContactInput[]
  // Пустая строка стирает ссылку на папку, отсутствие поля сохраняет текущую.
  personal_folder_url?: string
  // `null` стирает дату рождения, отсутствие поля сохраняет её; у номера и вида
  // затрат ту же роль играет пустая строка. Дату и номер формы сейчас не шлют —
  // см. комментарий у `contacts` выше.
  birth_date?: string | null
  personal_number?: string
  funding_type?: FundingType | ''
  study_group_id?: number | null
  is_active?: boolean
}

export interface MessengerBindingPayload {
  // `null` отвязывает мессенджер, а отсутствие поля сохраняет текущее значение.
  // Непустое значение отправляется десятичной строкой без преобразования в Number:
  // MAX использует int64, который может быть больше Number.MAX_SAFE_INTEGER.
  max_user_id?: string | null
  telegram_user_id?: string | null
}

/** `staff` — есть служебная роль; `student` — только учебная группа и/или роль `student`. */
export type ProfileKind = 'staff' | 'student'
export type ProfileSort = 'full_name' | 'position' | 'group'

// Фильтры справочника принимают одно значение или список (множественный выбор
// в фильтрах таблицы): подходит профиль с любым из значений. Пустой список —
// «ничего не выбрано», его клиент сюда не передаёт, а сразу показывает пустую
// таблицу. Вид затрат «не указан» передаётся маркером FUNDING_NOT_SET.
export const FUNDING_NOT_SET = 'none'

export interface ProfileFilters {
  role?: string | string[]
  subdivision_id?: number | number[]
  study_group_id?: number | number[]
  direction_id?: number | number[]
  funding_type?: string | string[]
  kind?: ProfileKind
  /**
   * Только обучающиеся групп, которые курирует сам вызывающий. Список групп
   * берёт бэкенд из контекста доступа — клиент их не присылает.
   */
  curated?: boolean
  /** Opt in to batched academic metrics and initiative totals for this page. */
  include_academic?: boolean
  search?: string
  sort?: ProfileSort
  order?: 'asc' | 'desc'
  /** Без `limit` сервер отдаёт всю выборку — на этом держатся внутренние вызовы. */
  limit?: number
  offset?: number
}

/** `total` — размер всей выборки под теми же условиями, до применения `limit`. */
export interface ProfilePage {
  items: Profile[]
  total: number
}

/**
 * Варианты выпадающих фильтров справочника. Считаются по всей области доступа,
 * а не по загруженной странице: иначе фильтр «Все роли» сузился бы до ролей
 * двадцати пяти человек, попавших на экран.
 */
export interface ProfileFilterFacets {
  roles: { code: string; name: string }[]
  subdivision_ids: number[]
}

export type ProfileExportKind = 'employees' | 'students'

/**
 * Что выгружать. Ровно одно из двух: `profile_ids` — точечная выборка,
 * `filters` — всё, что нашёл фильтр. Второй вариант появился вместе с серверной
 * пагинацией: на клиенте остаётся только текущая страница, и собрать «все
 * отфильтрованные строки» может лишь сервер.
 */
export interface ProfileExportPayload {
  kind: ProfileExportKind
  fields: string[]
  profile_ids?: number[]
  filters?: Omit<ProfileFilters, 'kind' | 'limit' | 'offset'>
  /**
   * Сбросить пароли выгружаемых сотрудников и добавить логин с паролем в файл.
   * Только для `kind: 'employees'` и только администратору — решает бэкенд,
   * здесь поле просто не отправляется, если режим выключен.
   */
  reset_passwords?: boolean
}

export interface AuditActor {
  id: number
  full_name: string
  max_user_id: number | null
  telegram_user_id: number | null
}

export async function fetchAuditActors(): Promise<{ items: AuditActor[] }> {
  return getJson('/api/users/profiles/audit-actors')
}

// Разделение профилей на «студентов» (пользователи бота) и «сотрудников» для
// справочников Орг. структуры. Профиль скрывается из списка сотрудников только
// если он ЧИСТЫЙ студент — то есть не имеет ни одной «служебной» роли. Наличие
// учебной группы или авто-роли `student` само по себе НЕ скрывает человека,
// у которого есть ещё и штатная роль: студент-бота, которого позже сделали
// куратором/сотрудником (получил несколько ролей), сохраняет роль `student`,
// но должен отображаться среди сотрудников.
export function isStudentProfile(p: Profile): boolean {
  const hasStaffRole = p.roles.some((r) => r.code !== 'student')
  if (hasStaffRole) return false
  return p.study_group_id != null || p.roles.some((r) => r.code === 'student')
}

function profileParams(filters: ProfileFilters): URLSearchParams {
  const params = new URLSearchParams()
  const appendList = (key: string, value: string | number | (string | number)[] | undefined) => {
    for (const item of Array.isArray(value) ? value : value == null || value === '' ? [] : [value]) {
      params.append(key, String(item))
    }
  }
  appendList('role', filters.role)
  appendList('subdivision_id', filters.subdivision_id)
  appendList('study_group_id', filters.study_group_id)
  appendList('direction_id', filters.direction_id)
  appendList('funding_type', filters.funding_type)
  if (filters.kind) params.set('kind', filters.kind)
  if (filters.curated) params.set('curated', 'true')
  if (filters.include_academic) params.set('include_academic', 'true')
  if (filters.search?.trim()) params.set('search', filters.search.trim())
  if (filters.sort) params.set('sort', filters.sort)
  if (filters.order) params.set('order', filters.order)
  if (filters.limit != null) params.set('limit', String(filters.limit))
  if (filters.offset) params.set('offset', String(filters.offset))
  return params
}

export async function fetchProfiles(filters: ProfileFilters = {}): Promise<ProfilePage> {
  const query = profileParams(filters).toString()
  return getJson(`/api/users/profiles${query ? `?${query}` : ''}`)
}

export async function fetchProfileFilters(kind?: ProfileKind): Promise<ProfileFilterFacets> {
  const query = kind ? `?kind=${kind}` : ''
  return getJson(`/api/users/profiles/filters${query}`)
}

export async function exportProfiles(data: ProfileExportPayload): Promise<DownloadPayload> {
  return postJson('/api/users/profiles/export', data)
}

export async function fetchProfile(id: number): Promise<Profile> {
  return getJson(`/api/users/profiles/${id}`)
}

export function updateBirthdayGreetings(id: number, enabled: boolean): Promise<{
  profile_id: number
  birthday_greetings_enabled: boolean
}> {
  return patchJson(`/api/users/profiles/${id}/birthday-greetings`, { enabled })
}

/**
 * Один вопрос опроса поступивших и ответ на него. Отдаются все вопросы, включая те,
 * до которых человек ещё не дошёл (`answered: false`) — так видно, где он остановился.
 * Пропуск (`skipped`) — это отдельное «не захотел отвечать», а не пустой ответ.
 */
export interface SurveyAnswer {
  question_id: string
  question: string
  multiple: boolean
  answered: boolean
  skipped: boolean
  /** Ответ на вопрос со свободным текстом. */
  text: string
  /** Подписи выбранных вариантов — у вопросов с чекбоксами. */
  options: string[]
}

export interface ProfileSurvey {
  items: SurveyAnswer[]
  answered_count: number
  total: number
}

export async function fetchProfileSurvey(id: number): Promise<ProfileSurvey> {
  return getJson(`/api/users/profiles/${id}/survey`)
}

// Собственный профиль текущего пользователя. В отличие от `/profiles/{id}` (управление
// людьми, требует `profiles.view.*`), доступен любому авторизованному — им пользуются
// страницы раздела «Личный кабинет».
export async function fetchMyProfile(): Promise<Profile> {
  return getJson('/api/users/me/profile')
}

export async function createProfile(data: ProfilePayload): Promise<Profile> {
  return postJson('/api/users/profiles', data)
}

export async function updateProfile(id: number, data: ProfilePayload): Promise<Profile> {
  return putJson(`/api/users/profiles/${id}`, data)
}

/**
 * Изменить технические идентификаторы мессенджеров.
 *
 * Они намеренно не входят в общий `PUT /profiles/{id}`: отдельный эндпоинт
 * разрешён только системному администратору и различает `null` и отсутствие поля.
 */
export async function updateMessengerBindings(id: number, data: MessengerBindingPayload): Promise<Profile> {
  return putJson(`/api/users/profiles/${id}/messenger-bindings`, data)
}

/**
 * Заменить RBAC-роли профиля. Роли намеренно не входят в `PUT /profiles/{id}`:
 * у назначения ролей отдельные права и проверки от повышения собственных привилегий.
 */
export async function updateProfileRoles(id: number, roleIds: number[]): Promise<Profile> {
  return putJson(`/api/users/profiles/${id}/roles`, { role_ids: roleIds })
}

/**
 * Привязать профилю одно подразделение.
 *
 * Memberships намеренно не входят в `PUT /profiles/{id}`: у них своё право
 * (`profiles.memberships.manage.*`), и отправка всего массива scoped-пользователем
 * снесла бы связи с подразделениями, которых он даже не видит.
 */
export async function linkProfileSubdivision(id: number, subdivisionId: number): Promise<Profile> {
  return postJson(`/api/users/profiles/${id}/subdivisions/${subdivisionId}`)
}

/** Снять с профиля одно подразделение — и только его. */
export async function unlinkProfileSubdivision(id: number, subdivisionId: number): Promise<Profile> {
  return deleteJson(`/api/users/profiles/${id}/subdivisions/${subdivisionId}`)
}

export async function deleteProfile(id: number): Promise<{ status: string }> {
  return deleteJson(`/api/users/profiles/${id}`)
}

// --- Аватарки ---
// Две двери, как на бэкенде: `/me/avatar` требует `profiles.avatar.update.self` и
// достаёт только СВОЙ профиль, `/profiles/{id}/avatar` — `profiles.update.*` и область,
// покрывающую этого человека.

function avatarForm(file: File): FormData {
  const form = new FormData()
  form.append('file', file)
  return form
}

export async function uploadMyAvatar(file: File): Promise<Profile> {
  return postForm('/api/users/me/avatar', avatarForm(file))
}

export async function deleteMyAvatar(): Promise<Profile> {
  return deleteJson('/api/users/me/avatar')
}

export async function uploadProfileAvatar(id: number, file: File): Promise<Profile> {
  return postForm(`/api/users/profiles/${id}/avatar`, avatarForm(file))
}

export async function deleteProfileAvatar(id: number): Promise<Profile> {
  return deleteJson(`/api/users/profiles/${id}/avatar`)
}

// --- Учётная запись профиля (доступ к сайту): логин / пароль / статус ---
export interface ProfileAccountCreatePayload {
  username: string
  password: string
  is_active?: boolean
}

export interface ProfileAccountUpdatePayload {
  username?: string
  password?: string
  is_active?: boolean
}

export async function createProfileAccount(id: number, data: ProfileAccountCreatePayload): Promise<Profile> {
  return postJson(`/api/users/profiles/${id}/account`, data)
}

export async function updateProfileAccount(id: number, data: ProfileAccountUpdatePayload): Promise<Profile> {
  return putJson(`/api/users/profiles/${id}/account`, data)
}

export async function deleteProfileAccount(id: number): Promise<Profile> {
  return deleteJson(`/api/users/profiles/${id}/account`)
}

// --- Собственный аккаунт (self) ---
//
// Отдельные эндпоинты со своими DTO, а не переиспользование административных
// `PUT /profiles/{id}` и `PUT /profiles/{id}/account`:
// административные тела принимают роли, подразделения, активность и messenger ID —
// в self-формах этих полей нет и быть не может.

export interface SelfContactInput {
  type: string
  value: string
}

/** Заменить свои телефоны и e-mail. */
export async function updateMyContacts(contacts: SelfContactInput[]): Promise<Profile> {
  return putJson('/api/users/me/contacts', { contacts })
}

/**
 * Сменить свой пароль, подтвердив текущий. Все прочие сессии этого аккаунта
 * завершаются; текущая вкладка остаётся авторизованной.
 */
export async function changeMyPassword(currentPassword: string, newPassword: string): Promise<{ status: string }> {
  return postJson('/api/users/me/password', {
    current_password: currentPassword,
    new_password: newPassword,
  })
}

/**
 * Одно устройство, вошедшее под учётной записью. Бэкенд строит список по
 * refresh-сессиям, поэтому строка переживает ротацию токенов, а `id` — идентификатор
 * устройства (не токен и не его часть).
 */
export interface MySession {
  id: string
  /** Заголовок User-Agent как есть; разбирается на браузер/ОС в `utils/userAgent`. */
  user_agent: string | null
  ip: string | null
  created_at: string | null
  last_seen_at: string | null
  expires_at: string | null
  current: boolean
}

export async function fetchMySessions(): Promise<{ items: MySession[] }> {
  return getJson('/api/users/me/sessions')
}

/** Завершить свои сессии; по умолчанию текущая сохраняется. */
export async function revokeMySessions(keepCurrent = true): Promise<{ status: string; removed: number }> {
  return deleteJsonWithBody('/api/users/me/sessions', { keep_current: keepCurrent })
}

/** Завершить сеанс одного устройства. Текущий бэкенд завершать откажется. */
export async function revokeMySession(sid: string): Promise<{ status: string; removed: number }> {
  return deleteJson(`/api/users/me/sessions/${encodeURIComponent(sid)}`)
}
