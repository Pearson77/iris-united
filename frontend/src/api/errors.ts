// Единый русскоязычный словарь ошибок HTTP. Оба клиента (fetch-based client.ts и
// axios-based httpClient.ts) приводят любую неудачу к Error с текстом отсюда, чтобы
// во вьюхах не всплывали ни «Request failed: 500», ни axios-ное «Request failed with
// status code 400». Бэкенд отдаёт `detail` уже по-русски — он всегда приоритетнее
// обобщённого текста по статусу.

// Статусы, при которых сервер (или гейтвей перед ним) недоступен: показываем не
// сообщение об операции, а страницу «502» — /error/502.
export const GATEWAY_DOWN_STATUSES = [502, 503, 504]

export function isGatewayDown(status: number | undefined): boolean {
  return status !== undefined && GATEWAY_DOWN_STATUSES.includes(status)
}

/**
 * Уводить ли на страницу «502» вместо показа сообщения об ошибке.
 *
 * Только для чтения (GET): страница всё равно не наполнится данными, и целая
 * страница статуса честнее, чем пустой экран. На записи (POST/PUT/DELETE) уводить
 * нельзя — это выбросило бы пользователя из наполовину заполненной формы; там
 * недоступность сервера показывается обычным уведомлением.
 */
export function shouldShowServerErrorPage(status: number | undefined, method?: string): boolean {
  const verb = (method ?? 'GET').toUpperCase()
  return (verb === 'GET' || verb === 'HEAD') && isGatewayDown(status)
}

const BY_STATUS: Record<number, string> = {
  400: 'Некорректный запрос',
  401: 'Сессия истекла, войдите заново',
  403: 'Доступ запрещён',
  404: 'Не найдено',
  405: 'Действие недоступно',
  408: 'Сервер не ответил вовремя',
  409: 'Конфликт данных: запись уже изменена',
  413: 'Файл слишком большой',
  422: 'Данные заполнены неверно',
  429: 'Слишком много запросов, попробуйте позже',
  500: 'Внутренняя ошибка сервера',
  502: 'Сервер временно недоступен, ведутся технические работы',
  503: 'Сервер временно недоступен, ведутся технические работы',
  504: 'Сервер не отвечает, попробуйте позже',
}

/** Текст ошибки по статусу ответа. */
export function messageForStatus(status: number | undefined): string {
  if (status === undefined) return 'Нет связи с сервером'
  return BY_STATUS[status] ?? `Ошибка сервера (${status})`
}

/** `detail` из тела ответа FastAPI, если он там есть и это строка. */
export function detailFromPayload(payload: unknown): string | null {
  if (payload === null || typeof payload !== 'object') return null
  const detail = (payload as { detail?: unknown }).detail
  if (typeof detail === 'string' && detail.trim()) return detail
  // Ошибка валидации pydantic: список объектов с `msg`.
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => (item && typeof item === 'object' ? (item as { msg?: unknown }).msg : null))
      .filter((msg): msg is string => typeof msg === 'string' && msg.trim().length > 0)
    if (messages.length) return messages.join('; ')
  }
  return null
}

/** Итоговый текст: `detail` бэкенда, иначе обобщённый текст по статусу. */
export function httpErrorMessage(status: number | undefined, payload?: unknown): string {
  return detailFromPayload(payload) ?? messageForStatus(status)
}

/** Ошибка запроса с сохранённым статусом: страницы отличают 403/404 от прочих сбоев. */
export class HttpError extends Error {
  readonly status: number | undefined

  constructor(status: number | undefined, message: string) {
    super(message)
    this.name = 'HttpError'
    this.status = status
  }
}

/** Статус ответа из пойманной ошибки — и от HttpError (fetch), и от AxiosError. */
export function errorStatus(error: unknown): number | undefined {
  if (error === null || typeof error !== 'object') return undefined
  const own = (error as { status?: unknown }).status
  if (typeof own === 'number') return own
  const response = (error as { response?: { status?: unknown } }).response
  if (response && typeof response.status === 'number') return response.status
  return undefined
}
