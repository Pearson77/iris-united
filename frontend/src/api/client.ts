// Общий fetch-клиент для маршрутов сервисов через gateway.
// Префикс сервиса уже входит в путь, а обновление сессии едино для обоих HTTP-клиентов.
import { HttpError, httpErrorMessage, shouldShowServerErrorPage } from './errors'
import { redirectToLogin, redirectToServerError, refreshSession } from './session'

type RequestOptions = {
  timeoutMs?: number
  skipRefresh?: boolean
  // Некоторые GET-запросы догружают необязательную диагностику. Их сбой должен
  // остаться локальной ошибкой виджета, а не заменять всю страницу экраном 502.
  skipServerErrorRedirect?: boolean
}

function buildInit(init: RequestInit = {}): RequestInit {
  return {
    credentials: 'include',
    ...init,
    headers: {
      ...(init.headers ?? {}),
    },
  }
}

function handleExpiredSession(): never {
  redirectToLogin()
  throw new Error('Сессия истекла')
}

async function requestJson<T>(path: string, init: RequestInit = {}, options: RequestOptions = {}): Promise<T> {
  const isRead = (init.method ?? 'GET').toUpperCase() === 'GET'
  // После обмена баллов заявка и баланс меняются в разных сервисах.
  if (isRead && (path.startsWith('/api/proactive/') || path.startsWith('/api/requests/'))) {
    init = { ...init, cache: 'no-store', headers: { ...init.headers, 'Cache-Control': 'no-cache' } }
  }
  let response: Response
  try {
    response = await fetch(path, buildInit(options.timeoutMs ? { ...init, signal: AbortSignal.timeout(options.timeoutMs) } : init))
  } catch (error) {
    if (error instanceof DOMException && (error.name === 'TimeoutError' || error.name === 'AbortError')) {
      throw new HttpError(504, 'Сервер не ответил вовремя. Нажмите «Повторить».')
    }
    // Запрос не дошёл вовсе (сеть/гейтвей лежит) — это тот же случай, что и 502.
    if (isRead && !options.skipServerErrorRedirect) redirectToServerError()
    throw new HttpError(undefined, httpErrorMessage(undefined))
  }
  let payload: unknown = null

  try {
    payload = await response.json()
  } catch {
    payload = null
  }

  if (response.status === 401 && !options.skipRefresh) {
    const refreshed = await refreshSession()
    if (!refreshed) {
      return handleExpiredSession()
    }
    return requestJson<T>(path, init, { ...options, skipRefresh: true })
  }

  if (!options.skipServerErrorRedirect && shouldShowServerErrorPage(response.status, init.method)) {
    redirectToServerError()
  }

  if (!response.ok) {
    throw new HttpError(response.status, httpErrorMessage(response.status, payload))
  }

  return payload as T
}

export async function getJson<T>(path: string, options?: RequestOptions): Promise<T> {
  return requestJson<T>(path, {}, options)
}

export async function postJson<T>(path: string, body: object = {}, options?: RequestOptions): Promise<T> {
  return requestJson<T>(
    path,
    { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) },
    options,
  )
}

export async function putJson<T>(path: string, body: object = {}, options?: RequestOptions): Promise<T> {
  return requestJson<T>(
    path,
    { method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) },
    options,
  )
}

export async function patchJson<T>(path: string, body: object = {}, options?: RequestOptions): Promise<T> {
  return requestJson<T>(
    path,
    { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) },
    options,
  )
}

export async function deleteJson<T>(path: string, options?: RequestOptions): Promise<T> {
  return requestJson<T>(path, { method: 'DELETE' }, options)
}

// DELETE с телом: нужен там, где удаление параметризовано (например, «завершить все
// сессии, кроме текущей»). Отдельная функция, чтобы обычный `deleteJson` оставался
// без тела и не смущал прокси, которые его не ждут.
export async function deleteJsonWithBody<T>(
  path: string,
  body: object = {},
  options?: RequestOptions,
): Promise<T> {
  return requestJson<T>(
    path,
    { method: 'DELETE', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) },
    options,
  )
}

// Загрузка файла (multipart). Content-Type НЕ выставляем вручную: браузер сам
// проставит его вместе с boundary, а заданный руками заголовок его сломает.
export async function postForm<T>(path: string, body: FormData, options?: RequestOptions): Promise<T> {
  return requestJson<T>(path, { method: 'POST', body }, options)
}

// Тот же multipart, но PUT: правка реквизитов уже загруженного документа —
// обновление, а не создание, и метод должен об этом говорить.
export async function putForm<T>(path: string, body: FormData, options?: RequestOptions): Promise<T> {
  return requestJson<T>(path, { method: 'PUT', body }, options)
}
