import { ref } from 'vue'
import { fetchPreferences, savePreferences } from '@/api/preferences'

// Цветовая схема бренда — третье измерение токенов рядом с `data-theme`.
// `data-theme` отвечает за светлое/тёмное оформление, `data-scheme` — за то,
// каким цветом окрашен акцент. Измерения независимы: любая схема работает в
// обеих темах.
//
// По умолчанию — фиолетовый бренд ИРИС, включая уже существующих пользователей
// (ни в localStorage, ни в профиле у них ничего не записано). Зелёный остаётся
// доступен как прежняя гамма: вёрстка и функции при переключении не меняются.
//
// Хранение двухуровневое. Профиль — источник правды, чтобы выбор переезжал на
// другое устройство; localStorage — быстрый кеш, который вместе с инлайновым
// скриптом в index.html закрывает первый кадр, пока профиль ещё не загружен.
//
// Важно: схема переопределяет только токены акцента. Статусные цвета
// (--success, --danger, --badge-*) не зависят от неё ни при каком выборе —
// иначе «Отправлено» снова слилось бы с брендом, что и чинил ребрендинг.

export type SchemeMode = 'violet' | 'green'

const STORAGE_KEY = 'scheme'
const DEFAULT_SCHEME: SchemeMode = 'violet'

const scheme = ref<SchemeMode>(DEFAULT_SCHEME)

function normalize(value: string | null): SchemeMode | null {
  return value === 'violet' || value === 'green' ? value : null
}

function apply(next: SchemeMode) {
  scheme.value = next
  localStorage.setItem(STORAGE_KEY, next)
  document.documentElement.setAttribute('data-scheme', next)
}

function initScheme() {
  apply(normalize(localStorage.getItem(STORAGE_KEY)) ?? DEFAULT_SCHEME)
}

// Догрузка выбора из профиля. Вызывается после авторизации: до неё запрос
// вернул бы 401. Расхождение с кешем — нормальная ситуация (первый заход с
// нового устройства), поэтому просто применяем серверное значение.
async function syncSchemeFromProfile() {
  try {
    const prefs = await fetchPreferences()
    const stored = normalize(prefs.ui_scheme)
    if (stored && stored !== scheme.value) apply(stored)
  } catch {
    // Настройка оформления не стоит того, чтобы ронять загрузку страницы:
    // локального кеша достаточно для корректного вида.
  }
}

// Выход из аккаунта: кеш в localStorage принадлежал прежнему пользователю.
// Пустой `ui_scheme` в профиле интерфейс не перекрашивает, поэтому без сброса
// следующий вошедший, который схему никогда не выбирал, остался бы в чужой
// гамме до тех пор, пока не выберет свою.
function resetScheme() {
  localStorage.removeItem(STORAGE_KEY)
  scheme.value = DEFAULT_SCHEME
  document.documentElement.setAttribute('data-scheme', DEFAULT_SCHEME)
}

function setScheme(next: SchemeMode) {
  apply(next)
  // Не ждём ответа: интерфейс уже перекрашен, а сохранение в профиль — фоновая
  // операция, чей провал не должен откатывать видимый выбор.
  void savePreferences({ ui_scheme: next }).catch(() => {})
}

export function useScheme() {
  return { scheme, initScheme, setScheme, resetScheme, syncSchemeFromProfile }
}
