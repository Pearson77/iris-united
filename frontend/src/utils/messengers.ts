// Подпись о привязанных мессенджерах получателя.
//
// Сообщение уходит во ВСЕ привязанные мессенджеры, поэтому «без бота» — это только
// тот, у кого не привязано ни одного: человек с одним лишь Telegram вполне достижим.

export interface MessengerBindings {
  // Профильные API отдают BIGINT строкой без потери точности; старые sender/audience
  // контракты пока используют JSON-числа. Для проверки наличия подходят оба вида.
  max_user_id?: string | number | null
  telegram_user_id?: string | number | null
}

/** Список привязок: `MAX`, `TG`, `MAX + TG` — либо "" если бота нет. */
export function messengerList(p: MessengerBindings): string {
  const bound: string[] = []
  if (p.max_user_id != null) bound.push('MAX')
  if (p.telegram_user_id != null) bound.push('TG')
  return bound.join(' + ')
}

export function hasMessenger(p: MessengerBindings): boolean {
  return p.max_user_id != null || p.telegram_user_id != null
}

/** Готовая приписка к имени в списках: ` · MAX + TG` или ` · без бота`. */
export function messengerNote(p: MessengerBindings): string {
  return ` · ${messengerList(p) || 'без бота'}`
}

// Канал переписки. Отдельно от привязок профиля: тред принадлежит конкретному
// аккаунту мессенджера, и подпись под ним говорит именно о треде.
export interface DialogChannelSource {
  channel?: string
  channels?: string[]
  last_channel?: string
}

/**
 * Канал треда: `channel` нового бэкенда, иначе — по остальным полям.
 *
 * Угадывать канал по принципу «не MAX, значит Telegram» нельзя: поле приходит
 * пустым у треда без привязанного бота и вовсе отсутствует, пока бэкенд старой
 * версии, — и MAX-переписка подписывалась бы телеграмом. Неизвестный канал
 * остаётся неизвестным.
 */
export function dialogChannel(d: DialogChannelSource): 'max' | 'telegram' | null {
  // `channels` берём только когда он однозначен: у старого бэкенда это список
  // привязок собеседника, и при двух ботах он не говорит о канале ничего.
  const single = d.channels?.length === 1 ? d.channels[0] : undefined
  for (const value of [d.channel, d.last_channel, single]) {
    if (value === 'max' || value === 'telegram') return value
  }
  return null
}

/** Подпись канала треда: `MAX`, `TG`/`Telegram` либо «без бота». */
export function dialogChannelLabel(d: DialogChannelSource, short = false): string {
  const channel = dialogChannel(d)
  if (channel === 'max') return 'MAX'
  if (channel === 'telegram') return short ? 'TG' : 'Telegram'
  return 'без бота'
}
