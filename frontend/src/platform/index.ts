import { reactive } from 'vue'
import { useTheme } from '@/composables/useTheme'
import { createBridge, type PlatformBridge } from './bridge'
import { detectPlatform, forgetPlatform, type MiniAppKind, type PlatformKind } from './detect'

// Платформенный слой мини-приложений Telegram и MAX.
//
// Что он делает, когда портал открыт внутри мессенджера:
//   - подключает SDK мессенджера (только в этом режиме: обычный сайт сторонних
//     скриптов не грузит);
//   - отдаёт мессенджеру безопасную зону и высоту окна через токены --safe-* и
//     --app-height (style.css), тему — через useTheme;
//   - красит панели мессенджера в цвет страницы;
//   - открывает внешние ссылки через мессенджер, а не внутри окна приложения.
// «Назад» и подтверждение закрытия подключает AppLayout, ограничение разделов —
// router (navigation.ts, MINI_APP_SECTIONS).
//
// Вход по initData сюда не входит: сессия пока та же cookie, что и на сайте.

export type { PlatformBridge } from './bridge'
export type { PlatformKind } from './detect'

const SDK_URL: Record<MiniAppKind, string> = {
  telegram: 'https://telegram.org/js/telegram-web-app.js',
  max: 'https://st.max.ru/js/max-web-app.js',
}

export const platformState = reactive<{ kind: PlatformKind; ready: boolean }>({
  kind: 'web',
  ready: false,
})

let bridge: PlatformBridge | null = null

export function getBridge(): PlatformBridge | null {
  return bridge
}

export function isMiniApp(): boolean {
  return platformState.kind !== 'web'
}

// Открыть адрес вне портала: в мини-приложении — через мессенджер (внешний
// браузер), на сайте — в новой вкладке.
export function openExternal(url: string): void {
  if (bridge) bridge.openLink(url)
  else window.open(url, '_blank', 'noopener')
}

// Синхронная часть — до монтирования приложения: роутер и оболочка сразу знают
// режим. SDK догружается асинхронно.
export async function initPlatform(): Promise<void> {
  const { kind, mock } = detectPlatform()
  if (kind === 'web') return
  platformState.kind = kind
  document.documentElement.dataset.platform = kind
  await connect(kind, mock)
}

function loadScript(src: string): Promise<void> {
  return new Promise((resolve, reject) => {
    const script = document.createElement('script')
    script.src = src
    script.async = true
    script.onload = () => resolve()
    script.onerror = () => reject(new Error(`Не удалось загрузить ${src}`))
    document.head.appendChild(script)
  })
}

async function connect(kind: MiniAppKind, mock: boolean): Promise<void> {
  try {
    if (import.meta.env.DEV && mock) {
      const { installMock } = await import('./mock')
      installMock(kind)
    } else {
      await loadScript(SDK_URL[kind])
    }
  } catch {
    // Нет связи с CDN мессенджера. Без SDK нет ни системной «Назад», ни темы —
    // показываем обычный сайт с его шапкой, а не оболочку без навигации.
    fallBackToWeb()
    return
  }

  const sdk = kind === 'telegram' ? window.Telegram?.WebApp : window.WebApp
  // SDK подключается на любой странице, но initData ему даёт только мессенджер:
  // пустая строка значит, что адрес с ?via открыли в обычном браузере.
  if (!sdk?.initData) {
    fallBackToWeb()
    return
  }
  attach(createBridge(kind, sdk))
}

function fallBackToWeb(): void {
  forgetPlatform()
  platformState.kind = 'web'
  delete document.documentElement.dataset.platform
}

function attach(next: PlatformBridge): void {
  bridge = next
  next.start()
  syncInsets()
  syncHeight()
  syncTheme()
  next.on('insets', syncInsets)
  next.on('viewport', syncHeight)
  next.on('theme', syncTheme)
  document.addEventListener('click', openExternalLinks, true)
  platformState.ready = true
}

const rootStyle = () => document.documentElement.style

function syncInsets(): void {
  const insets = bridge?.insets()
  if (!insets) return
  const style = rootStyle()
  style.setProperty('--safe-top', `${insets.top}px`)
  style.setProperty('--safe-right', `${insets.right}px`)
  style.setProperty('--safe-bottom', `${insets.bottom}px`)
  style.setProperty('--safe-left', `${insets.left}px`)
}

function syncHeight(): void {
  const height = bridge?.stableHeight()
  if (height) rootStyle().setProperty('--app-height', `${height}px`)
}

function syncTheme(): void {
  if (!bridge) return
  useTheme().setPlatformScheme(bridge.colorScheme())
  // Шапка и фон мессенджера — в цвет страницы, нижняя панель — в цвет таб-бара.
  // Цвета читаются из уже применённых токенов, а не дублируют палитру здесь.
  requestAnimationFrame(() => {
    const styles = getComputedStyle(document.documentElement)
    const token = (name: string) => styles.getPropertyValue(name).trim()
    bridge?.setChromeColors({ header: token('--bg'), background: token('--bg'), bottomBar: token('--surface') })
  })
}

// Ссылка на другой сайт внутри окна мини-приложения заменила бы портал, и
// вернуться было бы нечем. Перехватываем её и открываем через мессенджер.
// Ссылки портала на самого себя (SPA, вложения из /api) остаются как есть.
function openExternalLinks(event: MouseEvent): void {
  if (!bridge || event.defaultPrevented || event.button !== 0) return
  const anchor = (event.target as Element | null)?.closest?.('a[href]') as HTMLAnchorElement | null
  if (!anchor) return
  let url: URL
  try {
    url = new URL(anchor.href, window.location.href)
  } catch {
    return
  }
  if (url.origin === window.location.origin || !/^https?:$/.test(url.protocol)) return
  event.preventDefault()
  bridge.openLink(url.toString())
}
