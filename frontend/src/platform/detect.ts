// Где открыт портал: в обычном браузере или мини-приложением внутри мессенджера.
//
// Основной признак — параметр `via` в адресе запуска. Адрес мини-приложения мы
// задаём сами (в BotFather для Telegram и в кабинете партнёра MAX), поэтому
// дописываем к нему `?via=telegram` или `?via=max`. Запасной признак — параметры
// запуска, которые мессенджер кладёт в хэш (`tgWebAppData` у Telegram,
// `WebAppData` у MAX).
//
// Внутренние переходы SPA параметр теряют, поэтому решение запоминается в
// sessionStorage: вкладка мини-приложения живёт ровно одну сессию запуска.
// Окончательно режим подтверждает SDK мессенджера (см. index.ts): если initData
// пуст, адрес с `via` открыли в обычном браузере, и запоминание сбрасывается.

export type PlatformKind = 'web' | 'telegram' | 'max'
export type MiniAppKind = Exclude<PlatformKind, 'web'>

const STORAGE_KEY = 'iris.platform'
const MOCK_KEY = 'iris.platform.mock'

export interface Detection {
  kind: PlatformKind
  /** Dev-режим без мессенджера: SDK подменяется моком (только в `npm run dev`). */
  mock: boolean
}

function asMiniApp(value: string | null): MiniAppKind | null {
  return value === 'telegram' || value === 'max' ? value : null
}

export function detectPlatform(): Detection {
  try {
    const params = new URLSearchParams(window.location.search)
    const hash = window.location.hash
    const kind =
      asMiniApp(params.get('via')) ??
      (/[#&]tgWebAppData=/.test(hash) ? 'telegram' : null) ??
      (/[#&]WebAppData=/.test(hash) ? 'max' : null) ??
      asMiniApp(sessionStorage.getItem(STORAGE_KEY))

    if (!kind) return { kind: 'web', mock: false }

    const mock =
      import.meta.env.DEV && (params.get('mock') === '1' || sessionStorage.getItem(MOCK_KEY) === '1')

    sessionStorage.setItem(STORAGE_KEY, kind)
    if (mock) sessionStorage.setItem(MOCK_KEY, '1')
    return { kind, mock }
  } catch {
    // sessionStorage недоступен (приватный режим старого WebView) — работаем как сайт.
    return { kind: 'web', mock: false }
  }
}

export function forgetPlatform(): void {
  try {
    sessionStorage.removeItem(STORAGE_KEY)
    sessionStorage.removeItem(MOCK_KEY)
  } catch {
    // Нечего забывать.
  }
}
