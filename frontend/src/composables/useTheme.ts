import { ref } from 'vue'

// Тема — общий синглтон на уровне модуля, чтобы обе оболочки (портал и
// администрирование) и хедер делили одно состояние переключателя.
//
// Режимов три: явные «светлая»/«тёмная» и «системная», которая следует за
// настройкой ОС в реальном времени. Хранится всё в том же ключе localStorage, что и
// раньше, поэтому уже сохранённые 'light'/'dark' остаются валидными без миграции.

export type ThemeMode = 'light' | 'dark' | 'system'

const STORAGE_KEY = 'theme'
const DARK_QUERY = '(prefers-color-scheme: dark)'

const mode = ref<ThemeMode>('system')
const isDark = ref(false)

// Тема, которую диктует мессенджер, когда портал открыт мини-приложением внутри
// Telegram/MAX. Она сильнее выбора пользователя: светлая страница посреди тёмного
// Telegram выглядит чужой. В localStorage её не пишем — это свойство окружения, а
// не выбор, и в обычном браузере должна остаться прежняя тема.
const platformScheme = ref<'light' | 'dark' | null>(null)

function prefersDark(): boolean {
  return window.matchMedia(DARK_QUERY).matches
}

function readStoredMode(): ThemeMode {
  const stored = localStorage.getItem(STORAGE_KEY)
  return stored === 'light' || stored === 'dark' || stored === 'system' ? stored : 'system'
}

// Применить режим к документу. Системный разворачивается в конкретную тему здесь и
// только здесь — дальше по коду существует лишь `data-theme` со значением light/dark.
function apply(next: ThemeMode) {
  mode.value = next
  const resolved = platformScheme.value ?? (next === 'system' ? (prefersDark() ? 'dark' : 'light') : next)
  isDark.value = resolved === 'dark'
  document.documentElement.setAttribute('data-theme', resolved)
}

function onSystemChange() {
  if (mode.value === 'system') apply('system')
}

// Ссылку на MediaQueryList держим на уровне модуля: браузер не обязан хранить
// объект, у которого не осталось владельца, вместе с его подпиской.
let systemQuery: MediaQueryList | null = null

function initTheme() {
  apply(readStoredMode())
  // Раньше системная тема читалась ровно один раз при первом заходе; теперь режим
  // «Системная» реагирует на переключение темы в ОС без перезагрузки страницы.
  if (!systemQuery) {
    systemQuery = window.matchMedia(DARK_QUERY)
    systemQuery.addEventListener('change', onSystemChange)
  }
}

function setMode(next: ThemeMode) {
  localStorage.setItem(STORAGE_KEY, next)
  apply(next)
}

// Кнопка в шапке: всегда задаёт явную тему, противоположную текущей видимой.
function toggleTheme() {
  setMode(isDark.value ? 'light' : 'dark')
}

// Вызывает только src/platform: null возвращает управление выбору пользователя.
function setPlatformScheme(scheme: 'light' | 'dark' | null) {
  platformScheme.value = scheme
  apply(mode.value)
}

export function useTheme() {
  return { isDark, mode, platformScheme, initTheme, setMode, toggleTheme, setPlatformScheme }
}
