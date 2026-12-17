import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { backTargetFor } from '@/config/navigation'

// «Назад» на телефоне: стрелка в компактной шапке и системная кнопка мини-приложения.
// Цель — родительский экран из navigation.ts, а подпись стрелки — его заголовок.
export function useBackNavigation() {
  const route = useRoute()
  const router = useRouter()

  const target = computed(() => backTargetFor(route.name as string | undefined, route.params))

  function goBack() {
    const current = target.value
    if (!current) return
    // Если предыдущая запись истории и есть этот родитель, делаем шаг назад, а не
    // новый переход: так список вернётся со своими фильтрами из query и прокруткой.
    // Если пришли откуда-то ещё (с главной, по ссылке из переписки), идём к
    // родителю явно — иначе подпись у стрелки обещала бы не тот экран.
    const back = (window.history.state as { back?: unknown } | null)?.back
    if (typeof back === 'string' && router.resolve(back).name === current.name) {
      router.back()
      return
    }
    void router.push(current.to)
  }

  return { target, goBack }
}
