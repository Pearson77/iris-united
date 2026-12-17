// Подпись «последнего захода на сайт». Бэкенд отмечает его и при входе по паролю,
// и при обновлении сессии из браузера, поэтому это дата последней работы человека
// в портале, а не только ввода пароля.
import { formatDateTime } from './datetime'

/**
 * `hasAccount === false` — заходить человеку нечем, и прочерк честнее «не заходил»;
 * `null` в самой дате означает, что учётка есть, но в портал ещё не входили (либо
 * не входили с появления отметки — миграция 0025 заполнила её только тем, у кого
 * на тот момент была живая сессия).
 */
export function lastLoginLabel(
  value: string | null | undefined,
  hasAccount: boolean | null = true,
): string {
  if (hasAccount === false) return '—'
  if (!value) return 'Не заходил'
  return formatDateTime(value)
}
