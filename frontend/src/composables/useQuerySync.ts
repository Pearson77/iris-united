import { watch, type Ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

// Синхронизация состояния списка (поиск, фильтры, сортировка, страница) с
// query-параметрами URL. Значения инициализируются из URL при монтировании и
// переписываются обратно (replace, без засорения истории) при изменении. Так
// состояние вкладок/поиска/фильтров восстанавливается при возврате из профиля и
// шарится ссылкой.
export function useQuerySync(state: Record<string, Ref<string>>) {
  const route = useRoute()
  const router = useRouter()
  const ownerRouteName = route.name
  const defaults: Record<string, string> = {}

  for (const [key, ref] of Object.entries(state)) {
    defaults[key] = ref.value
  }

  // Инициализация из URL.
  for (const [key, ref] of Object.entries(state)) {
    const q = route.query[key]
    if (typeof q === 'string') ref.value = q
  }

  watch(
    () => [route.name, route.query] as const,
    ([routeName, query]) => {
      if (routeName !== ownerRouteName) return
      for (const [key, ref] of Object.entries(state)) {
        const q = query[key]
        ref.value = typeof q === 'string' ? q : defaults[key]
      }
    },
  )

  watch(
    Object.values(state),
    () => {
      if (route.name !== ownerRouteName) return
      const query: Record<string, string> = {}
      // Сохраняем прочие (чужие) query-параметры.
      for (const [k, v] of Object.entries(route.query)) {
        if (typeof v === 'string' && !(k in state)) query[k] = v
      }
      for (const [key, ref] of Object.entries(state)) {
        if (ref.value) query[key] = ref.value
      }
      router.replace({ query }).catch(() => {})
    },
  )
}
