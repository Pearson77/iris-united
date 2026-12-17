// Настройка вебхуков обоих ботов («Управление» → «Боты»). Всё живёт в bot-service:
// он один держит токены и один принимает апдейты, поэтому и настраивать вебхук может
// только он. Гейтвей закрывает эти роуты verified-сессией и правами bots.*.
//
// Секрет наружу не отдаётся никогда — с сервера приходит только `secret_set`.
import { deleteJson, getJson, postJson, putJson } from './client'

export type BotChannel = 'max' | 'telegram'

export const CHANNEL_LABELS: Record<BotChannel, string> = {
  max: 'MAX',
  telegram: 'Telegram',
}

export interface WebhookConfig {
  channel: BotChannel
  url: string
  // Задан ли секрет. Само значение не передаётся ни в одну сторону, кроме записи.
  secret_set: boolean
  update_types: string[]
  // Итог последней попытки регистрации: never | ok | error.
  last_status: 'never' | 'ok' | 'error' | string
  last_error: string
  last_registered_at: string | null
}

// Что зарегистрировано у самого мессенджера. Форма разная: у Telegram это
// getWebhookInfo, у MAX — список подписок, поэтому поле нетипизировано.
export type RemoteWebhookState = Record<string, unknown>

export interface WebhookSubscription {
  url: string
  update_types: string[]
  created_at: number | string | null
  pending_update_count: number
  last_error: string
}

export interface RemoteWebhookResponse {
  channel: BotChannel
  remote: RemoteWebhookState
  subscriptions: WebhookSubscription[]
}

export interface TelegramWebhookInfo extends RemoteWebhookState {
  url: string
  pending_update_count: number
  ip_address: string
  last_error_date: string | null
  last_error_message: string
  max_connections: number | null
  allowed_updates: string[]
}

export interface WebhookUpdatePayload {
  url?: string
  // Опущен — секрет не меняется; пустая строка — стирается (проверка подписи отключается).
  secret?: string
  update_types?: string[]
}

// `storage_error` непуст, когда bot-service поднялся без своей БД: настройки видны
// (читаются из окружения), но сохранить их некуда. Причина приходит вместе со списком,
// чтобы страница сказала об этом сразу, а не после заполнения формы.
export async function fetchWebhooks(): Promise<{ items: WebhookConfig[]; storage_error: string }> {
  return getJson('/api/bot/webhooks')
}

export async function fetchRemoteWebhook(
  channel: BotChannel,
): Promise<RemoteWebhookResponse> {
  // Провайдер отвечает независимо от нашего сервиса: недоступность Telegram/MAX
  // не должна уводить всю страницу настроек на глобальный экран 502. Карточка
  // обрабатывает этот необязательный запрос отдельно от сохранённой конфигурации.
  return getJson(`/api/bot/webhooks/${channel}/remote`, { skipServerErrorRedirect: true })
}

export async function deleteRemoteWebhook(
  channel: BotChannel,
  url: string,
): Promise<RemoteWebhookResponse> {
  const query = new URLSearchParams({ url }).toString()
  return deleteJson(`/api/bot/webhooks/${channel}/remote?${query}`)
}

export async function saveWebhook(
  channel: BotChannel,
  payload: WebhookUpdatePayload,
): Promise<WebhookConfig> {
  return putJson(`/api/bot/webhooks/${channel}`, payload)
}

export async function registerWebhook(channel: BotChannel): Promise<WebhookConfig> {
  return postJson(`/api/bot/webhooks/${channel}/register`)
}

export async function deleteWebhook(channel: BotChannel): Promise<WebhookConfig> {
  return deleteJson(`/api/bot/webhooks/${channel}`)
}

export const WEBHOOK_PATHS: Record<BotChannel, string> = {
  max: '/api/bot/webhook',
  telegram: '/api/bot/webhook/telegram',
}

// Подсказка с готовым адресом: ошибиться в пути — самый частый способ получить
// «зарегистрированный, но мёртвый» вебхук. Берётся адрес, по которому открыта админка, —
// он совпадает с публичным не всегда (внутреннее имя, IP, проброшенный порт), поэтому
// подставляется как заготовка, а не как истина.
export function suggestedWebhookUrl(channel: BotChannel): string {
  return `${window.location.origin}${WEBHOOK_PATHS[channel]}`
}

// Порты, на которые Telegram вообще соглашается ходить.
const TELEGRAM_PORTS = new Set(['', '443', '80', '88', '8443'])

// Требования Telegram к адресу вебхука жёстче, чем у MAX, и нарушение каждого из них
// выясняется только в момент регистрации — ответом вида «Failed to resolve host».
// Дешевле сказать заранее: сообщение — предупреждение, а не запрет, потому что снаружи
// хост может резолвиться иначе, чем из браузера администратора.
export function telegramUrlWarning(raw: string): string {
  const value = raw.trim()
  if (!value) return ''
  let parsed: URL
  try {
    parsed = new URL(value)
  } catch {
    return ''
  }
  if (parsed.protocol !== 'https:') {
    return 'Telegram принимает только https'
  }
  if (!TELEGRAM_PORTS.has(parsed.port)) {
    return `Telegram ходит только на порты 443, 80, 88 и 8443, а здесь ${parsed.port}`
  }
  const host = parsed.hostname
  if (host === 'localhost' || host.endsWith('.localhost') || host === '::1') {
    return 'Этот адрес существует только на вашей машине — Telegram до него не достучится'
  }
  if (/^\d{1,3}(\.\d{1,3}){3}$/.test(host)) {
    return 'Для IP-адреса Telegram потребует собственный сертификат — нужно доменное имя'
  }
  if (!host.includes('.')) {
    return 'Похоже на внутреннее имя: Telegram резолвит хост через публичный DNS'
  }
  return ''
}
