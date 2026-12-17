import type { MiniAppKind } from './detect'

// Единый интерфейс поверх SDK мессенджеров: Telegram.WebApp
// (core.telegram.org/bots/webapps) и MAX Bridge (dev.max.ru/docs/webapps/bridge).
// Остальной код портала знает только PlatformBridge и не разбирается, в каком
// мессенджере он открыт и какой версии этот мессенджер.

export interface Insets {
  top: number
  right: number
  bottom: number
  left: number
}

type Handler = () => void

interface SdkBackButton {
  isVisible?: boolean
  show?(): void
  hide?(): void
  onClick?(handler: Handler): void
  offClick?(handler: Handler): void
}

// Общее подмножество Telegram.WebApp и MAX WebApp. Всё необязательно: набор
// возможностей зависит от мессенджера и его версии, и отсутствующий метод —
// обычная ситуация, а не ошибка.
export interface MiniAppSdk {
  initData?: string
  platform?: string
  version?: string
  colorScheme?: 'light' | 'dark'
  viewportStableHeight?: number
  safeAreaInset?: Partial<Insets>
  contentSafeAreaInset?: Partial<Insets>
  BackButton?: SdkBackButton
  ready?(): void
  expand?(): void
  disableVerticalSwipes?(): void
  enableClosingConfirmation?(): void
  disableClosingConfirmation?(): void
  setHeaderColor?(color: string): void
  setBackgroundColor?(color: string): void
  setBottomBarColor?(color: string): void
  openLink?(url: string): void
  openTelegramLink?(url: string): void
  openMaxLink?(url: string): void
  onEvent?(event: string, handler: Handler): void
  offEvent?(event: string, handler: Handler): void
  isVersionAtLeast?(version: string): boolean
}

declare global {
  interface Window {
    Telegram?: { WebApp?: MiniAppSdk }
    WebApp?: MiniAppSdk
  }
}

export type BridgeEvent = 'theme' | 'insets' | 'viewport'

export interface PlatformBridge {
  kind: MiniAppKind
  /**
   * Подписанные мессенджером параметры запуска. Портал их пока не использует:
   * вход по ним — отдельная задача бэкенда (проверка подписи в users-service).
   */
  initData: string
  /** Тема мессенджера; null — мессенджер её не сообщает (MAX). */
  colorScheme(): 'light' | 'dark' | null
  /** Системная безопасная зона плюс зона под панелями мессенджера. */
  insets(): Insets | null
  /** Высота окна мини-приложения без промежуточных значений анимации. */
  stableHeight(): number | null
  on(event: BridgeEvent, handler: Handler): () => void
  backButton: {
    show(): void
    hide(): void
    /** Возвращает отписку. */
    onClick(handler: Handler): () => void
  }
  openLink(url: string): void
  setClosingConfirmation(enabled: boolean): void
  setChromeColors(colors: { header: string; background: string; bottomBar: string }): void
  /** Сообщить мессенджеру, что страница готова, и развернуть окно. */
  start(): void
}

// События SDK для наших событий. В MAX Bridge событий темы, безопасной зоны и
// вьюпорта нет — подписка на них там ничего не делает.
const EVENTS: Record<MiniAppKind, Record<BridgeEvent, string[]>> = {
  telegram: {
    theme: ['themeChanged'],
    insets: ['safeAreaChanged', 'contentSafeAreaChanged'],
    viewport: ['viewportChanged'],
  },
  max: { theme: [], insets: [], viewport: [] },
}

// Метод, которого нет в этой версии клиента, Telegram отмечает предупреждением в
// консоли, а часть клиентов — исключением. Ни то, ни другое не должно ронять
// портал: без цвета шапки или подтверждения закрытия им всё равно можно пользоваться.
function safely(action: () => void): void {
  try {
    action()
  } catch {
    // Метод не поддерживается этой версией клиента.
  }
}

function sumInsets(system?: Partial<Insets>, content?: Partial<Insets>): Insets | null {
  if (!system && !content) return null
  const side = (key: keyof Insets) => (system?.[key] ?? 0) + (content?.[key] ?? 0)
  return { top: side('top'), right: side('right'), bottom: side('bottom'), left: side('left') }
}

function hostOf(url: string): string {
  try {
    return new URL(url).hostname
  } catch {
    return ''
  }
}

// Цвета панелей Telegram принимает только в виде #RRGGBB.
const HEX_COLOR = /^#[0-9a-f]{6}$/i

export function createBridge(kind: MiniAppKind, sdk: MiniAppSdk): PlatformBridge {
  const telegram = kind === 'telegram'
  // Версии Telegram сравнимы («7.10»), у MAX формат другой (год.сборка.патч), и
  // проверка по версии там не нужна: чего нет, того просто нет в объекте.
  const atLeast = (version: string) => !telegram || (sdk.isVersionAtLeast?.(version) ?? false)

  return {
    kind,
    initData: sdk.initData ?? '',

    colorScheme: () => sdk.colorScheme ?? null,

    insets: () => sumInsets(sdk.safeAreaInset, sdk.contentSafeAreaInset),

    stableHeight: () =>
      sdk.viewportStableHeight && sdk.viewportStableHeight > 0 ? sdk.viewportStableHeight : null,

    on(event, handler) {
      const names = EVENTS[kind][event]
      if (!sdk.onEvent || !names.length) return () => {}
      names.forEach((name) => safely(() => sdk.onEvent?.(name, handler)))
      return () => names.forEach((name) => safely(() => sdk.offEvent?.(name, handler)))
    },

    backButton: {
      show: () => safely(() => sdk.BackButton?.show?.()),
      hide: () => safely(() => sdk.BackButton?.hide?.()),
      onClick(handler) {
        safely(() => sdk.BackButton?.onClick?.(handler))
        return () => safely(() => sdk.BackButton?.offClick?.(handler))
      },
    },

    // Ссылка на сам мессенджер открывается внутри него (чат, канал, бот), любая
    // другая — во внешнем браузере: внутри окна мини-приложения чужой сайт
    // заменил бы портал без пути назад.
    openLink(url) {
      const host = hostOf(url)
      if (telegram && host === 't.me' && sdk.openTelegramLink) {
        safely(() => sdk.openTelegramLink?.(url))
      } else if (!telegram && host === 'max.ru' && sdk.openMaxLink) {
        safely(() => sdk.openMaxLink?.(url))
      } else if (sdk.openLink) {
        safely(() => sdk.openLink?.(url))
      } else {
        window.open(url, '_blank', 'noopener')
      }
    },

    setClosingConfirmation(enabled) {
      if (!atLeast('6.2')) return
      safely(() => (enabled ? sdk.enableClosingConfirmation?.() : sdk.disableClosingConfirmation?.()))
    },

    // MAX Bridge цвета своих панелей настраивать не даёт.
    setChromeColors({ header, background, bottomBar }) {
      if (!telegram) return
      if (HEX_COLOR.test(header) && atLeast('6.9')) safely(() => sdk.setHeaderColor?.(header))
      if (HEX_COLOR.test(background) && atLeast('6.1')) safely(() => sdk.setBackgroundColor?.(background))
      if (HEX_COLOR.test(bottomBar) && atLeast('7.10')) safely(() => sdk.setBottomBarColor?.(bottomBar))
    },

    start() {
      safely(() => sdk.ready?.())
      if (!telegram) return
      // Telegram открывает мини-приложение на полэкрана; переписке и спискам
      // нужна вся высота.
      safely(() => sdk.expand?.())
      // Иначе жест прокрутки ленты вниз у верхнего края сворачивает приложение.
      if (atLeast('7.7')) safely(() => sdk.disableVerticalSwipes?.())
    },
  }
}
