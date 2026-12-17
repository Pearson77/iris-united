import type { AxiosResponse } from "axios"
import api from './httpClient'
import type { DownloadPayload } from '../utils/downloads'
import type {
  AudiencePreview,
  AudienceTargetItem,
  Broadcast,
  BroadcastAttachmentKind,
  BroadcastButtonResponse,
  BroadcastListItem,
  BroadcastRecurrence,
  BroadcastTargetType,
  DeliveryPlanItem,
  DeliveryPlanSummary,
  RecurrenceFrequency,
  RecipientVariablesItem,
} from '../types'

export interface BroadcastsResponse {
  items: BroadcastListItem[]
  total: number
}

// Фильтры/скоуп списка рассылок ("Все" / "Мои" + метаданные).
export interface BroadcastListParams {
  limit?: number
  offset?: number
  scope?: 'mine' | 'all'
  author_id?: number | null
  subdivision_id?: number | null
  status?: string | null
  search?: string | null
  date_from?: string | null
  date_to?: string | null
}

export type BroadcastCreatePayload = {
  title?: string
  content: string
  scheduled_at?: string | null
  target_type: BroadcastTargetType | string
  target_ids?: number[]
  targets?: AudienceTargetItem[]
  recipient_variables?: RecipientVariablesItem[]
  send_to_group_chats?: boolean
  group_chat_personal_messages?: boolean
  email_enabled?: boolean
  /** Опрос за баллы «Инициативного студента»; null — обычная рассылка. */
  survey_points?: number | null
  buttons?: Record<string, unknown>[]
  attachment_file?: File | null
  attachment_type?: BroadcastAttachmentKind | null
}

export type BroadcastUpdatePayload = {
  title?: string
  content?: string
  scheduled_at?: string | null
  target_type?: BroadcastTargetType | string
  target_ids?: number[]
  targets?: AudienceTargetItem[]
  recipient_variables?: RecipientVariablesItem[]
  send_to_group_chats?: boolean
  group_chat_personal_messages?: boolean
  email_enabled?: boolean
  survey_points?: number | null
  buttons?: Record<string, unknown>[]
  attachment_file?: File | null
  attachment_type?: BroadcastAttachmentKind | null
}

export type SentBroadcastUpdatePayload = {
  title?: string
  content?: string
  buttons?: Record<string, unknown>[]
  attachment_file?: File | null
  attachment_type?: BroadcastAttachmentKind | null
}

export function fetchEmailCapability(): Promise<AxiosResponse<{ available: boolean }>> {
  return api.get('/broadcasts/email-capability')
}

function appendBroadcastMultipartValue(
  formData: FormData,
  key: string,
  value: string | number | boolean | null | undefined,
) {
  if (value === undefined || value === null) return
  formData.append(key, String(value))
}

function toBroadcastRequestData(data: BroadcastCreatePayload | BroadcastUpdatePayload) {
  const hasAttachment = typeof File !== "undefined" && data.attachment_file instanceof File
  if (!hasAttachment) {
    const { attachment_file: _attachmentFile, attachment_type: _attachmentType, ...rest } = data
    return rest
  }

  const formData = new FormData()
  const { attachment_file, attachment_type, ...rest } = data
  formData.append("payload", JSON.stringify(rest))

  if (attachment_file) {
    formData.append("attachment_file", attachment_file)
  }

  if (attachment_type) {
    appendBroadcastMultipartValue(formData, "attachment_type", attachment_type)
  }

  return formData
}

export function fetchBroadcasts(
  params: BroadcastListParams = {},
): Promise<AxiosResponse<BroadcastsResponse>> {
  const { limit = 50, offset = 0, scope = 'mine', ...rest } = params
  // Drop null/empty filter values so they don't become "null" query strings.
  const query: Record<string, unknown> = { limit, offset, scope }
  for (const [key, value] of Object.entries(rest)) {
    if (value !== null && value !== undefined && value !== '') query[key] = value
  }
  return api.get('/broadcasts', { params: query })
}

export function previewBroadcastAudience(
  targetType: BroadcastTargetType | string,
  targetIds: number[],
  targets?: AudienceTargetItem[],
  groupChatPersonalMessages = false,
): Promise<AxiosResponse<AudiencePreview>> {
  const body = targets ? { targets } : { target_type: targetType, target_ids: targetIds }
  return api.post('/broadcasts/preview-audience', { ...body, group_chat_personal_messages: groupChatPersonalMessages })
}

export function fetchBroadcast(id: number): Promise<AxiosResponse<Broadcast>> {
  return api.get('/broadcasts/' + id)
}

export function createBroadcast(data: BroadcastCreatePayload): Promise<AxiosResponse<Broadcast>> {
  return api.post('/broadcasts', toBroadcastRequestData(data))
}

export function updateBroadcast(id: number, data: BroadcastUpdatePayload): Promise<AxiosResponse<Broadcast>> {
  return api.put('/broadcasts/' + id, toBroadcastRequestData(data))
}

export function deleteBroadcast(id: number): Promise<AxiosResponse<unknown>> {
  return api.delete('/broadcasts/' + id)
}

export function duplicateBroadcast(id: number): Promise<AxiosResponse<{ id: number; status: string }>> {
  return api.post('/broadcasts/' + id + '/duplicate')
}

export function sendBroadcast(id: number): Promise<AxiosResponse<unknown>> {
  return api.post('/broadcasts/' + id + '/send')
}

// Тестовая отправка приходит в ЛС текущему сотруднику: получатель определяется
// на бэкенде по его профилю (max_user_id), тело запроса ничего не передаёт.
export function testSendBroadcast(id: number): Promise<AxiosResponse<{email_status?: string; deliveries?: {channel: string}[]}>> {
  return api.post('/broadcasts/' + id + '/test-send')
}

/** Итог правки уже отправленных сообщений: сколько доехало, сколько нет. */
export interface SentMessageEditResult {
  updated: number
  failed: number
}

/** Итог отзыва уже отправленных сообщений. */
export interface SentMessageRevokeResult {
  revoked: number
  failed: number
}

export function editSentBroadcastMessage(id: number, data: SentBroadcastUpdatePayload): Promise<AxiosResponse<SentMessageEditResult>> {
  return api.put('/broadcasts/' + id + '/sent-message', toBroadcastRequestData(data))
}

export function revokeSentBroadcastMessage(id: number): Promise<AxiosResponse<SentMessageRevokeResult>> {
  return api.delete('/broadcasts/' + id + '/sent-message')
}

export function fetchBroadcastLogs(id: number): Promise<AxiosResponse<{ items: Broadcast["logs"] }>> {
  return api.get('/broadcasts/' + id + '/logs')
}

export function fetchBroadcastResponses(id: number): Promise<AxiosResponse<{ items: BroadcastButtonResponse[] }>> {
  return api.get('/broadcasts/' + id + '/responses')
}

export function fetchBroadcastDeliveryPlan(id: number): Promise<AxiosResponse<{ items: DeliveryPlanItem[]; summary: DeliveryPlanSummary }>> {
  return api.get('/broadcasts/' + id + '/delivery-plan')
}

export function recalculateBroadcastDeliveryPlan(id: number): Promise<AxiosResponse<{ items: DeliveryPlanItem[]; summary: DeliveryPlanSummary }>> {
  return api.post('/broadcasts/' + id + '/delivery-plan/recalculate')
}

export async function exportBroadcast(id: number): Promise<DownloadPayload> {
  const res = await api.get<DownloadPayload>('/broadcasts/' + id + '/export')
  return res.data
}

export type RecurrencePayload = {
  frequency: RecurrenceFrequency
  run_time: string
  days_of_week: number[]
  is_active: boolean
}

export interface RecurrenceListParams {
  scope?: 'mine' | 'all'
  author_id?: number | null
  is_active?: boolean | null
}

export function fetchRecurrences(
  params: RecurrenceListParams = {},
): Promise<AxiosResponse<{ items: BroadcastRecurrence[] }>> {
  const { scope = 'mine', author_id, is_active } = params
  const query: Record<string, unknown> = { scope }
  if (author_id !== null && author_id !== undefined) query.author_id = author_id
  if (is_active !== null && is_active !== undefined) query.is_active = is_active
  return api.get('/broadcasts/recurrences', { params: query })
}

export function createRecurrence(
  data: RecurrencePayload & { broadcast_id: number },
): Promise<AxiosResponse<BroadcastRecurrence>> {
  return api.post('/broadcasts/recurrences', data)
}

export function updateRecurrence(
  id: number,
  data: RecurrencePayload,
): Promise<AxiosResponse<BroadcastRecurrence>> {
  return api.put('/broadcasts/recurrences/' + id, data)
}

export function toggleRecurrence(id: number, isActive: boolean): Promise<AxiosResponse<BroadcastRecurrence>> {
  return api.post('/broadcasts/recurrences/' + id + '/toggle', { is_active: isActive })
}

export function deleteRecurrence(id: number): Promise<AxiosResponse<unknown>> {
  return api.delete('/broadcasts/recurrences/' + id)
}
