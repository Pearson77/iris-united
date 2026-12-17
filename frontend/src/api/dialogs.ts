// Переписка с ботом. В отличие от рассылок здесь нет черновиков и расписания:
// сообщение из чата уходит сразу, а лента показывает обе стороны разговора.
import api from './httpClient'
import { refreshSession } from './session'

export type DialogMessageKind = 'personal' | 'broadcast' | 'auto' | 'event'
export type DialogDirection = 'in' | 'out'
export type DialogChannel = 'max' | 'telegram'

export interface DialogCounterpart {
  profile_id: number | null
  name: string
  kind: 'student' | 'employee' | 'unknown'
  // Старшая роль человека: код и его название. Название приходит готовым, потому
  // что кастомные роли заводятся в users-service и словаря по коду здесь нет.
  role: string
  role_name: string
  study_group_id: number | null
  study_group_title: string
  is_registered: boolean
}

export interface Dialog {
  send_channels?: DialogChannel[]
  id: number
  profile_id: number | null
  // Канал треда. Необязателен намеренно: у переписки без привязанного бота он
  // приходит пустым, а бэкенд прошлой версии не отдаёт его вовсе — читать через
  // `dialogChannel()`, а не сравнением с "max".
  channel?: DialogChannel | ""
  counterpart: DialogCounterpart
  channels: DialogChannel[]
  last_channel: string
  last_message: { preview: string; at: string | null; direction: string }
  unread_message?: { id: number; preview: string; at: string; direction: 'in' } | null
  unread_count: number
  last_read_at: string | null
  // В переписке позвали администратора командой /admin-help и ещё не ответили.
  admin_help: boolean
  created_at: string
  subdivision_ids: number[]
  can_view: boolean
  can_write: boolean
}

export interface DialogMessageAttachment {
  type: string
  file_id?: number | null
  filename?: string | null
  content_type?: string | null
  size?: number | null
  url?: string | null
  external?: boolean
}

export interface DialogMessage {
  id: number
  dialog_id: number
  direction: DialogDirection
  kind: DialogMessageKind
  channel: DialogChannel
  text: string
  attachments: DialogMessageAttachment[]
  // `name` — то, чем представилась учётка автора (обычно логин), `full_name` —
  // его ФИО из справочника; подпись в ленте собирается из второго, первое
  // остаётся запасным вариантом для сообщений, чей профиль уже не найти.
  author: { profile_id: number | null; name: string; full_name: string }
  broadcast_id: number | null
  status: string
  error: string
  created_at: string
}

export interface DialogListParams {
  limit?: number
  offset?: number
  search?: string | null
  only_unread?: boolean
  only_admin_help?: boolean
  channel?: DialogChannel | null
}

export interface DialogListResponse {
  items: Dialog[]
  total: number
  limit: number
  offset: number
}

export interface DialogMessagesResponse {
  items: DialogMessage[]
  has_more: boolean
  next_before_id: number | null
}

export async function fetchDialogs(params: DialogListParams = {}): Promise<DialogListResponse> {
  const { data } = await api.get<DialogListResponse>('/dialogs', { params })
  return data
}

export async function fetchDialog(id: number): Promise<Dialog> {
  const { data } = await api.get<Dialog>(`/dialogs/${id}`)
  return data
}

export async function fetchMessages(
  dialogId: number,
  params: { limit?: number; before_id?: number | null } = {},
): Promise<DialogMessagesResponse> {
  const { data } = await api.get<DialogMessagesResponse>(`/dialogs/${dialogId}/messages`, { params })
  return data
}

export interface SendDialogMessagePayload {
  text: string
  all_linked?: boolean
  channel?: DialogChannel | null
  channels?: DialogChannel[]
  attachment_file?: File | null
}

export interface DialogSendResult {
  items: DialogMessage[]
  errors: string[]
  dialog: Dialog
}

export interface DialogComposerPayload {
  text: string
  retryChannels?: DialogChannel[]
  file: File | null
}

export async function sendDialogMessage(
  dialogId: number,
  payload: SendDialogMessagePayload,
): Promise<DialogSendResult> {
  if (payload.attachment_file) {
    const form = new FormData()
    form.append('text', payload.text)
    if (payload.all_linked) form.append('all_linked', 'true')
    if (payload.channel) form.append('channel', payload.channel)
    for (const channel of payload.channels ?? []) form.append('channels', channel)
    form.append('attachment_file', payload.attachment_file)
    const { data } = await api.post(`/dialogs/${dialogId}/messages`, form)
    return data
  }
  const { data } = await api.post(`/dialogs/${dialogId}/messages`, {
    text: payload.text,
    all_linked: payload.all_linked,
    channel: payload.channel ?? null,
    channels: payload.channels,
  })
  return data
}

export async function markDialogRead(dialogId: number): Promise<Dialog> {
  const { data } = await api.post<Dialog>(`/dialogs/${dialogId}/read`)
  return data
}

// Открывает переписку с человеком из его карточки: тред может ещё не существовать,
// поэтому бэкенд его заводит и сразу отдаёт.
export async function openDialogByProfile(
  profileId: number,
  channel?: DialogChannel,
): Promise<Dialog> {
  const { data } = await api.post<Dialog>('/dialogs/by-profile', {
    profile_id: profileId,
    channel,
  })
  return data
}

export async function sendMaxProfileLink(profileId: number): Promise<void> {
  await api.post('/dialogs/profile-link', { profile_id: profileId })
}

export function messageAttachmentUrl(dialogId: number, messageId: number): string {
  const base = import.meta.env.VITE_SENDER_API_BASE_URL || '/api/sender'
  return `${base}/dialogs/${dialogId}/messages/${messageId}/attachment`
}

export interface DialogEvent {
  type: string
  dialog_id: number
  message_id: number
  direction: DialogDirection
  kind: DialogMessageKind
  channel: DialogChannel
  preview: string
  created_at: string
  counterpart_name: string
  unread_count: number
  admin_help: boolean
}

// Задержки переоткрытия потока, закрытого браузером насовсем.
const SSE_REOPEN_MIN_MS = 2_000
const SSE_REOPEN_MAX_MS = 30_000

// SSE-поток событий. Сервер держит соединение недолго и сам его закрывает —
// EventSource переподключается, и вместе с переподключением заново снимаются права.
//
// Сам браузер повторяет только оборванный поток. Ответ с ошибкой — истёкший
// access-токен (401), недоступная шина событий (503) — закрывает EventSource
// навсегда, и страница молча остаётся без живых обновлений до перезагрузки.
// Поэтому закрытый поток переоткрывается здесь, обновив перед этим сессию: сам
// EventSource повторить запрос с новыми куками не умеет.
export function subscribeToDialogEvents(
  onEvent: (event: DialogEvent) => void,
  onFailure?: () => void,
): () => void {
  if (typeof window === 'undefined' || typeof window.EventSource === 'undefined') {
    onFailure?.()
    return () => {}
  }
  const base = import.meta.env.VITE_SENDER_API_BASE_URL || '/api/sender'
  let source: EventSource | null = null
  let reopenTimer: number | undefined
  let attempt = 0
  let stopped = false

  function open() {
    if (stopped) return
    const stream = new EventSource(`${base}/dialogs/events`, { withCredentials: true })
    source = stream
    stream.addEventListener('open', () => {
      attempt = 0
    })
    stream.addEventListener('message', (raw) => {
      try {
        onEvent(JSON.parse((raw as MessageEvent).data) as DialogEvent)
      } catch {
        // Событие с битым телом ничего не ломает: список обновится обычной загрузкой.
      }
    })
    stream.addEventListener('error', () => {
      onFailure?.()
      // readyState CONNECTING — обычный обрыв, браузер повторит сам.
      if (stream.readyState === EventSource.CLOSED) reopenLater()
    })
  }

  function reopenLater() {
    source?.close()
    source = null
    if (stopped || reopenTimer !== undefined) return
    const delay = Math.min(SSE_REOPEN_MIN_MS * 2 ** attempt, SSE_REOPEN_MAX_MS)
    attempt += 1
    reopenTimer = window.setTimeout(async () => {
      reopenTimer = undefined
      await refreshSession()
      open()
    }, delay)
  }

  open()
  return () => {
    stopped = true
    window.clearTimeout(reopenTimer)
    reopenTimer = undefined
    source?.close()
    source = null
  }
}
