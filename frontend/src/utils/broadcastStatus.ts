// Человекочитаемые русские подписи статусов рассылки и класс бейджа под них.
// Единый справочник, чтобы виджеты (главная) и списки показывали статус одинаково.
const STATUS_LABELS: Record<string, string> = {
  draft: 'Черновик',
  scheduled: 'Запланирована',
  queued: 'В очереди',
  sending: 'Отправляется',
  sent: 'Отправлено',
  partial_failed: 'Частично с ошибками',
  failed: 'Ошибка',
  skipped: 'Пропущена по правилам аудитории',
  cancelled: 'Отменена',
  revoked: 'Отозвана',
}

const EDITABLE_BROADCAST_STATUSES = new Set([
  'draft',
  'scheduled',
  'queued',
  'failed',
  'cancelled',
])
const SENT_BROADCAST_STATUSES = new Set(['sent', 'partial_failed'])

export function isEditableBroadcastStatus(status: string | null | undefined): boolean {
  return EDITABLE_BROADCAST_STATUSES.has(status ?? '')
}

export function isSentBroadcastStatus(status: string | null | undefined): boolean {
  return SENT_BROADCAST_STATUSES.has(status ?? '')
}

// Неизвестный/пустой статус трактуем как черновик — так же, как в списках рассылок.
export function broadcastStatusLabel(status: string | null | undefined): string {
  return STATUS_LABELS[status ?? ''] ?? 'Черновик'
}

export function broadcastStatusClass(status: string | null | undefined): string {
  if (status === 'sent') return 'badge-pass'
  if (status === 'failed' || status === 'revoked') return 'badge-fail'
  // Запланированная и уже поставленная в очередь рассылка раньше выглядела как
  // черновик — оба давали серый badge-inactive. Акцентный бейдж их разделяет.
  if (status === 'scheduled' || status === 'queued') return 'badge-scheduled'
  return 'badge-inactive'
}
