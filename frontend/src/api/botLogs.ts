// Общий журнал вебхуков MAX и Telegram из logs-service.
import { getJson } from "./client"

export type WebhookLogSource = "bot" | "telegram"

export interface WebhookLogItem {
  id: number
  service: WebhookLogSource | string
  received_at: string
  update_type: string
  update_key: string
  signature_valid: boolean
  user_id: number | null
  chat_id: string
  text: string
  raw_json: Record<string, unknown> | null
}

export interface WebhookLogsResponse {
  items: WebhookLogItem[]
  total: number
}

export interface WebhookLogsParams {
  service?: string
  limit?: number
  offset?: number
  update_type?: string
  signature_valid?: boolean
  from_date?: string
  to_date?: string
  search?: string
}

function buildQuery(params: Record<string, unknown>): string {
  const usp = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") {
      usp.append(key, String(value))
    }
  }
  return usp.toString()
}

export function fetchWebhookLogs(params: WebhookLogsParams = {}): Promise<WebhookLogsResponse> {
  const query = buildQuery(params as Record<string, unknown>)
  return getJson<WebhookLogsResponse>(`/api/logs/bot-hooks${query ? `?${query}` : ""}`)
}
