import { getJson } from './client'
import { getEvent, type EventDetail } from './events'
import { HttpError } from './errors'

export interface EventActivityRow {
  event_id: number
  title: string
  date: string
  event_type: string
  level: string
  level_title: string
  group_id: number
  group_title: string
  participant_count: number
  group_total: number
  confirmations?: Array<{ curator_id: number; curator_name?: string; url: string; filename: string }>
  confirmation_count?: number
}
export function fetchEventActivity(scope: 'group' | 'curator', id: number): Promise<{ items: EventActivityRow[] }> {
  const path = scope === 'group' ? `study-groups/${id}/event-activity` : `profiles/${id}/curator-event-activity`
  return getJson(`/api/users/${path}`, { skipServerErrorRedirect: true })
}
export interface GroupEventSummary extends EventActivityRow {
  venue: string
  news_url: string
  responsible_name: string
  participants: Array<{ profile_id: number | null; full_name: string }>
}
export function positiveGroupContext(value: unknown): number | null {
  return typeof value === 'string' && /^[1-9]\d*$/.test(value) && Number.isSafeInteger(Number(value)) ? Number(value) : null
}
export async function fetchEventWithGroupFallback(eventId: number, groupId: number | null): Promise<{ event: EventDetail | null; summary: GroupEventSummary | null }> {
  try { return { event: await getEvent(eventId), summary: null } }
  catch (cause) {
    if (!groupId || !(cause instanceof HttpError) || ![403, 404].includes(cause.status || 0)) throw cause
    const summary = await getJson<GroupEventSummary>(`/api/users/study-groups/${groupId}/event-activity/${eventId}`, { skipServerErrorRedirect: true })
    return { event: null, summary }
  }
}
