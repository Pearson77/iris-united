import { readonly, ref, type Ref } from 'vue'

// Брейкпоинты оболочки для скриптов. Вёрстка решается в CSS, а здесь — только то,
// что меняет разметку: таб-бар вместо вкладок хедера, лист снизу вместо
// выпадающего списка, отправка сообщения по Enter. Значения обязаны совпадать с
// @media в style.css (см. комментарий у токенов геометрии в :root): переменные в
// медиазапросах не работают, поэтому это вторая копия, и меняются они вместе.
export const PHONE_QUERY = '(max-width: 760px)'
export const COMPACT_QUERY = '(max-width: 1080px)'
export const TOUCH_QUERY = '(pointer: coarse)'

// Общий синглтон на уровне модуля, как в useTheme: подписка на matchMedia одна
// на всё приложение, а не по одной на каждый выпадающий список.
const isPhone = ref(false)
const isCompact = ref(false)
const isTouch = ref(false)

// Ссылки на MediaQueryList держим сами: браузер не обязан хранить объект, у
// которого не осталось владельца, вместе с его подпиской.
const lists: MediaQueryList[] = []

function bind(query: string, target: Ref<boolean>) {
  const list = window.matchMedia(query)
  target.value = list.matches
  list.addEventListener('change', (event) => {
    target.value = event.matches
  })
  lists.push(list)
}

function init() {
  if (lists.length || typeof window === 'undefined' || !window.matchMedia) return
  bind(PHONE_QUERY, isPhone)
  bind(COMPACT_QUERY, isCompact)
  bind(TOUCH_QUERY, isTouch)
}

export function useBreakpoint() {
  init()
  return {
    isPhone: readonly(isPhone),
    isCompact: readonly(isCompact),
    isTouch: readonly(isTouch),
  }
}
