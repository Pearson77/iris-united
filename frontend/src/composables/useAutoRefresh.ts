import { onActivated, onBeforeUnmount, onDeactivated, onMounted } from 'vue'

interface AutoRefreshOptions {
  intervalMs?: number
  immediate?: boolean
  refreshOnFocus?: boolean
}

/** Обновляет данные видимой KeepAlive-страницы без параллельных запросов. */
export function useAutoRefresh(
  refresh: () => void | Promise<void>,
  options: AutoRefreshOptions = {},
) {
  const intervalMs = options.intervalMs ?? 30_000
  const refreshOnFocus = options.refreshOnFocus ?? true

  let timer: number | null = null
  let mounted = false
  let active = false
  let refreshing = false

  async function run(force = false) {
    if (!active || refreshing) return
    if (!force && document.visibilityState !== 'visible') return

    refreshing = true
    try {
      await refresh()
    } catch {
      // Ошибки фонового обновления не заменяют ошибку явной загрузки страницы.
    } finally {
      refreshing = false
    }
  }

  function handleVisibilityChange() {
    if (document.visibilityState === 'visible') void run(true)
  }

  function handleFocus() {
    void run(true)
  }

  function start(runImmediately: boolean) {
    if (active) return
    active = true
    timer = window.setInterval(() => void run(), intervalMs)
    document.addEventListener('visibilitychange', handleVisibilityChange)
    if (refreshOnFocus) window.addEventListener('focus', handleFocus)
    if (runImmediately) void run(true)
  }

  function stop() {
    if (!active) return
    active = false
    if (timer !== null) window.clearInterval(timer)
    timer = null
    document.removeEventListener('visibilitychange', handleVisibilityChange)
    if (refreshOnFocus) window.removeEventListener('focus', handleFocus)
  }

  onMounted(() => {
    mounted = true
    start(options.immediate ?? false)
  })
  onActivated(() => {
    // При возврате из KeepAlive данные обновляются немедленно.
    if (mounted) start(true)
  })
  onDeactivated(stop)
  onBeforeUnmount(stop)

  return { refreshNow: () => run(true) }
}
