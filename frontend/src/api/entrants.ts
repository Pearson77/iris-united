// Абитуриенты — sender-service.
//
// Человек попадает в список, когда запускает бота по QR-коду со стенда приёмной
// комиссии (ссылка `?start=entrant`). Профиля у абитуриента нет: это аккаунт
// мессенджера, и рассылка по ним идёт аудиторией `all_entrants`.
import { deleteJson, getJson } from './client'
import { errorStatus } from './errors'
import type { DownloadPayload } from '@/utils/downloads'

export type EntrantChannel = 'max' | 'telegram'

export interface Entrant {
  id: number
  channel: EntrantChannel
  /** Строкой: BIGINT больше 2^53 округляется в JS Number. */
  messenger_user_id: string
  /** Подпись в мессенджере — ФИО абитуриент не вводит. */
  messenger_name: string
  first_name: string
  last_name: string
  username: string
  /** Сколько раз человек открывал бота по QR-коду. */
  start_count: number
  first_started_at: string | null
  last_started_at: string | null
  /** Переписка с ботом; null, если треда ещё нет. */
  dialog_id: number | null
}

export interface EntrantList {
  items: Entrant[]
  total: number
  /** Всегда по всему списку, а не по текущему фильтру. */
  summary: {
    total: number
    by_channel: Partial<Record<EntrantChannel, number>>
  }
}

export interface EntrantFilters {
  search?: string
  channel?: EntrantChannel
  limit?: number
  offset?: number
}

export const ENTRANT_CHANNEL_LABELS: Record<EntrantChannel, string> = {
  max: 'MAX',
  telegram: 'Telegram',
}

export async function fetchEntrants(filters: EntrantFilters = {}): Promise<EntrantList> {
  const params = new URLSearchParams()
  if (filters.search) params.set('search', filters.search)
  if (filters.channel) params.set('channel', filters.channel)
  if (filters.limit != null) params.set('limit', String(filters.limit))
  if (filters.offset) params.set('offset', String(filters.offset))
  const query = params.toString()
  try {
    return await getJson(`/api/sender/entrants${query ? `?${query}` : ''}`)
  } catch (error) {
    // Frontend может обновиться раньше sender-service: пока маршрута нет,
    // список просто пуст.
    if (errorStatus(error) === 404) {
      return { items: [], total: 0, summary: { total: 0, by_channel: {} } }
    }
    throw error
  }
}

export async function exportEntrants(): Promise<DownloadPayload> {
  return getJson('/api/sender/entrants/export')
}

export async function deleteEntrant(id: number): Promise<{ status: string }> {
  return deleteJson(`/api/sender/entrants/${id}`)
}
