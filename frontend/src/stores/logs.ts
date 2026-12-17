import { defineStore } from "pinia"
import { ref } from "vue"
import {
  fetchActionLogs,
  type ActionLogItem,
  type ActionLogsParams,
} from "@/api/logs"

export const useLogsStore = defineStore("logs", () => {
  const items = ref<ActionLogItem[]>([])
  const total = ref(0)
  const params = ref<ActionLogsParams>({ limit: 50, offset: 0 })
  const loading = ref(false)
  const hasLoaded = ref(false)
  const currentKey = ref("")

  let currentPromise: Promise<void> | null = null

  function serializeParams(source: ActionLogsParams) {
    return JSON.stringify({
      limit: source.limit ?? 50,
      offset: source.offset ?? 0,
      service: source.service ?? "",
      action: source.action ?? "",
      entity_type: source.entity_type ?? "",
      actor_type: source.actor_type ?? "",
      actor_name: source.actor_name ?? "",
      actor_id: source.actor_id ?? "",
      search: source.search ?? "",
      from_date: source.from_date ?? "",
      to_date: source.to_date ?? "",
    })
  }

  async function ensureLoaded(force = false) {
    const key = serializeParams(params.value)
    const isNewKey = currentKey.value !== key
    if (isNewKey) {
      hasLoaded.value = false
      items.value = []
      total.value = 0
    }
    currentKey.value = key

    if (currentPromise && !force && !isNewKey) return currentPromise
    if (hasLoaded.value && !force && !isNewKey) return

    const promise = (async () => {
      loading.value = true
      try {
        const requestParams = { ...params.value }
        const requestKey = serializeParams(requestParams)
        const res = await fetchActionLogs(requestParams)
        if (currentKey.value === requestKey) {
          items.value = res.items
          total.value = res.total
          hasLoaded.value = true
        }
      } finally {
        loading.value = false
      }
    })()

    currentPromise = promise
    try {
      await promise
    } finally {
      if (currentPromise === promise) {
        currentPromise = null
      }
    }
  }

  async function refresh() {
    await ensureLoaded(true)
  }

  function setParams(p: Partial<ActionLogsParams>) {
    Object.assign(params.value, p)
  }

  function resetParams() {
    params.value = { limit: 50, offset: 0 }
  }

  function clearLoadedState() {
    hasLoaded.value = false
    items.value = []
    total.value = 0
    currentKey.value = ""
  }

  return {
    items,
    total,
    params,
    loading,
    hasLoaded,
    ensureLoaded,
    refresh,
    setParams,
    resetParams,
    clearLoadedState,
  }
})
