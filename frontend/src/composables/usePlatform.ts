import { computed } from 'vue'
import { getBridge, platformState } from '@/platform'

// Окружение, в котором открыт портал: обычный браузер или мини-приложение
// мессенджера. Сам слой — в src/platform; здесь реактивные обёртки для шаблонов.
export function usePlatform() {
  const kind = computed(() => platformState.kind)
  const isMiniApp = computed(() => platformState.kind !== 'web')
  // Мост появляется, когда SDK мессенджера загружен и подтвердил, что страница
  // действительно внутри него. До этого (и в обычном браузере) — null.
  const bridge = computed(() => (platformState.ready ? getBridge() : null))
  return { kind, isMiniApp, bridge }
}
