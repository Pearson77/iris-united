// Загружает доступные пользователю действия sender-service из общего журнала.
import { getJson } from "./client"
import type { ActionLogsParams, ActionLogsResponse } from "./logs"

function buildQuery(params: Record<string, unknown>): string {
  const usp = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") {
      usp.append(key, String(value))
    }
  }
  return usp.toString()
}

export function fetchSenderActionLogs(params: ActionLogsParams = {}): Promise<ActionLogsResponse> {
  const query = buildQuery({ ...params, service: "sender" } as Record<string, unknown>)
  return getJson<ActionLogsResponse>(`/api/logs/action-logs${query ? `?${query}` : ""}`)
}
