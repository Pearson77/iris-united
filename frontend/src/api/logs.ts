// Журнал действий из logs-service объединяет аудит, полученный через RabbitMQ.
import { getJson } from "./client"

export interface ActionLogItem {
  id: number
  created_at: string
  service: string
  actor_type: string
  actor_id: number | null
  actor_name: string
  action: string
  entity_type: string
  entity_id: number | null
  summary: string
  details_json: Record<string, unknown> | null
}

export interface ActionLogsResponse {
  items: ActionLogItem[]
  total: number
}

export interface ActionLogsParams {
  limit?: number
  offset?: number
  service?: string
  action?: string
  entity_type?: string
  actor_type?: string
  actor_name?: string
  actor_id?: number
  search?: string
  from_date?: string
  to_date?: string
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

export function fetchActionLogs(params: ActionLogsParams = {}): Promise<ActionLogsResponse> {
  const query = buildQuery(params as Record<string, unknown>)
  return getJson<ActionLogsResponse>(`/api/logs/action-logs${query ? `?${query}` : ""}`)
}
