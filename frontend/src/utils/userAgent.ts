// Разбор User-Agent для списка «Активные сессии»: человеку нужно узнать свой вход,
// а не прочитать заголовок. Точность здесь не требуется и недостижима — строку
// присылает клиент, и подделать её ничего не стоит; на решениях доступа она не
// участвует, только на подписи в интерфейсе.

export type DeviceKind = 'desktop' | 'mobile' | 'unknown'

export interface DeviceInfo {
  /** «Chrome 120», «Safari», пустая строка — если распознать не удалось. */
  browser: string
  /** «Windows», «Android», …; пустая строка, если неизвестно. */
  os: string
  kind: DeviceKind
}

const UNKNOWN: DeviceInfo = { browser: '', os: '', kind: 'unknown' }

// Порядок важен: Edge, Opera и Яндекс.Браузер представляются ещё и как Chrome,
// поэтому проверяются раньше него, а Safari — последним, так как его подпись есть
// почти во всех WebKit-браузерах.
const BROWSERS: { name: string; test: RegExp }[] = [
  { name: 'Edge', test: /Edg(?:e|A|iOS)?\/(\d+)/ },
  { name: 'Opera', test: /(?:OPR|OPiOS|Opera)\/(\d+)/ },
  { name: 'Яндекс.Браузер', test: /YaBrowser\/(\d+)/ },
  { name: 'Firefox', test: /(?:Firefox|FxiOS)\/(\d+)/ },
  { name: 'Chrome', test: /(?:Chrome|CriOS|Chromium)\/(\d+)/ },
  { name: 'Safari', test: /Version\/(\d+).*Safari/ },
]

const SYSTEMS: { name: string; test: RegExp }[] = [
  { name: 'Windows', test: /Windows NT/ },
  { name: 'Android', test: /Android/ },
  { name: 'iOS', test: /iPhone|iPad|iPod/ },
  { name: 'macOS', test: /Mac OS X|Macintosh/ },
  { name: 'Linux', test: /Linux|X11/ },
]

export function describeUserAgent(ua: string | null | undefined): DeviceInfo {
  if (!ua) return UNKNOWN
  let browser = ''
  for (const candidate of BROWSERS) {
    const match = candidate.test.exec(ua)
    if (match) {
      browser = match[1] ? `${candidate.name} ${match[1]}` : candidate.name
      break
    }
  }
  let os = ''
  for (const candidate of SYSTEMS) {
    if (candidate.test.test(ua)) {
      os = candidate.name
      break
    }
  }
  const mobile = /Android|iPhone|iPad|iPod|Mobile|Windows Phone/.test(ua)
  const kind: DeviceKind = mobile ? 'mobile' : browser || os ? 'desktop' : 'unknown'
  return { browser, os, kind }
}

/** Подпись строки сессии: «Chrome 120 · Windows». */
export function deviceLabel(ua: string | null | undefined): string {
  const { browser, os } = describeUserAgent(ua)
  const parts = [browser, os].filter(Boolean)
  return parts.length ? parts.join(' · ') : 'Неизвестное устройство'
}
