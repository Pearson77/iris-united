// Telegram-бот живёт в том же bot-service, что и MAX, поэтому и health у них общий:
// один процесс, одна проверка, разные ветки ответа. Апдейты бот принимает вебхуком —
// «процесс жив» больше не значит «бот работает»: незарегистрированный или недоступный
// снаружи вебхук выглядит как полностью исправный сервис, который ничего не получает.
import { getBotHealth, type BotChannelHealth } from './bot'

// Статус процесса общий на оба бота, остальное — из ветки своего канала.
export type TelegramBotHealth = BotChannelHealth & { status: string }

export async function getTelegramBotHealth(): Promise<TelegramBotHealth> {
  const health = await getBotHealth()
  return { status: health.status, ...health.channels.telegram }
}
