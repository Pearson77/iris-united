import { getActivePinia, type Pinia, type PiniaPluginContext } from 'pinia'

// Сброс кэша фронтенда. Данные, которые сторы держат между переходами
// (справочники, списки рассылок, переписки, статистика), принадлежат тому, кто
// вошёл. После выхода они обязаны исчезнуть: иначе следующий вошедший в этой же
// вкладке увидит чужие списки до первой перезагрузки страницы, а `ensure*Loaded`
// с их флагами `hasLoaded*` даже не пойдёт за свежими.
//
// Плагин запоминает начальное состояние каждого стора в момент его создания и
// умеет вернуть его туда же. Через плагин, а не отдельным методом в каждом
// сторе, потому что новый стор тогда пришлось бы не забыть подключить к выходу
// вручную — а забытый стор молча пронёс бы чужие данные.

declare module 'pinia' {
  export interface PiniaCustomProperties {
    /**
     * Вернуть стор в состояние, с которым он был создан. Работает и для
     * setup-сторов, у которых своего `$reset` в Pinia нет.
     */
    $resetState: () => void
  }
}

// Созданные сторы каждого экземпляра Pinia. Внутреннего реестра самой Pinia
// (`pinia._s`) в публичных типах нет, а WeakMap заодно не удерживает сторы
// уничтоженного приложения.
type PluginStore = PiniaPluginContext['store']
const created = new WeakMap<Pinia, Set<PluginStore>>()

// Глубокая копия состояния стора. Своя, а не structuredClone: тот падает
// с DataCloneError на любом Proxy, а `$state` — всегда реактивный Proxy, так
// что плагин ронял создание первого же стора и с ним всё приложение.
// Читаем именно через прокси: он разворачивает ref'ы setup-сторов, а обход по
// `Object.keys` сохраняет ключи со значением `undefined` — JSON бы их потерял,
// и такие поля не сбрасывались бы вовсе. В состоянии сторов лежат только
// данные из API (примитивы, массивы, объекты), поэтому этого обхода хватает.
function plainCopy<T>(value: T): T {
  if (Array.isArray(value)) return value.map(plainCopy) as T
  if (value === null || typeof value !== 'object') return value
  const copy: Record<string, unknown> = {}
  for (const key of Object.keys(value as object)) {
    copy[key] = plainCopy((value as Record<string, unknown>)[key])
  }
  return copy as T
}

export function storeResetPlugin({ pinia, store }: PiniaPluginContext) {
  const initial = plainCopy(store.$state)
  store.$resetState = () => {
    store.$state = plainCopy(initial)
  }

  let stores = created.get(pinia)
  if (!stores) {
    stores = new Set()
    created.set(pinia, stores)
  }
  stores.add(store)
}

/**
 * Сбросить состояние всех созданных сторов. `except` — идентификаторы тех, кто
 * уже прибрал за собой сам (стор авторизации чистит личность своим `_clear`, и
 * повторный сброс сбил бы ему `hydrated`, вызвав лишний запрос `/me`).
 */
export function resetAllStores(except: string[] = []) {
  const pinia = getActivePinia()
  const stores = pinia ? created.get(pinia) : undefined
  if (!stores) return
  for (const store of stores) {
    if (except.includes(store.$id)) continue
    store.$resetState()
  }
}
