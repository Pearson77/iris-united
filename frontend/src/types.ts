export interface Employee {
  id: number
  max_user_id: number
  full_name: string
  surname: string
  first_name: string
  patronymic: string
  roles: Role[]
}

export interface Role {
  id: number
  name: string
  employee_count?: number
}

// Аудитория рассылки. Резолвится в получателей на стороне users-service.
export type BroadcastTargetType =
  | "all_employees"
  | "role"
  | "person"
  | "all_students"
  | "direction"
  | "department"
  | "study_group"
  | "course"
  // Беседа адресуется сама, а не через людей: users-service её не резолвит.
  | "conversation"
  // Абитуриенты стенда приёмной комиссии: аккаунты мессенджеров без профиля,
  // их разворачивает sender-service.
  | "all_entrants"

// One (type, ids) audience descriptor. A broadcast may mix several (e.g. учебные
// группы и конкретные люди из категории «Поиск студентов и групп»).
export interface AudienceTargetItem {
  type: BroadcastTargetType | string
  ids: number[]
  // Excel-импорт адресует одну цель одним объектом и фиксирует её значения рядом.
  recipient_variables?: Record<string, string>
  source_row_number?: number
}

export interface RecipientVariablesItem {
  profile_id: number
  values: Record<string, string>
  // Номер строки исходного Excel-файла — только в режиме повторов личных
  // сообщений («Отправлять повторные строки из Excel»). Без него один
  // profile_id — одна цель, как и раньше.
  source_row_number?: number
}

export interface CustomPlaceholderColumn {
  header: string
  key: string
}

export type BroadcastAttachmentKind = "image" | "video" | "document"

export interface BroadcastAttachment {
  type?: BroadcastAttachmentKind | "file" | null
  delivery_type?: BroadcastAttachmentKind | "file" | null
  object_key?: string | null
  filename?: string | null
  mime_type?: string | null
  size?: number | null
  url?: string | null
  original_filename?: string | null
}

export interface BroadcastTarget {
  id: number
  type: string
  target_id: number
  recipient_variables?: Record<string, string>
  source_row_number?: number | null
}

// callback — нажатие возвращается в бота (записывается ответ, уходит автоответ);
// link — мессенджер сам открывает `url`, боту не приходит ничего, поэтому нажатия
// таких кнопок принципиально не отслеживаются и `payload`/`reply_text` у них пустые.
export type BroadcastButtonKind = "callback" | "link"

export interface BroadcastButton {
  id: number
  text: string
  kind: BroadcastButtonKind
  payload: string
  url: string
  notification: string
  reply_text: string
  row: number
  position: number
}

// Мессенджер доставки. Рассылка уходит во все каналы, привязанные к получателю,
// поэтому у человека с двумя привязками будет две строки лога — по одной на канал.
export type MessengerChannel = "max" | "telegram"

export interface BroadcastLog {
  id: number
  channel: MessengerChannel
  channel_label: string
  employee_id: number | null
  recipient_profile_id?: number | null
  recipient_max_user_id?: number | null
  recipient_telegram_user_id?: number | null
  /** Адрес беседы. У записи, ушедшей в чат, это единственный идентификатор получателя. */
  recipient_chat_id?: string | null
  /** Номер строки Excel в режиме повторов — им различаются доставки одному человеку. */
  source_row_number?: number | null
  status: string
  error: string
  // Идентификатор сообщения в своём канале (MAX mid или Telegram message_id).
  max_message_id?: string | null
  message_edited_at?: string | null
  message_revoked_at?: string | null
  sent_at: string
}

export interface BroadcastButtonResponse {
  id: number
  button_id: number
  button_text: string
  reply_text: string
  channel: MessengerChannel
  employee_id: number | null
  recipient_profile_id?: number | null
  recipient_kind?: RecipientKind
  employee_name: string | null
  created_at: string
}

export interface DeliveryPlanSummary {
  total: number
  employee_total: number
  conversation_total: number
  status_counts: Record<string, number>
}

// Сотрудник или студент: определяет, на какую карточку профиля ведёт ссылка под ФИО.
// Пустая строка — по снимку получателя определить не удалось (старые рассылки).
export type RecipientKind = "staff" | "student" | "entrant" | ""

export interface DeliveryPlanItem {
  id: number
  channel?: string | null
  recipient_key: string
  recipient_type: "employee" | "conversation"
  recipient_kind?: RecipientKind
  employee_id: number | null
  recipient_profile_id?: number | null
  // Обе привязки получателя: строка в плане всегда одна на человека, а сообщений
  // будет столько, сколько у него привязанных мессенджеров.
  recipient_max_user_id?: number | null
  recipient_telegram_user_id?: number | null
  conversation_id: number | null
  /** Адрес беседы в мессенджере — им же адресуются правка и отзыв сообщения. */
  recipient_chat_id?: string | null
  recipient_name: string
  recipient_address: string
  /** Номер строки Excel в режиме повторов — им различаются доставки одному человеку. */
  source_row_number?: number | null
  sources: Array<{ type: string; target_id: number }>
  status: string
  error: string
  max_message_id?: string | null
  telegram_message_id?: string | null
  planned_at: string
  queued_at?: string | null
  sent_at?: string | null
  failed_at?: string | null
}

export interface Broadcast {
  email_enabled?: boolean
  email_available?: boolean
  email_already_dispatched?: boolean
  email_summary?: {
    counts: Record<string, number>
    quota?: {limit: number; used: number; remaining: number; timezone: string; resets_at: string}
    dispatches: {status: string; error: string}[]
    errors?: {error: string; count: number}[]
    sent_copies?: Record<string, number>
    sent_copy_errors?: {error: string; count: number}[]
    recipients?: {name: string; address: string; group_id: number | null; profile_id: number | null; status: string; error: string; sent_copy_status: string; available_at?: string | null}[]
  }
  id: number
  title: string
  content: string
  /** ФИО получателя, когда он ровно один. */
  recipient_name?: string | null
  status: string
  scheduled_at: string | null
  sent_at: string | null
  queued_at?: string | null
  cancelled_at?: string | null
  failed_at?: string | null
  created_at: string
  dispatch_task_id?: string | null
  dispatch_error?: string | null
  attachment_type?: "image" | "video" | "file" | null
  attachment_filename?: string | null
  attachment_content_type?: string | null
  attachment_size?: number | null
  attachment?: BroadcastAttachment | null
  recurrence_id?: number | null
  created_by?: string
  created_by_id?: number | null
  author_subdivision_id?: number | null
  author_subdivision_name?: string
  target_type?: BroadcastTargetType | string
  send_to_group_chats?: boolean
  group_chat_personal_messages?: boolean
  /** Опрос за баллы «Инициативного студента»: баллов за ответ; null — обычная рассылка. */
  survey_points?: number | null
  targets: BroadcastTarget[]
  buttons: BroadcastButton[]
  logs: BroadcastLog[]
  delivery_summary?: DeliveryPlanSummary
  /** Все подразделения, к которым привязана рассылка (основа unit-доступа). */
  subdivision_ids?: number[]
  can_view?: boolean
  can_edit?: boolean
  can_delete?: boolean
  can_send?: boolean
  can_cancel?: boolean
  can_duplicate?: boolean
  can_export?: boolean
  can_edit_sent_message?: boolean
}

/**
 * Разрешённые действия над КОНКРЕТНОЙ рассылкой, посчитанные бэкендом.
 *
 * Фронт не выводит их сам: только сервер знает, чья это рассылка и к каким
 * подразделениям она привязана. Флаги уже учитывают и область доступа, и статус
 * записи.
 */
export interface BroadcastCapabilities {
  can_view?: boolean
  can_edit?: boolean
  can_delete?: boolean
  can_send?: boolean
  can_cancel?: boolean
  can_duplicate?: boolean
  can_export?: boolean
  can_edit_sent_message?: boolean
}

export interface BroadcastListItem {
  id: number
  title: string
  /** Начало текста сообщения — для списков, где заголовка может не быть. */
  content_preview?: string
  recipient_name?: string | null
  status: string
  scheduled_at: string | null
  sent_at: string | null
  queued_at?: string | null
  created_at: string
  attachment_type?: "image" | "video" | "file" | null
  attachment_filename?: string | null
  attachment_content_type?: string | null
  attachment_size?: number | null
  attachment?: BroadcastAttachment | null
  recurrence_id?: number | null
  created_by?: string
  created_by_id?: number | null
  author_subdivision_id?: number | null
  author_subdivision_name?: string
  target_type?: BroadcastTargetType | string
  send_to_group_chats?: boolean
  group_chat_personal_messages?: boolean
  target_summary?: string
  target_count: number
  log_count: number
  delivery_summary?: DeliveryPlanSummary
  subdivision_ids?: number[]
  can_view?: boolean
  can_edit?: boolean
  can_delete?: boolean
  can_send?: boolean
  can_cancel?: boolean
  can_duplicate?: boolean
  can_export?: boolean
  can_edit_sent_message?: boolean
}

// Живой предпросмотр аудитории в конструкторе.
export interface AudiencePreviewRecipient {
  profile_id: number | null
  max_user_id: number | null
  telegram_user_id: number | null
  full_name: string
  roles: string[]
  recipient_type?: "employee" | "conversation"
  channel?: string
  source_row_number?: number | null
}

export interface AudiencePreview {
  summary: { total: number; deliverable: number; undeliverable: number; conversation_total?: number; student_total?: number }
  sample: AudiencePreviewRecipient[]
}

export type RecurrenceFrequency = "daily" | "weekly"

export interface BroadcastRecurrence {
  id: number
  broadcast_id: number
  broadcast_title: string
  frequency: RecurrenceFrequency
  run_time: string
  days_of_week: number[]
  timezone: string
  is_active: boolean
  created_by?: string
  created_by_id?: number | null
  author_subdivision_name?: string
  next_run_at: string | null
  last_run_at: string | null
}

// Состояние бота в беседе, как его вернул MAX при последней сверке.
export type ChatBotStatus = "active" | "left" | "removed" | "not_found" | "unknown"

export interface Conversation {
  id: number
  // `name` — как чат назвали у нас, `title` — как беседа называется в MAX.
  // `display_name` — то, что показывать: первое, иначе второе.
  name: string
  display_name: string
  title: string
  max_chat_id: string
  channel: string
  chat_type: string
  link: string
  description: string
  owner_user_id: number | null
  participants_count: number | null
  bot_status: ChatBotStatus | string
  is_active: boolean
  last_event_at: string | null
  synced_at: string | null
  sync_status: string
  sync_error: string
  study_group_id: number | null
  study_group_title: string
  created_at: string | null
}

export interface ActionLog {
  id: number
  created_at: string
  actor_type: string
  actor_id: number | null
  actor_name: string
  action: string
  entity_type: string
  entity_id: number | null
  summary: string
  details_json: Record<string, unknown>
}
