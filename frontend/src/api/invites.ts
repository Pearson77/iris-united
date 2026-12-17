// Одноразовые ссылки регистрации в боте — users-service.
//
// Ссылка выдаётся на конкретный профиль и заменяет собой ввод ФИО: человек
// открывает `?start=<токен>`, и бот привязывает его аккаунт мессенджера сразу.
// Токен возвращается ровно один раз — в ответе на выдачу; в базе лежит только его
// хеш, поэтому «показать ссылку ещё раз» невозможно, можно лишь выдать новую.
import { getJson, postJson } from './client'

/** Состояние ссылки. Вычисляется бэкендом из отметок времени. */
export type InviteStatus = 'active' | 'used' | 'expired' | 'revoked'

/** Канал мессенджера, в котором ссылку погасили. Пусто — ещё не использована. */
export type InviteChannel = 'telegram' | 'max' | ''

export interface Invite {
  id: number
  profile_id: number
  profile_name: string
  /** Чья карточка откроется по клику: у студента и сотрудника они разные. */
  profile_is_student: boolean
  created_by_id: number | null
  created_by_name: string
  status: InviteStatus
  created_at: string | null
  expires_at: string | null
  used_at: string | null
  used_channel: InviteChannel
  revoked_at: string | null
  /** Непусто только сразу после выдачи. */
  token: string
  /** Ссылки на ботов по каналам. Канал без настроенного имени бота отсутствует. */
  links: Partial<Record<'telegram' | 'max', string>>
}

/** Профиль, которому ссылку не выдали, и почему. */
export interface InviteSkipped {
  profile_id: number
  full_name: string
  reason: 'not_found' | 'forbidden' | 'inactive'
}

export const INVITE_SKIP_REASONS: Record<InviteSkipped['reason'], string> = {
  not_found: 'профиль не найден',
  forbidden: 'вне вашей зоны доступа',
  inactive: 'профиль отключён',
}

export const INVITE_STATUS_LABELS: Record<InviteStatus, string> = {
  active: 'Действует',
  used: 'Использована',
  expired: 'Истекла',
  revoked: 'Отозвана',
}

/** Сроки жизни ссылки, которые предлагает интерфейс. */
export const INVITE_TTL_OPTIONS: Array<{ value: number; label: string }> = [
  { value: 1, label: '1 час' },
  { value: 24, label: '1 сутки' },
  { value: 168, label: '7 дней' },
]

export const INVITE_TTL_DEFAULT = 24

export async function createInvite(profileId: number, ttlHours: number): Promise<Invite> {
  return postJson('/api/users/invites', { profile_id: profileId, ttl_hours: ttlHours })
}

/**
 * Массовая выдача — например, всем непривязанным студентам группы. Профиль, которому
 * ссылка не положена, не роняет остальные: он возвращается в `skipped`.
 */
export async function createInvites(
  profileIds: number[],
  ttlHours: number,
): Promise<{ items: Invite[]; skipped: InviteSkipped[] }> {
  return postJson('/api/users/invites/bulk', { profile_ids: profileIds, ttl_hours: ttlHours })
}

export interface InviteFilters {
  status?: InviteStatus
  profileId?: number
}

export async function fetchInvites(filters: InviteFilters = {}): Promise<{ items: Invite[] }> {
  const params = new URLSearchParams()
  if (filters.status) params.set('status', filters.status)
  if (filters.profileId != null) params.set('profile_id', String(filters.profileId))
  const query = params.toString()
  return getJson(`/api/users/invites${query ? `?${query}` : ''}`)
}

export async function revokeInvite(id: number): Promise<Invite> {
  return postJson(`/api/users/invites/${id}/revoke`)
}
