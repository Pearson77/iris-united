import { defineStore } from "pinia"
import { computed, ref } from "vue"
import {
  createBroadcast,
  createRecurrence,
  deleteBroadcast,
  deleteRecurrence,
  duplicateBroadcast,
  editSentBroadcastMessage,
  fetchBroadcast,
  fetchBroadcastDeliveryPlan,
  fetchBroadcastLogs,
  fetchBroadcastResponses,
  fetchBroadcasts,
  fetchRecurrences,
  recalculateBroadcastDeliveryPlan,
  revokeSentBroadcastMessage,
  sendBroadcast,
  testSendBroadcast,
  toggleRecurrence,
  updateBroadcast,
  updateRecurrence,
  type BroadcastCreatePayload,
  type BroadcastListParams,
  type BroadcastUpdatePayload,
  type RecurrenceListParams,
  type RecurrencePayload,
  type SentBroadcastUpdatePayload,
} from "@/api/broadcasts"
import type {
  Broadcast,
  BroadcastButtonResponse,
  BroadcastListItem,
  BroadcastLog,
  BroadcastRecurrence,
  DeliveryPlanItem,
  DeliveryPlanSummary,
} from "@/types"

export const useBroadcastsStore = defineStore("broadcasts", () => {
  const broadcasts = ref<BroadcastListItem[]>([])
  const broadcastDetails = ref<Record<number, Broadcast>>({})
  const broadcastLogs = ref<Record<number, BroadcastLog[]>>({})
  const broadcastResponses = ref<Record<number, BroadcastButtonResponse[]>>({})
  const broadcastDeliveryPlans = ref<Record<number, DeliveryPlanItem[]>>({})
  const broadcastDeliverySummaries = ref<Record<number, DeliveryPlanSummary>>({})
  const broadcastTotal = ref(0)
  const recurrences = ref<BroadcastRecurrence[]>([])

  // Текущие фильтры используются для обновления того же представления после изменений.
  const listParams = ref<BroadcastListParams>({ scope: "mine", limit: 50, offset: 0 })
  const recurrenceParams = ref<RecurrenceListParams>({ scope: "mine" })

  const listLoading = ref(false)
  const hasLoadedList = ref(false)
  let listRevision = 0
  const recurrencesLoading = ref(false)
  const hasLoadedRecurrences = ref(false)

  let recurrencesPromise: Promise<void> | null = null
  const detailPromises = new Map<number, Promise<Broadcast>>()
  const logPromises = new Map<number, Promise<BroadcastLog[]>>()
  const responsePromises = new Map<number, Promise<BroadcastButtonResponse[]>>()
  const deliveryPlanPromises = new Map<number, Promise<DeliveryPlanItem[]>>()

  const broadcastMap = computed(() =>
    broadcasts.value.reduce<Record<number, BroadcastListItem>>((acc, item) => {
      acc[item.id] = item
      return acc
    }, {}),
  )

  // Явные параметры запоминаются для последующего обновления списка.
  async function loadBroadcasts(params: BroadcastListParams = {}, silent = false) {
    if (silent && listLoading.value) return
    const revision = ++listRevision
    listParams.value = { ...listParams.value, ...params }
    if (!silent) listLoading.value = true
    try {
      const res = await fetchBroadcasts(listParams.value)
      if (revision !== listRevision) return
      broadcasts.value = res.data.items
      broadcastTotal.value = res.data.total
      hasLoadedList.value = true
    } finally {
      if (revision === listRevision && !silent) listLoading.value = false
    }
  }

  async function ensureListLoaded(force = false) {
    if (hasLoadedList.value && !force) return
    await loadBroadcasts()
  }

  async function ensureBroadcastLoaded(id: number, force = false) {
    if (broadcastDetails.value[id] && !force) {
      return broadcastDetails.value[id]
    }
    if (detailPromises.has(id) && !force) {
      return detailPromises.get(id)!
    }

    const promise = (async () => {
      const res = await fetchBroadcast(id)
      broadcastDetails.value[id] = res.data
      return res.data
    })()

    detailPromises.set(id, promise)
    try {
      return await promise
    } finally {
      if (detailPromises.get(id) === promise) {
        detailPromises.delete(id)
      }
    }
  }

  async function ensureLogsLoaded(id: number, force = false) {
    if (broadcastLogs.value[id] && !force) {
      return broadcastLogs.value[id]
    }
    if (logPromises.has(id) && !force) {
      return logPromises.get(id)!
    }

    const promise = (async () => {
      const res = await fetchBroadcastLogs(id)
      broadcastLogs.value[id] = res.data.items
      return res.data.items
    })()

    logPromises.set(id, promise)
    try {
      return await promise
    } finally {
      if (logPromises.get(id) === promise) {
        logPromises.delete(id)
      }
    }
  }

  async function ensureResponsesLoaded(id: number, force = false) {
    if (broadcastResponses.value[id] && !force) {
      return broadcastResponses.value[id]
    }
    if (responsePromises.has(id) && !force) {
      return responsePromises.get(id)!
    }

    const promise = (async () => {
      const res = await fetchBroadcastResponses(id)
      broadcastResponses.value[id] = res.data.items
      return res.data.items
    })()

    responsePromises.set(id, promise)
    try {
      return await promise
    } finally {
      if (responsePromises.get(id) === promise) {
        responsePromises.delete(id)
      }
    }
  }

  async function ensureDeliveryPlanLoaded(id: number, force = false) {
    if (broadcastDeliveryPlans.value[id] && !force) {
      return broadcastDeliveryPlans.value[id]
    }
    if (deliveryPlanPromises.has(id) && !force) {
      return deliveryPlanPromises.get(id)!
    }

    const promise = (async () => {
      const res = await fetchBroadcastDeliveryPlan(id)
      broadcastDeliveryPlans.value[id] = res.data.items
      broadcastDeliverySummaries.value[id] = res.data.summary
      return res.data.items
    })()

    deliveryPlanPromises.set(id, promise)
    try {
      return await promise
    } finally {
      if (deliveryPlanPromises.get(id) === promise) {
        deliveryPlanPromises.delete(id)
      }
    }
  }

  function invalidateBroadcast(id: number) {
    delete broadcastDetails.value[id]
    delete broadcastLogs.value[id]
    delete broadcastResponses.value[id]
    delete broadcastDeliveryPlans.value[id]
    delete broadcastDeliverySummaries.value[id]
  }

  async function refreshBroadcasts() {
    await ensureListLoaded(true)
  }

  async function refreshBroadcast(id: number) {
    invalidateBroadcast(id)
    await Promise.all([
      ensureBroadcastLoaded(id, true),
      ensureLogsLoaded(id, true),
      ensureResponsesLoaded(id, true),
      ensureDeliveryPlanLoaded(id, true),
      ensureListLoaded(true),
    ])
  }

  async function saveBroadcast(
    mode: "create" | "edit",
    id: number | null,
    payload: BroadcastCreatePayload | BroadcastUpdatePayload,
  ) {
    if (mode === "create") {
      const res = await createBroadcast(payload as BroadcastCreatePayload)
      // The draft is saved even if a subsequent list request stalls or fails.
      // Return its ID immediately so the form can reuse it after an error.
      hasLoadedList.value = false
      return res.data.id
    }

    if (!id) {
      throw new Error("Не выбрана рассылка для редактирования")
    }

    await updateBroadcast(id, payload as BroadcastUpdatePayload)
    await refreshBroadcast(id)
    return id
  }

  async function dispatchBroadcast(id: number) {
    const res = await sendBroadcast(id)
    // A successful queue acknowledgement must not depend on five read requests.
    // The detail view loads the live status after navigation (or load(true)).
    invalidateBroadcast(id)
    hasLoadedList.value = false
    return res.data
  }

  async function sendTestBroadcast(id: number) {
    return (await testSendBroadcast(id)).data
  }

  // Итог возвращаем наружу: часть сообщений может не доехать (канал отключён,
  // сообщение удалено в мессенджере), а HTTP при этом остаётся успешным.
  async function editDispatchedBroadcast(id: number, payload: SentBroadcastUpdatePayload) {
    const res = await editSentBroadcastMessage(id, payload)
    await refreshBroadcast(id)
    return res.data
  }

  async function revokeDispatchedBroadcast(id: number) {
    const res = await revokeSentBroadcastMessage(id)
    await refreshBroadcast(id)
    return res.data
  }

  async function removeBroadcast(id: number) {
    await deleteBroadcast(id)
    invalidateBroadcast(id)
    await ensureListLoaded(true)
  }

  async function copyBroadcast(id: number) {
    const res = await duplicateBroadcast(id)
    await ensureListLoaded(true)
    return res.data.id
  }

  async function loadRecurrences(params: RecurrenceListParams = {}) {
    recurrenceParams.value = { ...recurrenceParams.value, ...params }
    recurrencesLoading.value = true
    try {
      const res = await fetchRecurrences(recurrenceParams.value)
      recurrences.value = res.data.items
      hasLoadedRecurrences.value = true
    } finally {
      recurrencesLoading.value = false
    }
  }

  async function ensureRecurrencesLoaded(force = false) {
    if (recurrencesPromise && !force) return recurrencesPromise
    if (hasLoadedRecurrences.value && !force) return

    const promise = loadRecurrences()
    recurrencesPromise = promise
    try {
      await promise
    } finally {
      if (recurrencesPromise === promise) {
        recurrencesPromise = null
      }
    }
  }

  async function saveRecurrence(
    mode: "create" | "edit",
    id: number | null,
    payload: RecurrencePayload & { broadcast_id?: number },
  ) {
    if (mode === "create") {
      if (!payload.broadcast_id) {
        throw new Error("Не выбрана рассылка для расписания")
      }
      await createRecurrence({ ...payload, broadcast_id: payload.broadcast_id })
    } else {
      if (!id) {
        throw new Error("Не выбрано расписание для редактирования")
      }
      const { broadcast_id: _broadcastId, ...rest } = payload
      await updateRecurrence(id, rest)
    }
    await ensureRecurrencesLoaded(true)
  }

  async function switchRecurrence(id: number, isActive: boolean) {
    await toggleRecurrence(id, isActive)
    await ensureRecurrencesLoaded(true)
  }

  async function removeRecurrence(id: number) {
    await deleteRecurrence(id)
    await ensureRecurrencesLoaded(true)
  }

  async function recomputeDeliveryPlan(id: number) {
    const res = await recalculateBroadcastDeliveryPlan(id)
    broadcastDeliveryPlans.value[id] = res.data.items
    broadcastDeliverySummaries.value[id] = res.data.summary
    await Promise.all([ensureBroadcastLoaded(id, true), ensureListLoaded(true)])
    return res.data.items
  }

  return {
    broadcasts,
    broadcastDetails,
    broadcastLogs,
    broadcastResponses,
    broadcastDeliveryPlans,
    broadcastDeliverySummaries,
    broadcastTotal,
    recurrences,
    listParams,
    recurrenceParams,
    listLoading,
    hasLoadedList,
    recurrencesLoading,
    hasLoadedRecurrences,
    broadcastMap,
    loadBroadcasts,
    ensureListLoaded,
    loadRecurrences,
    ensureRecurrencesLoaded,
    saveRecurrence,
    switchRecurrence,
    removeRecurrence,
    ensureBroadcastLoaded,
    ensureLogsLoaded,
    ensureResponsesLoaded,
    ensureDeliveryPlanLoaded,
    refreshBroadcasts,
    refreshBroadcast,
    saveBroadcast,
    dispatchBroadcast,
    sendTestBroadcast,
    editDispatchedBroadcast,
    revokeDispatchedBroadcast,
    removeBroadcast,
    copyBroadcast,
    recomputeDeliveryPlan,
  }
})
