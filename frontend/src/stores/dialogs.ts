import { defineStore } from "pinia"
import { computed, ref } from "vue"
import {
  fetchDialog,
  fetchDialogs,
  fetchMessages,
  markDialogRead,
  openDialogByProfile,
  sendDialogMessage,
  subscribeToDialogEvents,
  type Dialog,
  type DialogChannel,
  type DialogEvent,
  type DialogListParams,
  type DialogMessage,
  type SendDialogMessagePayload,
} from "@/api/dialogs"

const MESSAGE_PAGE_SIZE = 50
const DIALOG_PAGE_SIZE = 50

// Сколько переписок просматривать в поиске вызова администратора. При рабочем
// фильтре столько флагов разом не бывает; страница нужна на случай, когда фильтр
// не применился и приходится искать признак среди свежих переписок.
const ADMIN_HELP_PROBE_SIZE = 50

export const useDialogsStore = defineStore("dialogs", () => {
  const dialogs = ref<Dialog[]>([])
  const total = ref(0)
  // Смещение считается по полученным серверным строкам: при объединении страниц
  // повторяющиеся диалоги удаляются, но следующая страница не должна сдвигаться.
  const nextListOffset = ref(0)
  const listParams = ref<DialogListParams>({ limit: DIALOG_PAGE_SIZE, offset: 0 })
  const listLoading = ref(false)
  const hasLoadedList = ref(false)
  let listRevision = 0

  const activeId = ref<number | null>(null)
  // Детали открытого треда живут отдельно от серверной выборки слева. Иначе
  // обновление треда возвращает в отфильтрованный список уже исключённую строку.
  const activeDialog = ref<Dialog | null>(null)
  const sendOptions = ref<Record<string, DialogChannel[]>>({})
  const messages = ref<DialogMessage[]>([])
  const focusMessageId = ref<number | null>(null)
  const messagesLoading = ref(false)
  const hasMoreMessages = ref(false)
  const oldestMessageId = ref<number | null>(null)
  const sending = ref(false)
  let threadRevision = 0

  // Живое обновление идёт через SSE; поллинг остаётся запасным путём, потому что
  // поток может быть недоступен (нет Redis, прокси режет стрим).
  const liveConnected = ref(false)

  const unreadTotal = computed(() =>
    dialogs.value.reduce((sum, item) => sum + (item.unread_count || 0), 0),
  )
  const hasMoreDialogs = computed(() => nextListOffset.value < total.value)

  // Ждёт ли хоть одна переписка администратора. Признак, а не счётчик: метка в
  // шапке не показывает число, а спрашивают о ней и там, где списка ещё нет.
  const adminHelpPending = ref(false)

  function retainSendOptions(items: Dialog[]): Dialog[] {
    return items.map((item) => {
      const previous = dialogs.value.find((entry) => entry.id === item.id && entry.profile_id === item.profile_id)
      return previous?.send_channels ? { ...item, send_channels: previous.send_channels } : item
    })
  }

  async function loadDialogs(params: DialogListParams = {}) {
    const revision = ++listRevision
    listParams.value = {
      ...listParams.value,
      ...params,
      limit: DIALOG_PAGE_SIZE,
      offset: 0,
    }
    listLoading.value = true
    try {
      const payload = await fetchDialogs(listParams.value)
      if (revision !== listRevision) return
      dialogs.value = retainSendOptions(payload.items)
      total.value = payload.total
      nextListOffset.value = payload.offset + payload.items.length
      hasLoadedList.value = true
      void loadAdminHelpFlag()
    } finally {
      if (revision === listRevision) listLoading.value = false
    }
  }

  async function loadMoreDialogs() {
    if (listLoading.value || !hasMoreDialogs.value) return
    const revision = listRevision
    const offset = nextListOffset.value
    listLoading.value = true
    try {
      const payload = await fetchDialogs({
        ...listParams.value,
        limit: DIALOG_PAGE_SIZE,
        offset,
      })
      if (revision !== listRevision || offset !== nextListOffset.value) return
      const known = new Set(dialogs.value.map((item) => item.id))
      dialogs.value = [
        ...dialogs.value,
        ...payload.items.filter((item) => !known.has(item.id)),
      ]
      total.value = payload.total
      nextListOffset.value = payload.offset + payload.items.length
    } finally {
      if (revision === listRevision) listLoading.value = false
    }
  }

  async function reloadDialogs(params: DialogListParams = {}) {
    const revision = ++listRevision
    listParams.value = { ...listParams.value, ...params, offset: 0 }
    const wanted = Math.max(dialogs.value.length, DIALOG_PAGE_SIZE)
    listLoading.value = true
    try {
      const items: Dialog[] = []
      let knownTotal = total.value
      while (items.length < wanted && (items.length < knownTotal || items.length === 0)) {
        const payload = await fetchDialogs({
          ...listParams.value,
          limit: Math.min(200, wanted - items.length),
          offset: items.length,
        })
        if (revision !== listRevision) return
        items.push(...payload.items)
        knownTotal = payload.total
        if (!payload.items.length) break
      }
      dialogs.value = retainSendOptions(items)
      total.value = knownTotal
      nextListOffset.value = items.length
      hasLoadedList.value = true
      void loadAdminHelpFlag()
    } finally {
      if (revision === listRevision) listLoading.value = false
    }
  }

  function updateDialog(dialog: Dialog, revision = threadRevision) {
    if (revision === threadRevision && activeId.value === dialog.id) {
      activeDialog.value = activeDialog.value ? { ...activeDialog.value, ...dialog } : dialog
    }
    const index = dialogs.value.findIndex((item) => item.id === dialog.id)
    if (index >= 0) dialogs.value.splice(index, 1, { ...dialogs.value[index], ...dialog })
  }

  function hasMembershipFilter(): boolean {
    return Boolean(
      listParams.value.search?.trim()
      || listParams.value.only_unread
      || listParams.value.only_admin_help
      || listParams.value.channel,
    )
  }

  async function openDialog(dialogId: number) {
    const revision = ++threadRevision
    activeId.value = dialogId
    activeDialog.value = dialogs.value.find((item) => item.id === dialogId) ?? null
    messages.value = []
    focusMessageId.value = null
    oldestMessageId.value = null
    hasMoreMessages.value = false
    messagesLoading.value = true
    try {
      const [dialog, payload] = await Promise.all([
        fetchDialog(dialogId),
        fetchMessages(dialogId, { limit: MESSAGE_PAGE_SIZE }),
      ])
      if (revision !== threadRevision || activeId.value !== dialogId) return
      const channels = sendOptions.value[`${dialog.id}:${dialog.profile_id}`]
      activeDialog.value = channels ? { ...dialog, send_channels: channels } : dialog
      updateDialog(activeDialog.value, revision)
      messages.value = payload.items
      hasMoreMessages.value = payload.has_more
      oldestMessageId.value = payload.next_before_id
      // В непрочитанных открываем именно сообщение человека, даже если после
      // него пришло несколько страниц рассылок и автоматических ответов.
      const targetId = listParams.value.only_unread ? dialog.unread_message?.id : null
      while (targetId && !messages.value.some((item) => item.id === targetId)
             && hasMoreMessages.value && oldestMessageId.value !== null) {
        const beforeId = oldestMessageId.value
        const older = await fetchMessages(dialogId, { limit: MESSAGE_PAGE_SIZE, before_id: beforeId })
        if (revision !== threadRevision || activeId.value !== dialogId) return
        messages.value = [...older.items, ...messages.value]
        hasMoreMessages.value = older.has_more
        oldestMessageId.value = older.next_before_id
        if (!older.items.length || older.next_before_id === beforeId) break
      }
      if (targetId && messages.value.some((item) => item.id === targetId)) focusMessageId.value = targetId
    } finally {
      if (revision === threadRevision) messagesLoading.value = false
    }
    if (revision !== threadRevision || activeId.value !== dialogId) return
    if (activeDialog.value?.unread_count || activeDialog.value?.admin_help) {
      await markRead(dialogId)
    }
  }

  async function loadOlderMessages() {
    if (messagesLoading.value || activeId.value === null || !hasMoreMessages.value || oldestMessageId.value === null) return
    const dialogId = activeId.value
    const beforeId = oldestMessageId.value
    const revision = threadRevision
    messagesLoading.value = true
    try {
      const payload = await fetchMessages(dialogId, {
        limit: MESSAGE_PAGE_SIZE,
        before_id: beforeId,
      })
      if (revision !== threadRevision || activeId.value !== dialogId || oldestMessageId.value !== beforeId) return
      messages.value = [...payload.items, ...messages.value]
      hasMoreMessages.value = payload.has_more
      oldestMessageId.value = payload.next_before_id
    } finally {
      if (revision === threadRevision) messagesLoading.value = false
    }
  }

  async function refreshActiveMessages() {
    if (activeId.value === null) return
    const dialogId = activeId.value
    const revision = threadRevision
    const [payload, detail] = await Promise.all([
      fetchMessages(dialogId, { limit: MESSAGE_PAGE_SIZE }), fetchDialog(dialogId),
    ])
    if (revision !== threadRevision || activeId.value !== dialogId) return
    updateDialog(detail, revision)
    const known = new Set(messages.value.map((item) => item.id))
    const fresh = payload.items.filter((item) => !known.has(item.id))
    if (fresh.length) messages.value = [...messages.value, ...fresh]
  }

  // Обновление раздела целиком: список и открытая лента. Лента обновляется вместе
  // со списком, потому что без SSE (нет Redis, прокси режет поток) она иначе
  // отставала бы до перезагрузки страницы — ни «Обновить», ни фоновый поллинг её
  // не догоняли.
  async function refresh(params: DialogListParams = {}) {
    await reloadDialogs(params)
    if (activeId.value === null) return
    await refreshActiveMessages()
    // Открытая переписка считается прочитанной — так же, как при её открытии.
    if (activeDialog.value?.unread_count || activeDialog.value?.admin_help) {
      await markRead(activeId.value)
    }
  }

  async function send(payload: SendDialogMessagePayload, channel?: DialogChannel | null) {
    if (activeId.value === null || sending.value) return
    const dialogId = activeId.value
    const revision = threadRevision
    sending.value = true
    try {
      const result = await sendDialogMessage(dialogId, { ...payload, channel })
      if (revision === threadRevision && activeId.value === dialogId) {
        const known = new Set(messages.value.map((item) => item.id))
        messages.value = [...messages.value, ...result.items.filter(
          (item) => item.dialog_id === dialogId && !known.has(item.id),
        )]
      }
      if (revision === threadRevision && activeId.value === dialogId) updateDialog(result.dialog, revision)
      else {
        const index = dialogs.value.findIndex((item) => item.id === result.dialog.id)
        if (index >= 0) dialogs.value.splice(index, 1, { ...dialogs.value[index], ...result.dialog })
      }
      if (hasMembershipFilter()) await reloadDialogs()
      // Ответ снимает вызов администратора — метка в шапке должна погаснуть вместе с ним.
      void loadAdminHelpFlag()
      return result
    } finally {
      sending.value = false
    }
  }

  async function markRead(dialogId: number) {
    const revision = threadRevision
    updateDialog(await markDialogRead(dialogId), revision)
    if (hasMembershipFilter()) await reloadDialogs()
    void loadAdminHelpFlag()
  }

  async function loadAdminHelpFlag() {
    try {
      const payload = await fetchDialogs({ limit: ADMIN_HELP_PROBE_SIZE, only_admin_help: true })
      // Смотрим на сам признак строки, а не на `total`. Неизвестный query-параметр
      // FastAPI молча игнорирует, и бэкенд, который ещё не знает `only_admin_help`,
      // вернёт весь список: `total` стал бы «числом всех переписок», и метка горела
      // бы на пустом месте. Признак строки так соврать не может — при потерянном
      // фильтре метка просто погаснет, а не загорится сама собой.
      adminHelpPending.value = payload.items.some((item) => item.admin_help === true)
    } catch {
      // Метка -- подсказка, а не данные: молчащий бэкенд гасит её, а не ломает шапку.
      adminHelpPending.value = false
    }
  }

  async function openByProfile(profileId: number, channel?: DialogChannel): Promise<Dialog> {
    const dialog = await openDialogByProfile(profileId, channel)
    if (dialog.send_channels) sendOptions.value[`${dialog.id}:${dialog.profile_id}`] = dialog.send_channels
    return dialog
  }

  // Событие даёт только факт «в диалоге что-то появилось»: сами данные берутся
  // обычными запросами, чтобы права и содержимое считал бэкенд, а не поток.
  async function applyEvent(event: DialogEvent) {
    // Событию верим только как поводу перепроверить: сам признак берётся запросом.
    if (event.admin_help) void loadAdminHelpFlag()
    if (event.dialog_id === activeId.value) {
      await refreshActiveMessages()
      // Открытая переписка считается прочитанной сразу; исходящие непрочитанного
      // не создают, поэтому и сбрасывать нечего.
      if (event.direction === "in") await markRead(event.dialog_id)
      return
    }
    // При серверных фильтрах превью события недостаточно: поиск может совпасть с
    // любым сообщением треда, а флаги могли снять строку с выдачи. Перезапрашиваем
    // выборку и не воспроизводим серверные правила на клиенте.
    if (hasMembershipFilter()) {
      await reloadDialogs()
      return
    }
    const known = dialogs.value.find((item) => item.id === event.dialog_id)
    if (known) {
      known.last_message = {
        preview: event.preview,
        at: event.created_at,
        direction: event.direction,
      }
      known.unread_count = event.unread_count
      known.admin_help = event.admin_help
      dialogs.value = [known, ...dialogs.value.filter((item) => item.id !== known.id)]
      return
    }
    // Новый собеседник: подтягиваем весь список, чтобы не догадываться о его правах.
    await reloadDialogs()
  }

  // Поток событий один на страницу, сколько бы мест его ни слушало: и раздел
  // переписки, и шапка с красной меткой смотрят в него же. Второй EventSource
  // означал бы второе соединение и вдвое больше одних и тех же событий.
  let stream: (() => void) | null = null
  let listeners = 0

  function subscribe(): () => void {
    listeners += 1
    if (stream === null) {
      stream = subscribeToDialogEvents(
        (event) => {
          liveConnected.value = true
          void applyEvent(event)
        },
        () => {
          liveConnected.value = false
        },
      )
    }
    let released = false
    return () => {
      if (released) return
      released = true
      listeners -= 1
      if (listeners > 0 || stream === null) return
      stream()
      stream = null
      liveConnected.value = false
    }
  }

  function reset() {
    threadRevision += 1
    activeId.value = null
    activeDialog.value = null
    messages.value = []
    focusMessageId.value = null
    hasMoreMessages.value = false
    oldestMessageId.value = null
    messagesLoading.value = false
  }

  return {
    dialogs,
    total,
    listLoading,
    hasLoadedList,
    activeId,
    activeDialog,
    sendOptions,
    messages,
    focusMessageId,
    messagesLoading,
    hasMoreMessages,
    sending,
    liveConnected,
    unreadTotal,
    hasMoreDialogs,
    adminHelpPending,
    loadAdminHelpFlag,
    loadDialogs,
    loadMoreDialogs,
    refresh,
    openDialog,
    loadOlderMessages,
    refreshActiveMessages,
    send,
    markRead,
    openByProfile,
    subscribe,
    reset,
  }
})
