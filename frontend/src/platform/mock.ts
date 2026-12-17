import type { Insets, MiniAppSdk } from './bridge'
import type { MiniAppKind } from './detect'

// Мок SDK мессенджера для разработки: открыть `http://127.0.0.1:5173/?via=telegram&mock=1`
// (или `via=max`). Подключается только в `npm run dev` (import.meta.env.DEV) и в
// сборку не попадает.
//
// Рисует поверх страницы полосу «шапки мессенджера» с системной кнопкой «Назад» и
// переключателем темы — так в обычном браузере видно и проверяемо всё, что
// платформенный слой делает внутри Telegram: скрытую шапку портала, отступ от
// панели мессенджера, «Назад», смену темы. Цвета здесь литералами намеренно: это
// имитация чужого интерфейса, а не часть оформления портала.

type Handler = () => void

const HEADER_HEIGHT = 44
const GESTURE_BAR = 20

export function installMock(kind: MiniAppKind): void {
  const listeners = new Map<string, Set<Handler>>()
  const backHandlers = new Set<Handler>()
  const emit = (event: string) => listeners.get(event)?.forEach((handler) => handler())

  const bar = document.createElement('div')
  bar.dataset.mockMessengerHeader = kind
  Object.assign(bar.style, {
    position: 'fixed',
    top: '0',
    left: '0',
    right: '0',
    zIndex: '3000',
    height: `${HEADER_HEIGHT}px`,
    display: 'flex',
    alignItems: 'center',
    gap: '10px',
    padding: '0 10px',
    font: '600 15px system-ui, sans-serif',
    background: '#517da2',
    color: '#ffffff',
    borderBottom: '1px solid rgba(0, 0, 0, 0.12)',
  })

  const back = document.createElement('button')
  back.type = 'button'
  back.textContent = '‹ Назад'
  back.hidden = true
  Object.assign(back.style, { border: '0', background: 'none', color: 'inherit', font: 'inherit', cursor: 'pointer' })
  back.addEventListener('click', () => backHandlers.forEach((handler) => handler()))

  const title = document.createElement('span')
  title.textContent = kind === 'telegram' ? 'Telegram · мок' : 'MAX · мок'
  title.style.flex = '1'

  const themeToggle = document.createElement('button')
  themeToggle.type = 'button'
  themeToggle.textContent = '◐'
  themeToggle.title = 'Сменить тему мессенджера'
  Object.assign(themeToggle.style, { border: '0', background: 'none', color: 'inherit', font: 'inherit', cursor: 'pointer' })

  bar.append(back, title, themeToggle)
  document.body.append(bar)

  const safeArea: Insets = { top: 0, right: 0, bottom: GESTURE_BAR, left: 0 }
  const contentSafeArea: Insets = { top: HEADER_HEIGHT, right: 0, bottom: 0, left: 0 }

  const sdk: MiniAppSdk = {
    initData: `query_id=mock&user=${encodeURIComponent('{"id":1,"first_name":"Мок"}')}&hash=mock`,
    platform: 'mock',
    version: kind === 'telegram' ? '8.0' : '25.1.0',
    viewportStableHeight: window.innerHeight,
    BackButton: {
      get isVisible() {
        return !back.hidden
      },
      show: () => {
        back.hidden = false
      },
      hide: () => {
        back.hidden = true
      },
      onClick: (handler) => void backHandlers.add(handler),
      offClick: (handler) => void backHandlers.delete(handler),
    },
    ready: () => console.info(`[${kind} mock] ready`),
    enableClosingConfirmation: () => console.info(`[${kind} mock] подтверждение закрытия: вкл`),
    disableClosingConfirmation: () => console.info(`[${kind} mock] подтверждение закрытия: выкл`),
    openLink: (url) => {
      console.info(`[${kind} mock] openLink`, url)
      window.open(url, '_blank', 'noopener')
    },
  }

  // Возможности, которых у MAX Bridge нет (тема, безопасная зона, события,
  // цвета панелей), мок MAX тоже не даёт — иначе он проверял бы не то.
  if (kind === 'telegram') {
    let dark = window.matchMedia('(prefers-color-scheme: dark)').matches
    // Геттер через defineProperty: Object.assign скопировал бы его значение на
    // момент вызова, и тема мока застыла бы.
    Object.defineProperty(sdk, 'colorScheme', {
      get: () => (dark ? 'dark' : 'light'),
      configurable: true,
    })
    Object.assign(sdk, {
      safeAreaInset: safeArea,
      contentSafeAreaInset: contentSafeArea,
      expand: () => {},
      disableVerticalSwipes: () => {},
      setHeaderColor: (color: string) => {
        bar.style.background = color
        bar.style.color = dark ? '#ffffff' : '#000000'
      },
      setBackgroundColor: () => {},
      setBottomBarColor: () => {},
      openTelegramLink: (url: string) => console.info('[telegram mock] openTelegramLink', url),
      onEvent: (event: string, handler: Handler) => {
        if (!listeners.has(event)) listeners.set(event, new Set())
        listeners.get(event)?.add(handler)
      },
      offEvent: (event: string, handler: Handler) => void listeners.get(event)?.delete(handler),
      isVersionAtLeast: () => true,
    } satisfies Partial<MiniAppSdk>)

    themeToggle.addEventListener('click', () => {
      dark = !dark
      emit('themeChanged')
    })
    window.addEventListener('resize', () => {
      sdk.viewportStableHeight = window.innerHeight
      emit('viewportChanged')
    })
    window.Telegram = { WebApp: sdk }
  } else {
    themeToggle.hidden = true
    // MAX не сообщает о своей шапке, поэтому отступ от неё — через padding страницы.
    document.body.style.paddingTop = `${HEADER_HEIGHT}px`
    window.WebApp = sdk
  }
}
