// Заявки на регистрацию из бота — sender-service.
//
// Заявка появляется там, где бот не нашёл человека по ФИО: не всех студентов
// (прежде всего магистров) успевают завести в системе. До решения администратора
// она ничего не создаёт — назвать чужое имя может кто угодно.
import { getJson, postJson } from './client'
import { errorStatus } from './errors'

/** Состояние заявки. */
export type RegistrationRequestStatus = 'pending' | 'approved' | 'rejected' | 'cancelled'

/** Чем закончилось одобрение. Пусто — заявка ещё не одобрена. */
export type RegistrationResolution = 'created' | 'linked' | 'already_linked' | ''

export interface RegistrationRequest {
  id: number
  channel: 'max' | 'telegram'
  /**
   * Строкой, а не числом: BIGINT больше 2^53 округляется в JS Number, и
   * идентификатор мессенджера в интерфейсе превратился бы в чужой.
   */
  messenger_user_id: string
  /** Подпись человека в мессенджере — не ФИО; помогает отличить однофамильцев. */
  messenger_name: string
  claimed_full_name: string
  surname: string
  first_name: string
  patronymic: string
  /** Что человек написал про свою группу — сохраняется даже при удачном подборе. */
  group_query: string
  study_group_id: number | null
  study_group_title: string
  status: RegistrationRequestStatus
  resolution: RegistrationResolution
  profile_id: number | null
  approved_full_name: string
  approved_study_group_id: number | null
  approved_study_group_title: string
  reject_reason: string
  decided_by_id: number | null
  decided_by_name: string
  decided_at: string | null
  /** Когда решение дошло до человека; null — не дошло, см. `notify_error`. */
  notified_at: string | null
  notify_error: string
  created_at: string | null
}

export interface RegistrationRequestCard extends RegistrationRequest {
  /** Переписка с ботом — главный контекст решения; null, если треда ещё нет. */
  dialog_id: number | null
}

export const REQUEST_STATUS_LABELS: Record<RegistrationRequestStatus, string> = {
  pending: 'Ожидает',
  approved: 'Одобрена',
  rejected: 'Отклонена',
  cancelled: 'Отменена',
}

export const REQUEST_RESOLUTION_LABELS: Record<Exclude<RegistrationResolution, ''>, string> = {
  created: 'Создан профиль',
  linked: 'Привязан к профилю',
  already_linked: 'Уже был зарегистрирован',
}

export interface RegistrationRequestFilters {
  status?: RegistrationRequestStatus
  search?: string
  limit?: number
  offset?: number
}

export interface RegistrationRequestList {
  items: RegistrationRequest[]
  total: number
  /** Сколько заявок ещё ждут решения — всегда по всем, а не по текущему фильтру. */
  pending_count: number
}

export async function fetchRegistrationRequests(
  filters: RegistrationRequestFilters = {},
): Promise<RegistrationRequestList> {
  const params = new URLSearchParams()
  if (filters.status) params.set('status', filters.status)
  if (filters.search) params.set('search', filters.search)
  if (filters.limit != null) params.set('limit', String(filters.limit))
  if (filters.offset) params.set('offset', String(filters.offset))
  const query = params.toString()
  try {
    return await getJson(`/api/sender/registration-requests${query ? `?${query}` : ''}`)
  } catch (error) {
    // Во время независимого обновления сервисов frontend может уже знать раздел,
    // а sender-service — ещё не иметь его collection-route. Для страницы списка
    // такой 404 означает отсутствие доступных заявок; 404 карточки ниже по-прежнему
    // остаётся ошибкой и не маскируется.
    if (errorStatus(error) === 404) {
      return { items: [], total: 0, pending_count: 0 }
    }
    throw error
  }
}

export async function fetchRegistrationRequest(id: number): Promise<RegistrationRequestCard> {
  return getJson(`/api/sender/registration-requests/${id}`)
}

/** Правки администратора. Пустое поле означает «взять из заявки». */
export interface RegistrationApprovePayload {
  /** Заполнено — привязать к существующему профилю вместо создания нового. */
  profile_id?: number | null
  surname?: string
  first_name?: string
  patronymic?: string
  study_group_id?: number | null
  funding_type?: string
  personal_number?: string
}

/** `notified` — дошло ли решение до человека в мессенджер. */
export type RegistrationDecision = RegistrationRequest & { notified: boolean }

export async function approveRegistrationRequest(
  id: number,
  payload: RegistrationApprovePayload,
): Promise<RegistrationDecision> {
  return postJson(`/api/sender/registration-requests/${id}/approve`, payload)
}

export async function rejectRegistrationRequest(
  id: number,
  reason: string,
): Promise<RegistrationDecision> {
  return postJson(`/api/sender/registration-requests/${id}/reject`, { reason })
}

/** Повтор недоставленного уведомления о решении. */
export async function notifyRegistrationRequest(id: number): Promise<RegistrationDecision> {
  return postJson(`/api/sender/registration-requests/${id}/notify`)
}
