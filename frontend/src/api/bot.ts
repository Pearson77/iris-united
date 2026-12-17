import { getJson, putJson } from './client'

export type BotSettings = {
  enabled: boolean
  schedule_enabled: boolean
  schedule_time: string
  sync_interval_seconds: number | null
  report_format: string
  // Получатели отчётов — роли системы; конкретных людей разворачивает бэкенд.
  report_role_ids: number[]
  // Отчёт в личные сообщения после каждого обновления сайта приёмной комиссии.
  report_on_site_update: boolean
  send_on_failed_sync: boolean
  last_report_snapshot_date?: string | null
}

/** Роль системы как получатель отчётов. Каталог отдаёт priem-service. */
export type BotReportRole = {
  id: number
  code: string
  name: string
  description: string
}

export async function getBotSettings(): Promise<{ settings: BotSettings; sync_enabled: boolean }> {
  return getJson('/api/priem/bot/settings')
}

export async function updateBotSettings(settings: Partial<BotSettings>): Promise<{ settings: BotSettings; sync_enabled: boolean }> {
  return putJson('/api/priem/bot/settings', settings)
}

// Каталог ролей приходит из users-service. Его недоступность (502) — локальная
// беда пикера получателей, а не повод увести всю страницу на экран «сервер
// недоступен»: остальные настройки читаются и сохраняются как обычно.
export async function getBotReportRoles(): Promise<{ items: BotReportRole[] }> {
  return getJson('/api/priem/bot/report-roles', { skipServerErrorRedirect: true })
}

// Состояние одного бота. `bot_username` и `error` заполняет фоновая задача старта:
// сервис поднимается, не дожидаясь ответа мессенджера, — иначе недоступный
// api.telegram.org не давал бы отдать даже этот эндпоинт, который и объясняет аварию.
export type BotChannelHealth = {
  token_configured: boolean
  bot_username: string
  error: string
  webhook: {
    configured: boolean
    url: string
    enabled: boolean
    secret_set: boolean
    last_status: string
    last_error: string
  }
}

export type BotHealth = {
  status: string
  channels: { max: BotChannelHealth; telegram: BotChannelHealth }
}

export async function getBotHealth(): Promise<BotHealth> {
  return getJson('/api/bot/health')
}
