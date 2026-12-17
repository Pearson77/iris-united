// Один общий Promise не допускает параллельного обновления ротационного refresh-токена.

let refreshPromise: Promise<boolean> | null = null

export function refreshSession(): Promise<boolean> {
  if (refreshPromise !== null) return refreshPromise
  refreshPromise = (async () => {
    try {
      const response = await fetch('/api/users/refresh', { method: 'POST', credentials: 'include' })
      return response.ok
    } catch {
      return false
    } finally {
      refreshPromise = null
    }
  })()
  return refreshPromise
}

// При необновляемой сессии сохраняет текущий адрес и переводит на страницу входа.
export function redirectToLogin(): void {
  if (window.location.pathname !== '/login') {
    const redirect = `${window.location.pathname}${window.location.search}`
    window.location.href = `/login?redirect=${encodeURIComponent(redirect)}`
  }
}

// Путь страницы «502»: сервер (или гейтвей перед ним) не отвечает.
export const SERVER_ERROR_PATH = '/error/502'

// Показывает страницу «Сервер временно недоступен», когда апстрим отдал 502/503/504
// или запрос вовсе не дошёл. Навигация полная (а не router.push): модули api/* не
// импортируют роутер — тот сам тянет stores/auth → api/*, и получилось бы кольцо.
// replace, а не href: запись об аварийной странице в истории не нужна, иначе «Назад»
// с любой страницы возвращало бы на неё.
export function redirectToServerError(): void {
  if (window.location.pathname !== SERVER_ERROR_PATH) {
    window.location.replace(SERVER_ERROR_PATH)
  }
}
