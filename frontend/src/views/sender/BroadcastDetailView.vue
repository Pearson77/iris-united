<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue"
import { useRoute, useRouter } from "vue-router"
import type {
  AudienceTargetItem,
  Broadcast,
  BroadcastAttachmentKind,
  BroadcastButtonResponse,
  BroadcastLog,
  BroadcastTargetType,
  CustomPlaceholderColumn,
  DeliveryPlanItem,
  RecipientVariablesItem,
  RecipientKind,
} from "@/types"
import { useBroadcastsStore } from "@/stores/broadcasts"
import { useAuthStore } from "@/stores/auth"
import { useToast } from "@/composables/useToast"
import { useAutoRefresh } from "@/composables/useAutoRefresh"
import LoadingSpinner from "@/components/LoadingSpinner.vue"
import ErrorBanner from "@/components/ErrorBanner.vue"
import EmptyState from "@/components/EmptyState.vue"
import Icon from "@/components/Icon.vue"
import PageHeader from "@/components/ui/PageHeader.vue"
import PersonLink from "@/components/ui/PersonLink.vue"
import SelectMenu, { type SelectOption } from "@/components/ui/SelectMenu.vue"
import MessageEditor from "@/components/MessageEditor.vue"
import AudiencePicker from "@/components/AudiencePicker.vue"
import PlaceholderHints from "@/components/broadcast/PlaceholderHints.vue"
import RecurrenceEditorModal from "@/views/sender/RecurrenceEditorModal.vue"
import BroadcastAttachmentField from "@/components/broadcast/BroadcastAttachmentField.vue"
import BroadcastButtonsEditor from "@/components/broadcast/BroadcastButtonsEditor.vue"
import BroadcastSurveyPoints from "@/components/broadcast/BroadcastSurveyPoints.vue"
import BroadcastSendMode, { type BroadcastSendModeValue } from "@/components/broadcast/BroadcastSendMode.vue"
import {
  DEFAULT_BUTTON_REPLY,
  buttonsError,
  serializeBroadcastButtons,
  serializeSurveyPoints,
  surveyPointsError,
  parseBroadcastButtons,
  type EditableButton,
} from "@/utils/broadcastButtons"
import { exportBroadcast, type RecurrencePayload } from "@/api/broadcasts"
import { pointsText } from "@/views/proactive/proactiveFormat"
import { fetchMyProfile, fetchProfile } from "@/api/profiles"
import { triggerBase64Download } from "@/utils/downloads"
import { formatDateTime, fromMoscowDateTimeInputValue, toMoscowDateTimeInputValue } from "@/utils/datetime"
import {
  broadcastStatusClass,
  broadcastStatusLabel,
  isEditableBroadcastStatus,
  isSentBroadcastStatus,
} from "@/utils/broadcastStatus"
import { resolveAttachmentInfo } from "@/utils/attachments"
import { sanitizeMessageHtml } from "@/utils/sanitizeMessageHtml"
// Карточки, факты и плашки — общие с карточкой мероприятия (классы `ev-*`):
// две «паспортные» страницы должны выглядеть одинаково.
import "@/views/events/events.css"

const route = useRoute()
const router = useRouter()
const broadcastsStore = useBroadcastsStore()
const auth = useAuthStore()
// Ошибки действий (отправка, копирование, удаление, выгрузка) показываем
// уведомлением в правом нижнем углу — страница при этом остаётся на месте.
const toast = useToast()

const loading = ref(true)
const saving = ref(false)
const sending = ref(false)
// Постановка в очередь возвращается мгновенно, а рассылает фоновый воркер, поэтому
// сразу после «Отправить сейчас» статус ещё «queued». Пока он не стал конечным,
// тихо перезапрашиваем данные — иначе на странице висит неактуальный статус.
const awaitingDelivery = ref(false)
const deleting = ref(false)
const duplicating = ref(false)
const editingSent = ref(false)
const revokingSent = ref(false)
// Блок отправленного сообщения по умолчанию только для просмотра; правка — по кнопке.
const sentEditMode = ref(false)
const recalculatingPlan = ref(false)
const exporting = ref(false)
const testSending = ref(false)
const error = ref("")
const formError = ref("")
const testMessage = ref("")

// Тест доступен через подключённый мессенджер или общую почту института.
const hasTestMessenger = ref(false)
const canTestSend = computed(() => hasTestMessenger.value || Boolean(broadcast.value?.email_available))
fetchMyProfile()
  .then((profile) => {
    hasTestMessenger.value = profile.max_user_id != null || profile.telegram_user_id != null
  })
  .catch(() => {
    hasTestMessenger.value = false
  })

const title = ref("")
const content = ref("")
// Редакторы черновика и уже отправленного сообщения — разные экземпляры одного
// компонента: клик по плейсхолдеру должен попасть в то поле, что сейчас на экране.
const editor = ref<InstanceType<typeof MessageEditor> | null>(null)
const sentEditor = ref<InstanceType<typeof MessageEditor> | null>(null)
const targetType = ref<BroadcastTargetType | string>("all_students")
const targetIds = ref<number[]>([])
const targets = ref<AudienceTargetItem[]>([])
const recipientVariables = ref<RecipientVariablesItem[]>([])
const customPlaceholders = ref<CustomPlaceholderColumn[]>([])
const sendToGroupChats = ref(false)
const groupChatPersonalMessages = ref(false)
const emailEnabled = ref(false)
const scheduledAt = ref("")
const attachmentFile = ref<File | null>(null)
const attachmentType = ref<BroadcastAttachmentKind>("image")
const editSendMode = ref<BroadcastSendModeValue>("draft")

const buttons = ref<EditableButton[]>([])
const buttonsPerRow = ref(1)
const surveyEnabled = ref(false)
const surveyPoints = ref("5")
const BULK_TARGET_TYPES = new Set(["all_employees", "all_students", "all_entrants"])

const broadcastId = computed(() => Number(route.params.id))
const isBroadcastRoute = computed(() => route.name === "broadcast-detail")
const hasValidBroadcastId = computed(() => Number.isInteger(broadcastId.value) && broadcastId.value > 0)
const broadcast = computed(() => broadcastsStore.broadcastDetails[broadcastId.value] || null)
const safeBroadcastContent = computed(() => sanitizeMessageHtml(broadcast.value?.content || ""))
const existingRecurrence = computed(
  () => broadcastsStore.recurrences.find((r) => r.broadcast_id === broadcastId.value) ?? null,
)
const isRecurrenceModalOpen = ref(false)
const logs = computed(() => broadcastsStore.broadcastLogs[broadcastId.value] || [])
// Рассылка уходит во все привязанные мессенджеры, поэтому у человека с двумя
// привязками в истории будет по строке на канал; фильтр позволяет смотреть их отдельно.
const logChannel = ref<"all" | "max" | "telegram">("all")
const logChannelOptions: SelectOption<"all" | "max" | "telegram">[] = [
  { value: "all", label: "Все каналы" },
  { value: "max", label: "MAX" },
  { value: "telegram", label: "Telegram" },
]
const visibleLogs = computed(() =>
  logs.value.filter(
    (log) =>
      (log.status === "sent" || log.status === "failed") &&
      (logChannel.value === "all" || (log.channel || "max") === logChannel.value),
  ),
)
const responses = computed(() => broadcastsStore.broadcastResponses[broadcastId.value] || [])
const deliveryPlan = computed(() => broadcastsStore.broadcastDeliveryPlans[broadcastId.value] || [])
// Рассылка целиком по беседам. У чата нет ни профиля, ни MAX/Telegram ID, а канал
// всегда один — MAX: половина столбцов «личных» таблиц у него пуста по устройству.
// Смешанная рассылка (чаты + ЛС) остаётся на классическом наборе столбцов: там
// эти столбцы не пустые, а разнородные.
const isChatBroadcast = computed(() => {
  if (deliveryPlan.value.length) {
    return deliveryPlan.value.every((row) => row.recipient_type === "conversation")
  }
  return broadcast.value?.target_type === "conversation"
})
// profile_id -> ФИО, чтобы подписать плашки «Поиска» при редактировании поисковой рассылки.
const peopleLabels = computed<Record<number, string>>(() => {
  const map: Record<number, string> = {}
  for (const row of deliveryPlan.value) {
    if (row.recipient_profile_id != null && row.recipient_name) map[row.recipient_profile_id] = row.recipient_name
  }
  return map
})
const deliverySummary = computed(() => broadcastsStore.broadcastDeliverySummaries[broadcastId.value] || {
  total: 0,
  employee_total: 0,
  conversation_total: 0,
  status_counts: {},
})

const attachmentInfo = computed(() => resolveAttachmentInfo(broadcast.value))
// Редактируемость — это И статус, И право на эту конкретную рассылку. Статус решает,
// можно ли её ещё менять; `can_edit` — вправе ли её менять именно этот человек.
const isEditableStatus = computed(() => isEditableBroadcastStatus(broadcast.value?.status))
const isEditable = computed(() => isEditableStatus.value && broadcast.value?.can_edit !== false)
const isSentMessageEditable = computed(() => isSentBroadcastStatus(broadcast.value?.status))
const isRevoked = computed(() => broadcast.value?.status === "revoked")
const isSentMessageViewable = computed(() => isSentMessageEditable.value || isRevoked.value)
// Есть ли несохранённые правки в режиме редактирования отправленного сообщения —
// от этого зависит показ кнопки «Обновить у получателей».
const sentMessageDirty = computed(() => {
  const item = broadcast.value
  if (!item) return false
  if ((title.value || "") !== (item.title || "")) return true
  if ((content.value || "") !== (item.content || "")) return true
  if (attachmentFile.value) return true
  const original = parseBroadcastButtons(item.buttons)
  const originalJson = JSON.stringify(serializeBroadcastButtons(original.buttons, original.perRow))
  const currentJson = JSON.stringify(serializeBroadcastButtons(buttons.value, buttonsPerRow.value))
  return originalJson !== currentJson
})
// «Отправить сейчас» живёт внизу конструктора и показывается, пока рассылка ещё
// не ушла получателям (черновик/запланирована/в очереди/ошибка); для уже
// отправленных (sent/partial_failed) и отправляемых прямо сейчас — скрыта.
// Кнопки жизненного цикла — по флагам, посчитанным бэкендом для ЭТОЙ рассылки:
// только он знает, чья она и к каким подразделениям привязана. Статус учтён там же.
const canSendNow = computed(() => broadcast.value?.can_send === true)
const canEditBroadcast = computed(() => broadcast.value?.can_edit === true)
const canDeleteBroadcast = computed(() => broadcast.value?.can_delete === true)
const canDuplicateBroadcast = computed(() => broadcast.value?.can_duplicate === true)
const canExportBroadcast = computed(() => broadcast.value?.can_export === true)
// Черновик: прячем историю отправки и ответы на кнопки, а панель действий
// (сохранить/отправить) переносим под план доставки.
const isDraft = computed(() => (broadcast.value?.status || "") === "draft")

// Иконка вложения для просмотра отправленного сообщения (без режима правки).
const attachIcon = computed<"image" | "video" | "file">(() => {
  const type = attachmentInfo.value?.type
  if (type === "video") return "video"
  if (type === "image") return "image"
  return "file"
})

// Кнопки отправленной рассылки, разложенные по строкам — для отображения в
// неактивном (просмотровом) состоянии основного блока.
const sentButtonRows = computed(() => {
  const ordered = [...(broadcast.value?.buttons ?? [])].sort(
    (a, b) => (a.row ?? 0) - (b.row ?? 0) || (a.position ?? 0) - (b.position ?? 0),
  )
  const byRow = new Map<number, typeof ordered>()
  for (const button of ordered) {
    const key = button.row ?? 0
    const bucket = byRow.get(key)
    if (bucket) bucket.push(button)
    else byRow.set(key, [button])
  }
  return [...byRow.values()]
})

function statusLabel(status: string) {
  return broadcastStatusLabel(status)
}

// Начиная с этого числа строк секция открывается свёрнутой: дальше таблица
// вытесняет с экрана всё остальное, а нужна из неё обычно только сводка.
const COLLAPSE_ROWS_THRESHOLD = 25
// Решение принимается один раз на загрузку карточки, а не реактивно от длины:
// фоновое автообновление раз в 5 с не должно схлопывать таблицу под руками, а
// журнал, растущий во время отправки, — сворачиваться на 26-й строке.
const planCollapsed = ref(false)
const logsCollapsed = ref(false)

function applyCollapseDefaults() {
  planCollapsed.value = deliveryPlan.value.length > COLLAPSE_ROWS_THRESHOLD
  logsCollapsed.value = visibleLogs.value.length > COLLAPSE_ROWS_THRESHOLD
}

function deliveryStatusLabel(status: string) {
  if (status === "planned") return "Запланировано"
  if (status === "queued") return "В очереди"
  if (status === "sending") return "Отправляется"
  if (status === "sent") return "Отправлено"
  if (status === "failed") return "Ошибка"
  if (status === "cancelled") return "Отменено"
  return status || "—"
}

const TARGET_TYPE_LABELS: Record<string, string> = {
  all_employees: "Все сотрудники",
  role: "По роли",
  person: "Конкретные люди",
  all_students: "Все студенты",
  all_entrants: "Все абитуриенты",
  direction: "По направлению",
  department: "По кафедре",
  study_group: "По учебной группе",
}

function sourceLabel(source: { type: string; target_id?: number }) {
  if (source.type === 'group_chat_personal_messages') return 'Студент выбранной группы'
  return TARGET_TYPE_LABELS[source.type] ?? source.type
}

function emailStatusLabel(status: string) {
  return ({smtp_accepted: 'Принято SMTP', pending: 'В очереди', retrying: 'Ожидает повтора', preparing: 'Подготовка', submitting: 'Отправка', failed: 'Ошибка', unknown: 'Результат неизвестен', skipped: 'Пропущено', cancelled: 'Отменено'} as Record<string, string>)[status] || status
}
function sentCopyStatusLabel(status: string) {
  return ({pending: 'Копия в очереди', retrying: 'Повтор сохранения копии', archiving: 'Сохранение копии', saved: 'Сохранено в «Отправленных»', failed: 'Копия не сохранена', not_required: 'Копия не требуется'} as Record<string, string>)[status] || status
}

const audienceLabel = computed(() => {
  const type = broadcast.value?.target_type || ""
  if (type === "conversation") return "Чаты"
  return TARGET_TYPE_LABELS[type] || "—"
})

// Автор рассылки. С бэкенда приходят id профиля и логин, а не ФИО, поэтому
// ФИО добираем карточкой профиля. Нет права смотреть профиль — остаётся логин.
const authorFullName = ref("")
const isScheduledCopy = computed(() => broadcast.value?.created_by === "scheduler")
watch(
  () => broadcast.value?.created_by_id ?? null,
  async (profileId) => {
    authorFullName.value = ""
    if (profileId == null || isScheduledCopy.value) return
    try {
      const profile = await fetchProfile(profileId)
      if (broadcast.value?.created_by_id === profileId) authorFullName.value = profile.full_name || ""
    } catch {
      // Нет доступа к профилю — покажем логин.
    }
  },
  { immediate: true },
)

function fillForm(item: Broadcast) {
  title.value = item.title || ""
  content.value = item.content || ""
  scheduledAt.value = toMoscowDateTimeInputValue(item.scheduled_at)
  editSendMode.value = item.scheduled_at ? "schedule" : "draft"
  const nonBulk = item.targets?.filter((target) => !BULK_TARGET_TYPES.has(target.type)) || []
  const distinctTypes = new Set(nonBulk.map((target) => target.type))
  const importedConversationTargets = nonBulk.filter(
    (target) =>
      target.type === "conversation" && (target.source_row_number != null || Object.keys(target.recipient_variables || {}).length > 0),
  )
  if (importedConversationTargets.length) {
    targetType.value = "conversation"
    targetIds.value = importedConversationTargets.map((target) => target.target_id)
    targets.value = importedConversationTargets.map((target) => ({
      type: "conversation",
      ids: [target.target_id],
      recipient_variables: target.recipient_variables || {},
      ...(target.source_row_number != null ? { source_row_number: target.source_row_number } : {}),
    }))
  } else if (distinctTypes.size > 1) {
    // Рассылка со смешанными целями (создана через «Поиск студентов и групп»).
    targetType.value = "search"
    targetIds.value = []
    const grouped: Record<string, number[]> = {}
    for (const target of nonBulk) (grouped[target.type] ||= []).push(target.target_id)
    targets.value = Object.entries(grouped).map(([type, ids]) => ({ type, ids }))
  } else {
    targetType.value = item.target_type || item.targets?.[0]?.type || "all_students"
    targetIds.value = nonBulk.map((target) => target.target_id)
    targets.value = []
  }
  sendToGroupChats.value = Boolean(item.send_to_group_chats)
  groupChatPersonalMessages.value = Boolean(item.group_chat_personal_messages)
  emailEnabled.value = Boolean(item.email_enabled)
  recipientVariables.value = (item.targets || [])
    .filter(
      (target) =>
        target.type === "person" &&
        // Строка режима повторов Excel сохраняется всегда, даже если у неё нет
        // ни одного своего плейсхолдера (файл был из одного столбца «ФИО») —
        // иначе повторное сохранение потеряло бы её `source_row_number` и
        // столкнуло бы её с первой же строкой того же профиля.
        (target.source_row_number != null ||
          Object.keys(target.recipient_variables || {}).length > 0),
    )
    .map((target) => ({
      profile_id: target.target_id,
      values: target.recipient_variables || {},
      ...(target.source_row_number != null ? { source_row_number: target.source_row_number } : {}),
    }))
  const placeholderKeys = Array.from(
    new Set([
      ...recipientVariables.value.flatMap((target) => Object.keys(target.values)),
      ...targets.value.flatMap((target) => Object.keys(target.recipient_variables || {})),
    ]),
  )
  customPlaceholders.value = placeholderKeys.map((key) => ({ key, header: key }))
  const parsed = parseBroadcastButtons(item.buttons)
  buttons.value = parsed.buttons
  buttonsPerRow.value = parsed.perRow
  surveyEnabled.value = Boolean(item.survey_points)
  surveyPoints.value = String(item.survey_points || 5)
  attachmentFile.value = null
  attachmentType.value = resolveAttachmentInfo(item)?.type || "image"
  formError.value = ""
}

// Статусы, из которых рассылка ещё уедет сама: их держит фоновый воркер.
const IN_FLIGHT_STATUSES = new Set(["queued", "sending"])
// Паузы между опросами: первые отправки проходят почти сразу, дальше реже.
const DELIVERY_POLL_DELAYS_MS = [800, 1200, 1800, 2500, 3500, 5000, 5000, 5000]
// Растёт при каждой загрузке/новом опросе — старый цикл по нему понимает, что устарел.
let pollToken = 0

// Перезапрос данных без спиннера и без перезаполнения формы: во время опроса
// страница не должна мигать и затирать то, что пользователь успел напечатать.
async function refreshData(force = false) {
  await Promise.all([
    broadcastsStore.ensureBroadcastLoaded(broadcastId.value, force),
    broadcastsStore.ensureLogsLoaded(broadcastId.value, force),
    broadcastsStore.ensureResponsesLoaded(broadcastId.value, force),
    broadcastsStore.ensureDeliveryPlanLoaded(broadcastId.value, force),
  ])
}

async function pollUntilDelivered() {
  if (!IN_FLIGHT_STATUSES.has(broadcast.value?.status || "")) return
  const token = ++pollToken
  const id = broadcastId.value
  awaitingDelivery.value = true
  try {
    for (const delay of DELIVERY_POLL_DELAYS_MS) {
      await new Promise((resolve) => setTimeout(resolve, delay))
      if (token !== pollToken || broadcastId.value !== id) return
      try {
        await refreshData(true)
      } catch {
        return
      }
      if (token !== pollToken) return
      if (!IN_FLIGHT_STATUSES.has(broadcast.value?.status || "")) {
        // Список рассылок держит свою копию статуса — обновим, если он уже загружен.
        if (broadcastsStore.hasLoadedList) void broadcastsStore.refreshBroadcasts()
        return
      }
    }
  } finally {
    if (token === pollToken) awaitingDelivery.value = false
  }
}

async function load(force = false) {
  if (!isBroadcastRoute.value || !hasValidBroadcastId.value) {
    loading.value = false
    return
  }
  // Останавливаем опрос предыдущей рассылки — дальше запустим новый, если нужно.
  pollToken++
  awaitingDelivery.value = false
  loading.value = true
  error.value = ""
  try {
    await Promise.all([refreshData(force), broadcastsStore.ensureRecurrencesLoaded(force)])
    if (broadcast.value) {
      fillForm(broadcast.value)
      sentEditMode.value = false
    }
    applyCollapseDefaults()
  } catch (e) {
    error.value = e instanceof Error ? e.message : "Не удалось загрузить рассылку"
  } finally {
    loading.value = false
  }
  // Рассылка могла быть поставлена в очередь на предыдущем экране («Отправить
  // сейчас» в конструкторе) — дожидаемся результата и здесь.
  void pollUntilDelivered()
}

function openRecurrenceModal() {
  isRecurrenceModalOpen.value = true
}

function closeRecurrenceModal() {
  isRecurrenceModalOpen.value = false
}

async function saveRecurrence(payload: RecurrencePayload) {
  if (existingRecurrence.value) {
    await broadcastsStore.saveRecurrence("edit", existingRecurrence.value.id, payload)
  } else {
    await broadcastsStore.saveRecurrence("create", null, { ...payload, broadcast_id: broadcastId.value })
  }
}

async function save() {
  if (!broadcast.value || !isEditable.value) return
  if (!content.value.trim()) {
    formError.value = "Заполните текст сообщения"
    return
  }
  if (editSendMode.value === "schedule" && !scheduledAt.value) {
    formError.value = "Укажите дату и время отправки"
    return
  }

  const usesTargets = targets.value.length > 0 || ["search", "import"].includes(targetType.value)
  if (usesTargets && targets.value.length === 0) {
    formError.value = "Выберите получателей рассылки"
    return
  }
  if (targetType.value === "conversation" && targetIds.value.length === 0 && targets.value.length === 0) {
    formError.value = "Выберите чаты рассылки"
    return
  }
  const buttonsProblem = buttonsError(buttons.value)
  if (buttonsProblem) {
    formError.value = buttonsProblem
    return
  }
  const surveyProblem = surveyPointsError(surveyEnabled.value, surveyPoints.value, buttons.value)
  if (surveyProblem) {
    formError.value = surveyProblem
    return
  }

  saving.value = true
  formError.value = ""
  try {
    await broadcastsStore.saveBroadcast("edit", broadcast.value.id, {
      title: title.value,
      content: content.value,
      ...(usesTargets
        ? { targets: targets.value }
        : {
            target_type: targetType.value,
            target_ids: BULK_TARGET_TYPES.has(targetType.value) ? [] : targetIds.value,
          }),
      recipient_variables: recipientVariables.value,
      send_to_group_chats: sendToGroupChats.value,
      group_chat_personal_messages: groupChatPersonalMessages.value && (targetType.value === "conversation" || sendToGroupChats.value),
      ...(broadcast.value?.email_available ? { email_enabled: emailEnabled.value && !broadcast.value.email_already_dispatched } : {}),
      scheduled_at: editSendMode.value === "schedule" ? fromMoscowDateTimeInputValue(scheduledAt.value) : null,
      buttons: serializeBroadcastButtons(buttons.value, buttonsPerRow.value),
      survey_points: serializeSurveyPoints(surveyEnabled.value, surveyPoints.value),
      ...(attachmentFile.value
        ? {
            attachment_file: attachmentFile.value,
            attachment_type: attachmentType.value,
          }
        : {}),
    })
    await load(true)
  } catch (e) {
    formError.value = e instanceof Error ? e.message : "Не удалось сохранить рассылку"
  } finally {
    saving.value = false
  }
}

async function recalculatePlan() {
  if (!broadcast.value) return
  recalculatingPlan.value = true
  error.value = ""
  try {
    await broadcastsStore.recomputeDeliveryPlan(broadcast.value.id)
    await load(true)
  } catch (e) {
    toast.error(e instanceof Error ? e.message : "Не удалось пересчитать план доставки")
  } finally {
    recalculatingPlan.value = false
  }
}

async function send() {
  if (!broadcast.value) return
  sending.value = true
  try {
    await broadcastsStore.dispatchBroadcast(broadcast.value.id)
    await load(true)
  } catch (e) {
    toast.error(e instanceof Error ? e.message : "Не удалось отправить рассылку")
  } finally {
    sending.value = false
  }
}

async function testSend() {
  if (!broadcast.value || testSending.value || !canTestSend.value) return
  testSending.value = true
  formError.value = ""
  testMessage.value = ""
  error.value = ""
  try {
    const result = await broadcastsStore.sendTestBroadcast(broadcast.value.id)
    testMessage.value = (result.deliveries?.length ? "Сообщение отправлено вам в доступные мессенджеры. " : "") +
      (result.email_status === "queued" ? "Письмо поставлено в почтовую очередь." : "")
  } catch (e) {
    formError.value = e instanceof Error ? e.message : "Не удалось выполнить тестовую отправку"
  } finally {
    testSending.value = false
  }
}

async function exportXlsx() {
  if (!hasValidBroadcastId.value || exporting.value) return
  exporting.value = true
  error.value = ""
  try {
    triggerBase64Download(await exportBroadcast(broadcastId.value))
  } catch (e) {
    toast.error(e instanceof Error ? e.message : "Не удалось выгрузить рассылку в XLSX")
  } finally {
    exporting.value = false
  }
}

async function duplicate() {
  if (!broadcast.value || duplicating.value) return
  duplicating.value = true
  error.value = ""
  try {
    const newId = await broadcastsStore.copyBroadcast(broadcast.value.id)
    router.push("/communications/broadcasts/" + newId)
  } catch (e) {
    toast.error(e instanceof Error ? e.message : "Не удалось создать копию рассылки")
  } finally {
    duplicating.value = false
  }
}

async function remove() {
  if (!broadcast.value) return
  if (!confirm("Удалить рассылку?")) return
  deleting.value = true
  try {
    await broadcastsStore.removeBroadcast(broadcast.value.id)
    router.push("/communications/broadcasts")
  } catch (e) {
    toast.error(e instanceof Error ? e.message : "Не удалось удалить рассылку")
  } finally {
    deleting.value = false
  }
}

function toggleSentEdit() {
  if (sentEditMode.value) {
    // Выход из режима правки — откатываем несохранённые изменения к сохранённой версии.
    if (broadcast.value) fillForm(broadcast.value)
    sentEditMode.value = false
  } else {
    sentEditMode.value = true
  }
}

async function saveSentMessage() {
  if (!broadcast.value || !isSentMessageEditable.value) return
  if (!content.value.trim()) {
    formError.value = "Заполните текст сообщения"
    return
  }
  const buttonsProblem = buttonsError(buttons.value)
  if (buttonsProblem) {
    formError.value = buttonsProblem
    return
  }

  editingSent.value = true
  formError.value = ""
  error.value = ""
  try {
    const result = await broadcastsStore.editDispatchedBroadcast(broadcast.value.id, {
      title: title.value,
      content: content.value,
      buttons: serializeBroadcastButtons(buttons.value, buttonsPerRow.value),
      ...(attachmentFile.value
        ? {
            attachment_file: attachmentFile.value,
            attachment_type: attachmentType.value,
          }
        : {}),
    })
    await load(true)
    // HTTP успешен даже когда часть сообщений не доехала — молча это скрывать
    // нельзя: у получателя останется старый текст.
    if (result.failed) {
      toast.error(`Обновлено сообщений: ${result.updated}, не удалось: ${result.failed}`)
    } else {
      toast.success(`Обновлено сообщений: ${result.updated}`)
    }
  } catch (e) {
    formError.value = e instanceof Error ? e.message : "Не удалось обновить отправленные сообщения"
  } finally {
    editingSent.value = false
  }
}

async function revokeSentMessage() {
  if (!broadcast.value || !isSentMessageEditable.value) return
  if (!confirm("Отозвать уже отправленные сообщения у получателей?")) return
  revokingSent.value = true
  error.value = ""
  try {
    const result = await broadcastsStore.revokeDispatchedBroadcast(broadcast.value.id)
    await load(true)
    // Пока хоть одно сообщение не отозвано, рассылка остаётся «Отправленной» —
    // без числа отказов это выглядело бы как проигнорированное нажатие.
    if (result.failed) {
      toast.error(`Отозвано сообщений: ${result.revoked}, не удалось: ${result.failed}`)
    } else {
      toast.success(`Отозвано сообщений: ${result.revoked}`)
    }
  } catch (e) {
    toast.error(e instanceof Error ? e.message : "Не удалось отозвать отправленные сообщения")
  } finally {
    revokingSent.value = false
  }
}

// Получатели берём из плана доставки (в логах и нажатиях хранятся только id) —
// оттуда и ФИО, и id профиля, по которому строится ссылка на карточку человека.
// Индекс по id обязан включать канал: Telegram ID одного человека может совпасть
// с MAX ID другого, и «голый» числовой ключ подписал бы строку чужим именем.
interface RecipientInfo {
  name: string
  profileId: number | null
  kind: RecipientKind
}

const recipientIndex = computed(() => {
  const byMessenger: Record<string, RecipientInfo> = {}
  const byProfile: Record<number, RecipientInfo> = {}
  // Беседы отдельно: у них нет ни профиля, ни id мессенджера, и единственный
  // ключ, по которому строку журнала можно подписать, — адрес чата.
  const byChat: Record<string, RecipientInfo> = {}
  for (const row of deliveryPlan.value) {
    const info: RecipientInfo = {
      name: row.recipient_name || "",
      profileId: row.recipient_profile_id ?? null,
      kind: row.recipient_kind || "",
    }
    if (row.recipient_chat_id) byChat[`${row.channel || 'max'}:${row.recipient_chat_id}`] = info
    if (row.recipient_max_user_id != null) byMessenger[`max:${row.recipient_max_user_id}`] = info
    if (row.recipient_telegram_user_id != null) byMessenger[`telegram:${row.recipient_telegram_user_id}`] = info
    if (row.recipient_profile_id != null) byProfile[row.recipient_profile_id] = info
  }
  return { byMessenger, byProfile, byChat }
})

// Ссылка на карточку человека. Студент и сотрудник живут на разных страницах, а
// справочник студентов открыт не всем — без доступа ссылку не рисуем вовсе, иначе
// она уводила бы на «Нет доступа».
function profileHref(profileId: number | null | undefined, kind: RecipientKind = ""): string | null {
  if (!profileId) return null
  if (kind === "student") return auth.canViewStudents ? `/structure/students/${profileId}` : null
  return auth.canViewEmployees ? `/structure/employees/${profileId}` : null
}

function planHref(row: DeliveryPlanItem): string | null {
  if (row.recipient_type === "conversation") return null
  return profileHref(row.recipient_profile_id, row.recipient_kind)
}

// Получатель строки лога: беседа — по адресу чата, человек — по профилю, затем
// по паре «канал + id мессенджера».
function logRecipient(log: BroadcastLog): RecipientInfo | null {
  const { byMessenger, byProfile, byChat } = recipientIndex.value
  if (log.recipient_chat_id) {
    return byChat[`${log.channel || 'max'}:${log.recipient_chat_id}`] ?? { name: "", profileId: null, kind: "" }
  }
  if (log.recipient_profile_id != null && byProfile[log.recipient_profile_id]) {
    return byProfile[log.recipient_profile_id]
  }
  const messengerId = logMessengerId(log)
  const channel = log.channel || "max"
  if (messengerId != null && byMessenger[`${channel}:${messengerId}`]) return byMessenger[`${channel}:${messengerId}`]
  if (log.recipient_profile_id != null) return { name: "", profileId: log.recipient_profile_id, kind: "" }
  return null
}

function logMessengerId(log: BroadcastLog): number | null {
  return (log.channel === "telegram" ? log.recipient_telegram_user_id : log.recipient_max_user_id) ?? null
}

function recipientLabel(log: BroadcastLog): string {
  const recipient = logRecipient(log)
  if (recipient?.name) return recipient.name
  // Беседу удалили из системы после отправки — остаётся её адрес в мессенджере.
  if (log.recipient_chat_id) return `Чат ${log.recipient_chat_id}`
  const messengerId = logMessengerId(log)
  if (messengerId != null) return `${channelLabel(log)} ${messengerId}`
  if (log.recipient_profile_id != null) return `Профиль #${log.recipient_profile_id}`
  if (log.employee_id != null) return `#${log.employee_id}`
  return "—"
}

function logHref(log: BroadcastLog): string | null {
  const recipient = logRecipient(log)
  return recipient ? profileHref(recipient.profileId, recipient.kind) : null
}

// Нажатие кнопки: id профиля приходит с бэкенда (в т.ч. восстановленный по плану
// доставки для старых записей), вид получателя — из того же плана.
function responseHref(response: BroadcastButtonResponse): string | null {
  const profileId = response.recipient_profile_id ?? null
  if (!profileId) return null
  return profileHref(
    profileId,
    response.recipient_kind || recipientIndex.value.byProfile[profileId]?.kind || "",
  )
}

function responseLabel(response: BroadcastButtonResponse): string {
  const profileId = response.recipient_profile_id ?? null
  const known = profileId != null ? recipientIndex.value.byProfile[profileId]?.name : ""
  if (response.employee_name || known) return response.employee_name || known || ""
  if (profileId != null) return `Профиль #${profileId}`
  if (response.employee_id != null) return `#${response.employee_id}`
  return "—"
}

function channelLabel(log: BroadcastLog): string {
  return log.channel_label || (log.channel === "telegram" ? "Telegram" : "MAX")
}

watch(
  () => [route.name, route.params.id],
  () => {
    void load()
  },
  { immediate: true },
)

// Пока страница видима, обновляем статус, не перезаписывая редактируемые поля.
// Возврат на вкладку или маршрут запускает немедленное обновление.
useAutoRefresh(async () => {
  if (!isBroadcastRoute.value || !hasValidBroadcastId.value) return
  if (saving.value || deleting.value || editingSent.value || revokingSent.value || recalculatingPlan.value) return
  const previousStatus = broadcast.value?.status
  await refreshData(true)
  if (previousStatus !== broadcast.value?.status && broadcastsStore.hasLoadedList) {
    await broadcastsStore.refreshBroadcasts()
  }
}, { intervalMs: 5_000 })

onBeforeUnmount(() => {
  // Обрываем опрос статуса, чтобы он не дёргал API после ухода со страницы.
  pollToken++
})
</script>

<template>
  <div class="page">
    <div class="detail-topbar">
      <button class="btn btn-ghost btn-sm" type="button" @click="router.push('/communications/broadcasts')">
        <Icon name="arrow-left" :size="16" /><span>К рассылкам</span>
      </button>
    </div>

    <PageHeader :title="broadcast?.title || 'Рассылка #' + broadcastId">
      <template #title-tag>
        <span
          v-if="broadcast"
          :class="broadcastStatusClass(broadcast.status)"
          class="broadcast-status"
        >
          {{ statusLabel(broadcast.status || "") }}
        </span>
      </template>
      <template v-if="broadcast" #actions>
        <button
          v-if="!isRevoked && canDuplicateBroadcast"
          class="btn btn-secondary btn-sm"
          type="button"
          @click="duplicate"
          :disabled="duplicating"
        >
          <Icon name="copy" :size="15" /><span>{{ duplicating ? "Копирование…" : "Дублировать" }}</span>
        </button>
        <!-- Расписание — атрибут рассылки, поэтому наследует право на её изменение. -->
        <button
          v-if="!isRevoked && canEditBroadcast"
          class="btn btn-secondary btn-sm"
          type="button"
          @click="openRecurrenceModal"
        >
          <Icon name="calendar" :size="15" /><span>{{ existingRecurrence ? "Изменить расписание" : "В расписание" }}</span>
        </button>
        <button
          v-if="canExportBroadcast"
          class="btn btn-secondary btn-sm"
          type="button"
          @click="exportXlsx"
          :disabled="exporting"
        >
          <Icon name="download" :size="15" /><span>{{ exporting ? "Выгрузка…" : "XLSX" }}</span>
        </button>
        <button
          v-if="canDeleteBroadcast"
          class="btn btn-danger btn-sm"
          type="button"
          @click="remove"
          :disabled="deleting"
        >
          <Icon name="trash" :size="15" /><span>{{ deleting ? "Удаление…" : "Удалить" }}</span>
        </button>
      </template>
    </PageHeader>

    <LoadingSpinner v-if="loading" />
    <ErrorBanner v-else-if="error" :message="error" @retry="() => load(true)" />

    <div v-else-if="broadcast" class="ev-stack">
      <!-- Состояние рассылки плашками сверху, как у мероприятия: что происходит
           сейчас и что пошло не так — видно до таблиц. -->
      <div v-if="awaitingDelivery || broadcast.status === 'sending'" class="ev-notice" role="status">
        <Icon name="refresh" :size="18" class="notice-spin" />
        <span><strong>Рассылка отправляется.</strong> Статус и история обновятся сами — страницу можно не перезагружать.</span>
      </div>
      <div
        v-if="broadcast.dispatch_error && (broadcast.status === 'failed' || broadcast.status === 'partial_failed' || broadcast.status === 'skipped')"
        class="ev-notice ev-notice-danger"
      >
        <span><strong>Отправка завершилась с ошибкой.</strong> {{ broadcast.dispatch_error }}</span>
      </div>
      <div v-if="isRevoked" class="ev-notice ev-notice-warning">
        <span><strong>Сообщения отозваны у получателей.</strong> Рассылку можно только просматривать.</span>
      </div>
      <div v-if="existingRecurrence" class="ev-notice">
        <Icon name="calendar" :size="18" />
        <span>Рассылка стоит в расписании и повторяется автоматически.</span>
      </div>

      <!-- Паспорт рассылки: кто, кому и когда. -->
      <section class="ev-card">
        <dl class="facts">
          <div class="fact">
            <dt>Автор</dt>
            <dd>
              <span v-if="isScheduledCopy">Расписание</span>
              <PersonLink
                v-else-if="authorFullName"
                :name="authorFullName"
                :profile-id="broadcast.created_by_id"
              />
              <span v-else>{{ broadcast.created_by || "—" }}</span>
            </dd>
          </div>
          <div class="fact"><dt>Подразделение</dt><dd>{{ broadcast.author_subdivision_name || "—" }}</dd></div>
          <div class="fact"><dt>Аудитория</dt><dd>{{ audienceLabel }}</dd></div>
          <div class="fact">
            <dt>Получателей</dt>
            <dd class="numeric">{{ deliverySummary.total || "—" }}</dd>
          </div>
          <div class="fact"><dt>Создана</dt><dd class="numeric">{{ formatDateTime(broadcast.created_at) }}</dd></div>
          <div class="fact"><dt>Запланирована</dt><dd class="numeric">{{ formatDateTime(broadcast.scheduled_at) }}</dd></div>
          <div class="fact"><dt>В очереди</dt><dd class="numeric">{{ formatDateTime(broadcast.queued_at) }}</dd></div>
          <div class="fact"><dt>Отправлена</dt><dd class="numeric">{{ formatDateTime(broadcast.sent_at) }}</dd></div>
        </dl>
      </section>

      <template v-if="isEditable">
        <ErrorBanner v-if="formError" :message="formError" @retry="save" />

        <section class="ev-card">
          <header class="ev-card-head">
            <h2 class="ev-card-title">
              <span class="ev-card-title-icon"><Icon name="mail" :size="16" /></span>
              Сообщение
            </h2>
          </header>
          <p class="table-note section-lead">
            Редактирование доступно для черновиков, запланированных, ожидающих очередь, отменённых и неуспешных рассылок.
          </p>
          <div class="field-grid">
            <label class="field field-span-full">
              <span class="field-label">Заголовок</span>
              <input class="input" v-model="title" placeholder="Например: Важное объявление" />
            </label>

            <div class="field field-span-full">
              <span class="field-label">Текст</span>
              <MessageEditor email-exclusion ref="editor" v-model="content" :rows="8" placeholder="Текст уведомления..." />
              <PlaceholderHints :columns="customPlaceholders" :text="content" @insert="editor?.insertAtCursor($event)" />
            </div>

            <div class="field field-span-full">
              <span class="field-label">Вложение</span>
              <BroadcastAttachmentField
                v-model:file="attachmentFile"
                v-model:type="attachmentType"
                :existing="attachmentInfo"
              />
            </div>
          </div>
        </section>

        <section class="ev-card">
          <header class="ev-card-head">
            <h2 class="ev-card-title">
              <span class="ev-card-title-icon"><Icon name="users" :size="16" /></span>
              Получатели
            </h2>
          </header>
          <AudiencePicker
            v-model:target-type="targetType"
            v-model:target-ids="targetIds"
            v-model:targets="targets"
            v-model:send-to-group-chats="sendToGroupChats"
            v-model:group-chat-personal-messages="groupChatPersonalMessages"
            v-model:recipient-variables="recipientVariables"
            v-model:custom-placeholders="customPlaceholders"
            :people-labels="peopleLabels"
          />
        </section>

        <section class="ev-card">
          <header class="ev-card-head">
            <h2 class="ev-card-title">
              <span class="ev-card-title-icon"><Icon name="grip" :size="16" /></span>
              Кнопки
            </h2>
          </header>
          <BroadcastButtonsEditor v-model:buttons="buttons" v-model:per-row="buttonsPerRow" />
          <!-- Чужой опрос за баллы автор без права начислять баллы видит и может снять,
               но не включить заново и не поменять число: так же проверяет sender-service. -->
          <BroadcastSurveyPoints
            v-if="auth.canReviewAchievements || broadcast?.survey_points"
            v-model:enabled="surveyEnabled"
            v-model:points="surveyPoints"
            :locked="!auth.canReviewAchievements"
          />
        </section>

        <section class="ev-card">
          <header class="ev-card-head">
            <h2 class="ev-card-title">
              <span class="ev-card-title-icon"><Icon name="calendar" :size="16" /></span>
              Отправка
            </h2>
          </header>
          <BroadcastSendMode :allow-now="false" v-model:mode="editSendMode" v-model:scheduled-at="scheduledAt" />
          <label v-if="broadcast?.email_available" class="field">
            <span class="check-inline"><input type="checkbox" v-model="emailEnabled" :disabled="broadcast?.email_already_dispatched" /> Также отправить на почту с iripnews@mirea.ru</span>
            <span v-if="broadcast?.email_already_dispatched" class="table-note">Почтовая отправка уже запускалась. Изменение отменит оставшуюся почту. Для нового письма создайте копию рассылки.</span>
            <span class="table-note">Сначала подставляются персональные значения. Одинаковые письма отправляются через проверенные списки, разные — отдельно. Адреса, которые почтовый портал не принимает в список, получают прямое письмо. Вложения до 10 МиБ включаются в письмо. Общий лимит — 100 разных адресов в сутки по Москве; остальные письма сохраняются в очереди на следующие дни. Кнопки и фрагменты «Не отправлять на почту» остаются только в MAX/Telegram. Письмо нельзя изменить или отозвать.</span>
          </label>
        </section>

        <section v-if="canTestSend" class="ev-card">
          <header class="ev-card-head">
            <h2 class="ev-card-title">
              <span class="ev-card-title-icon"><Icon name="smartphone" :size="16" /></span>
              Тестовая отправка
            </h2>
            <button class="btn btn-secondary btn-sm" type="button" @click="testSend" :disabled="testSending">
              {{ testSending ? "Отправка..." : "Отправить тест себе" }}
            </button>
          </header>
          <p class="ev-hint test-hint">
            Сообщение только вам в доступные каналы, при включённой почте — письмо в очередь. Уходит сохранённая версия рассылки —
            сохраните изменения перед тестом. Статус рассылки и план доставки не меняются.
          </p>
          <div v-if="testMessage" class="ev-notice ev-notice-success test-result" role="status">
            <Icon name="check" :size="18" />
            <span>{{ testMessage }}</span>
          </div>
        </section>

        <!-- У черновика панель действий уезжает вниз (под план доставки), см. ниже. -->
        <div v-if="!isDraft" class="action-row sticky-actions">
          <button class="btn btn-secondary" type="button" @click="recalculatePlan" :disabled="recalculatingPlan || saving">
            {{ recalculatingPlan ? "Пересчёт..." : "Пересчитать план доставки" }}
          </button>
          <button
            v-if="canEditBroadcast"
            class="btn btn-secondary"
            type="button"
            @click="save"
            :disabled="saving"
          >
            {{ saving ? "Сохранение..." : "Сохранить" }}
          </button>
          <button
            v-if="canSendNow"
            class="btn btn-primary"
            type="button"
            @click="send"
            :disabled="sending || awaitingDelivery || saving || deleting"
          >
            {{ sending ? "Постановка в очередь…" : awaitingDelivery ? "Отправка…" : "Отправить сейчас" }}
          </button>
        </div>
      </template>

      <section class="ev-card">
        <button class="collapse-head" type="button" :aria-expanded="!planCollapsed" @click="planCollapsed = !planCollapsed">
          <span class="ev-card-title">
            <span class="ev-card-title-icon"><Icon name="list" :size="16" /></span>
            План доставки
          </span>
          <span v-if="deliveryPlan.length" class="count-pill">{{ deliveryPlan.length }}</span>
          <span class="collapse-toggle">
            {{ planCollapsed ? "Развернуть" : "Свернуть" }}
            <Icon :name="planCollapsed ? 'chevron-right' : 'chevron-down'" :size="16" />
          </span>
        </button>
        <div class="plan-summary">
          <span class="summary-chip">Всего <strong>{{ deliverySummary.total }}</strong></span>
          <span v-if="deliverySummary.conversation_total" class="summary-chip">Чатов <strong>{{ deliverySummary.conversation_total }}</strong></span>
          <span v-if="deliverySummary.employee_total" class="summary-chip">Личных получателей <strong>{{ deliverySummary.employee_total }}</strong></span>
          <span
            v-for="(count, status) in deliverySummary.status_counts"
            :key="status"
            class="summary-chip"
            :class="'summary-chip-' + String(status)"
          >{{ deliveryStatusLabel(String(status)) }} <strong>{{ count }}</strong></span>
        </div>
        <template v-if="!planCollapsed">
          <div v-if="deliveryPlan.length" class="table-shell">
            <table
              class="data-table broadcast-data-table delivery-plan-table"
              :class="{ 'delivery-plan-table-chat': isChatBroadcast }"
            >
              <colgroup>
                <col class="plan-col-recipient" />
                <col v-if="!isChatBroadcast" class="plan-col-id" />
                <col v-if="!isChatBroadcast" class="plan-col-id" />
                <col class="plan-col-source" />
                <col class="plan-col-status" />
                <col class="plan-col-error" />
              </colgroup>
              <thead>
                <tr>
                  <th>{{ isChatBroadcast ? "Чат" : "Получатель" }}</th>
                  <th v-if="!isChatBroadcast">MAX ID</th>
                  <th v-if="!isChatBroadcast">Telegram ID</th>
                  <th>Источник</th>
                  <th>Статус</th>
                  <th>Ошибка</th>
                </tr>
              </thead>
              <tbody>
                <!-- data-label — подписи полей в карточке, в которую строка
                     превращается на телефоне («Адаптивная таблица» в style.css). -->
                <tr v-for="row in deliveryPlan" :key="row.recipient_key">
                  <td class="td-primary">
                    <RouterLink v-if="planHref(row)" :to="planHref(row)!" class="table-link">{{ row.recipient_name }}</RouterLink>
                    <span v-else class="recipient-name">{{ row.recipient_name }}</span>
                    <small class="table-note row-source">{{ row.recipient_type === 'conversation' ? `Чат · ${row.channel === 'telegram' ? 'Telegram' : 'MAX'}` : `Личные сообщения · ${[row.recipient_max_user_id != null ? 'MAX' : '', row.recipient_telegram_user_id != null ? 'Telegram' : ''].filter(Boolean).join(' + ')}` }}</small>
                    <!-- Режим повторов Excel: у одного человека строк плана несколько,
                         и различает их только номер строки исходного файла. -->
                    <small v-if="row.source_row_number != null" class="table-note row-source">Строка Excel: {{ row.source_row_number }}</small>
                  </td>
                  <td v-if="!isChatBroadcast" class="td-hidden-phone" data-label="MAX ID">
                    <span class="table-note">{{ row.recipient_max_user_id ?? "—" }}</span>
                  </td>
                  <td v-if="!isChatBroadcast" class="td-hidden-phone" data-label="Telegram ID">
                    <span class="table-note">{{ row.recipient_telegram_user_id ?? "—" }}</span>
                  </td>
                  <td data-label="Источник"><span class="table-note">{{ row.sources.map(sourceLabel).join(", ") }}</span></td>
                  <td data-label="Статус">
                    <span :class="row.status === 'sent' ? 'badge-pass' : row.status === 'failed' ? 'badge-fail' : 'badge-inactive'">
                      {{ deliveryStatusLabel(row.status) }}
                    </span>
                  </td>
                  <td :class="{ 'td-hidden-phone': !row.error }" data-label="Ошибка">
                    <span class="table-note">{{ row.error || "—" }}</span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <EmptyState v-else message="План доставки ещё не рассчитан." />
        </template>
      </section>

      <!-- У черновика панель действий стоит последней — после плана доставки. -->
      <div v-if="isDraft" class="action-row sticky-actions">
        <button class="btn btn-secondary" type="button" @click="recalculatePlan" :disabled="recalculatingPlan || saving">
          {{ recalculatingPlan ? "Пересчёт..." : "Пересчитать план доставки" }}
        </button>
        <button
          v-if="canEditBroadcast"
          class="btn btn-secondary"
          type="button"
          @click="save"
          :disabled="saving"
        >
          {{ saving ? "Сохранение..." : "Сохранить" }}
        </button>
        <button
          v-if="canSendNow"
          class="btn btn-primary"
          type="button"
          @click="send"
          :disabled="sending || awaitingDelivery || saving || deleting"
        >
          {{ sending ? "Постановка в очередь…" : awaitingDelivery ? "Отправка…" : "Отправить сейчас" }}
        </button>
      </div>

      <section v-if="isSentMessageViewable" class="ev-card">
        <header class="ev-card-head">
          <h2 class="ev-card-title">
            <span class="ev-card-title-icon"><Icon name="mail" :size="16" /></span>
            {{ isRevoked ? "Отозванное сообщение" : sentEditMode ? "Редактирование отправленного сообщения" : "Отправленное сообщение" }}
          </h2>
        </header>
        <p v-if="sentEditMode && isSentMessageEditable" class="table-note section-lead">
          {{ isChatBroadcast
            ? "Изменения уйдут в те чаты, где сохранён ID отправленного сообщения."
            : "Изменения отправятся получателям, у которых сохранён MAX message ID." }}
        </p>

        <ErrorBanner v-if="sentEditMode && isSentMessageEditable && formError" :message="formError" @retry="saveSentMessage" />

        <div v-if="sentEditMode && isSentMessageEditable" class="field-grid">
          <label class="field field-span-full">
            <span class="field-label">Заголовок</span>
            <input class="input" v-model="title" placeholder="Например: Важное объявление" />
          </label>

          <div class="field field-span-full">
            <span class="field-label">Сообщение</span>
            <MessageEditor email-exclusion ref="sentEditor" v-model="content" :rows="8" placeholder="Текст уведомления..." />
            <span class="table-note">Поддерживаются форматирование (<b>жирный</b>, <i>курсив</i>, <u>подчёркнутый</u>, <del>зачёркнутый</del>, ссылка) и те же плейсхолдеры, что и при первичной отправке.</span>
            <PlaceholderHints :columns="customPlaceholders" :text="content" @insert="sentEditor?.insertAtCursor($event)" />
          </div>

          <div class="field field-span-full">
            <span class="field-label">Вложение</span>
            <BroadcastAttachmentField
              v-model:file="attachmentFile"
              v-model:type="attachmentType"
              :existing="attachmentInfo"
            />
          </div>

          <div class="section field-span-full">
            <span class="field-label">Кнопки</span>
            <BroadcastButtonsEditor v-model:buttons="buttons" v-model:per-row="buttonsPerRow" />
          </div>
        </div>

        <!-- Неактивное состояние: поля показываем как сведения о рассылке, а не инпуты. -->
        <div v-else class="sent-view">
          <div class="sent-view-item">
            <span class="field-label">Заголовок</span>
            <p v-if="broadcast.title" class="sent-view-title">{{ broadcast.title }}</p>
            <p v-else class="table-note">Без заголовка</p>
          </div>

          <div class="sent-view-item">
            <span class="field-label">Сообщение</span>
            <div v-if="broadcast.content" class="sent-view-content" v-html="safeBroadcastContent"></div>
            <p v-else class="table-note">—</p>
          </div>

          <div v-if="attachmentInfo" class="sent-view-item">
            <span class="field-label">Вложение</span>
            <component
              :is="attachmentInfo.url ? 'a' : 'div'"
              class="sent-view-attach"
              :href="attachmentInfo.url || undefined"
              :target="attachmentInfo.url ? '_blank' : undefined"
              :rel="attachmentInfo.url ? 'noopener' : undefined"
            >
              <span class="sent-view-attach-thumb">
                <img v-if="attachmentInfo.type === 'image' && attachmentInfo.url" :src="attachmentInfo.url" alt="" />
                <Icon v-else :name="attachIcon" :size="20" />
              </span>
              <span class="sent-view-attach-name">{{ attachmentInfo.name || "Вложение" }}</span>
            </component>
          </div>

          <div v-if="sentButtonRows.length" class="sent-view-item">
            <span class="field-label">Кнопки</span>
            <div class="sent-view-buttons">
              <div v-for="(rowButtons, ri) in sentButtonRows" :key="ri" class="sent-view-button-row">
                <span
                  v-for="button in rowButtons"
                  :key="button.id"
                  class="sent-view-button"
                  :title="
                    button.kind === 'link'
                      ? `Ссылка: ${button.url} — нажатия не отслеживаются`
                      : 'Автоответ: ' + (button.reply_text || DEFAULT_BUTTON_REPLY)
                  "
                >
                  {{ button.text }}
                  <Icon
                    :name="button.kind === 'link' ? 'link' : 'message-circle'"
                    :size="13"
                    class="sent-view-button-reply"
                  />
                </span>
              </div>
            </div>
          </div>

          <div v-if="broadcast.survey_points" class="sent-view-item">
            <span class="field-label">Опрос за баллы</span>
            <p class="sent-view-survey">
              <Icon name="award" :size="16" />
              {{ pointsText(broadcast.survey_points) }} за ответ — студенту, один раз на рассылку
            </p>
          </div>
        </div>

        <div v-if="isSentMessageEditable" class="action-row sent-actions" style="margin-top: 18px">
          <button
            v-if="sentEditMode && sentMessageDirty"
            class="btn btn-primary"
            type="button"
            @click="saveSentMessage"
            :disabled="editingSent || revokingSent"
          >
            {{ editingSent ? "Обновление..." : "Обновить у получателей" }}
          </button>
          <button
            class="btn btn-secondary"
            type="button"
            @click="toggleSentEdit"
            :disabled="editingSent || revokingSent"
          >
            <span>{{ sentEditMode ? "Отменить" : "Редактировать" }}</span>
          </button>
          <button class="btn btn-danger" type="button" @click="revokeSentMessage" :disabled="editingSent || revokingSent">
            {{ revokingSent ? "Отзыв..." : "Отозвать сообщения" }}
          </button>
        </div>
      </section>

      <section v-if="broadcast?.email_enabled || broadcast?.email_summary?.dispatches.length" class="ev-card">
        <header class="ev-card-head"><h2 class="ev-card-title">Почта · iripnews@mirea.ru</h2></header>
        <p class="table-note">Отдельный канал. «Принято SMTP» подтверждает приём сервером МИРЭА. Редактирование и отзыв действуют только в MAX и Telegram.</p>
        <div class="action-row">
          <span v-for="(count, status) in broadcast?.email_summary?.counts" :key="status">
            {{ emailStatusLabel(String(status)) }}: {{ count }}
          </span>
        </div>
        <p v-if="broadcast?.email_summary?.quota" class="table-note">Сегодня для всего сайта использовано {{ broadcast.email_summary.quota.used }} из {{ broadcast.email_summary.quota.limit }} разных адресов. Осталось {{ broadcast.email_summary.quota.remaining }}; новый лимит {{ formatDateTime(broadcast.email_summary.quota.resets_at) }} (Москва).</p>
        <p v-for="(dispatch, index) in broadcast?.email_summary?.dispatches" :key="index" class="table-note">
          {{ ({pending: 'Почта в очереди', planning: 'Подготовка адресов', retrying: 'Повтор подготовки почты', ready: 'Адреса подготовлены', failed: 'Ошибка почты', cancelled: 'Почта отменена'} as Record<string, string>)[dispatch.status] || dispatch.status }}<span v-if="dispatch.error">: {{ dispatch.error }}</span>
        </p>
        <p v-for="item in broadcast?.email_summary?.errors" :key="item.error" class="table-note">{{ item.error }}: {{ item.count }}</p>
        <div class="action-row">
          <span v-for="(count, status) in broadcast?.email_summary?.sent_copies" :key="status">{{ sentCopyStatusLabel(String(status)) }}: {{ count }}</span>
        </div>
        <p v-for="item in broadcast?.email_summary?.sent_copy_errors" :key="item.error" class="table-note">{{ item.error }}: {{ item.count }}</p>
        <div v-if="broadcast?.email_summary?.recipients?.length" class="table-shell">
          <table class="data-table broadcast-data-table">
            <thead><tr><th>Получатель почты</th><th>Адрес</th><th>Отправка</th><th>«Отправленные»</th></tr></thead>
            <tbody><tr v-for="(recipient, index) in broadcast.email_summary.recipients" :key="index">
              <td>{{ recipient.name || (recipient.group_id != null ? 'Учебная группа' : 'Получатель') }}</td>
              <td>{{ recipient.address || '—' }}</td>
              <td>{{ emailStatusLabel(recipient.status) }}<small v-if="recipient.error" class="table-note"> · {{ recipient.error }}</small><small v-if="recipient.available_at" class="table-note"> · Следующая попытка: {{ formatDateTime(recipient.available_at) }} (Москва)</small></td>
              <td>{{ sentCopyStatusLabel(recipient.sent_copy_status) }}</td>
            </tr></tbody>
          </table>
        </div>
      </section>

      <section v-if="!isDraft" class="ev-card">
        <div class="section-head log-head">
          <button class="collapse-head" type="button" :aria-expanded="!logsCollapsed" @click="logsCollapsed = !logsCollapsed">
            <span class="ev-card-title">
              <span class="ev-card-title-icon"><Icon name="megaphone" :size="16" /></span>
              История отправки
            </span>
            <span v-if="visibleLogs.length" class="count-pill">{{ visibleLogs.length }}</span>
            <span class="collapse-toggle">
              {{ logsCollapsed ? "Развернуть" : "Свернуть" }}
              <Icon :name="logsCollapsed ? 'chevron-right' : 'chevron-down'" :size="16" />
            </span>
          </button>
          <!-- В беседы пишет только MAX: фильтровать по каналам нечего. -->
          <div v-if="!logsCollapsed && !isChatBroadcast" class="log-channel-filter">
            <SelectMenu v-model="logChannel" :options="logChannelOptions" aria-label="Канал" />
          </div>
        </div>
        <div v-if="!logsCollapsed" class="table-shell">
          <table
            class="data-table broadcast-data-table delivery-history-table"
            :class="{ 'delivery-history-table-chat': isChatBroadcast }"
          >
            <colgroup>
              <col class="history-col-recipient" />
              <col v-if="!isChatBroadcast" class="history-col-channel" />
              <col v-if="!isChatBroadcast" class="history-col-id" />
              <col class="history-col-status" />
              <col class="history-col-error" />
              <col class="history-col-sent" />
            </colgroup>
            <thead>
              <tr>
                <th>{{ isChatBroadcast ? "Чат" : "Получатель" }}</th>
                <th v-if="!isChatBroadcast">Канал</th>
                <th v-if="!isChatBroadcast">ID получателя</th>
                <th>Статус</th>
                <th>Ошибка</th>
                <th>Отправлено</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="log in visibleLogs" :key="log.id">
                <td class="td-primary">
                  <RouterLink v-if="logHref(log)" :to="logHref(log)!" class="table-link">{{ recipientLabel(log) }}</RouterLink>
                  <span v-else class="recipient-name">{{ recipientLabel(log) }}</span>
                  <!-- Тот же номер строки, что и в плане: без него две доставки
                       одному человеку в журнале неразличимы. -->
                  <small v-if="log.source_row_number != null" class="table-note row-source">Строка Excel: {{ log.source_row_number }}</small>
                </td>
                <td v-if="!isChatBroadcast" data-label="Канал"><span class="table-note">{{ channelLabel(log) }}</span></td>
                <td v-if="!isChatBroadcast" class="td-hidden-phone" data-label="ID получателя">
                  <span class="table-note">{{ logMessengerId(log) ?? "—" }}</span>
                </td>
                <td data-label="Статус">
                  <span :class="log.status === 'sent' ? 'badge-pass' : log.status === 'failed' ? 'badge-fail' : 'badge-inactive'">
                    {{ log.status === 'sent' ? "Отправлено" : log.status === 'failed' ? "Ошибка" : "Отправляется" }}
                  </span>
                </td>
                <td :class="{ 'td-hidden-phone': !log.error }" data-label="Ошибка">
                  <span class="table-note">{{ log.error || "—" }}</span>
                </td>
                <td data-label="Отправлено"><span class="table-note">{{ formatDateTime(log.sent_at, { seconds: true }) }}</span></td>
              </tr>
            </tbody>
          </table>
          <EmptyState v-if="!visibleLogs.length" message="История отправки пуста" />
        </div>
      </section>

      <section v-if="!isDraft" class="ev-card">
        <header class="ev-card-head">
          <h2 class="ev-card-title">
            <span class="ev-card-title-icon"><Icon name="message-circle" :size="16" /></span>
            Ответы на кнопки
          </h2>
          <span v-if="responses.length" class="count-pill">{{ responses.length }}</span>
        </header>
        <div class="table-shell">
          <table class="data-table broadcast-data-table response-table">
            <colgroup>
              <col class="response-col-time" />
              <col class="response-col-button" />
              <col class="response-col-channel" />
              <col class="response-col-recipient" />
            </colgroup>
            <thead>
              <tr>
                <th>Время нажатия</th>
                <th>Кнопка</th>
                <th>Канал</th>
                <th>Участник</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="response in responses" :key="response.id">
                <td data-label="Время нажатия"><span class="table-note">{{ formatDateTime(response.created_at, { seconds: true }) }}</span></td>
                <td data-label="Кнопка"><span class="table-link">{{ response.button_text }}</span></td>
                <td data-label="Канал"><span class="table-note">{{ response.channel === "telegram" ? "Telegram" : "MAX" }}</span></td>
                <td data-label="Участник">
                  <RouterLink v-if="responseHref(response)" :to="responseHref(response)!" class="table-link">
                    {{ responseLabel(response) }}
                  </RouterLink>
                  <span v-else class="recipient-name">{{ responseLabel(response) }}</span>
                </td>
              </tr>
            </tbody>
          </table>
          <EmptyState v-if="!responses.length" message="Ответов на кнопки пока нет" />
        </div>
      </section>
    </div>

    <RecurrenceEditorModal
      :open="isRecurrenceModalOpen"
      :title="broadcast?.title ?? ''"
      :initial="existingRecurrence"
      :on-save="saveRecurrence"
      @close="closeRecurrenceModal"
    />
  </div>
</template>

<style scoped>
.section-lead {
  margin: -4px 0 16px;
}

/* Паспорт рассылки — та же сетка фактов, что у мероприятия: четыре колонки на
   широком экране, две на телефоне. */
.facts {
  display: grid;
  gap: 18px 24px;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  margin: 0;
}
.fact {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
.fact dt {
  font-size: 11.5px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--muted);
}
.fact dd {
  margin: 0;
  color: var(--heading);
  line-height: 1.4;
  overflow-wrap: break-word;
}
.numeric {
  font-variant-numeric: tabular-nums;
}
@media (max-width: 900px) {
  .facts {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 14px 16px;
  }
}
@media (max-width: 360px) {
  .facts {
    grid-template-columns: minmax(0, 1fr);
  }
}

/* Иконка «отправляется» крутится, пока рассылка в работе. */
.notice-spin {
  animation: notice-spin 1.2s linear infinite;
}
@keyframes notice-spin {
  to { transform: rotate(360deg); }
}
@media (prefers-reduced-motion: reduce) {
  .notice-spin { animation: none; }
}

.test-hint {
  margin: -4px 0 0;
}
.test-result {
  margin-top: 12px;
}

/* Сводка плана доставки: подпись приглушённая, число — жирное, у статусов
   доставки цвет того же тона, что и бейджи в таблице ниже. */
.plan-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 14px;
}
.summary-chip {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  padding: 5px 12px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--surface-muted);
  color: var(--muted);
  font-size: 13px;
}
.summary-chip strong {
  color: var(--heading);
  font-variant-numeric: tabular-nums;
}
.summary-chip-sent {
  border-color: transparent;
  background: var(--success-soft);
}
.summary-chip-sent strong {
  color: var(--success);
}
.summary-chip-failed {
  border-color: transparent;
  background: var(--danger-soft);
}
.summary-chip-failed strong {
  color: var(--danger);
}

/* На странице три таблицы с разным содержимым. Фиксированная раскладка не даёт
   длинной ошибке или ФИО самовольно сжать ID, статус и дату до узких полос. */
.broadcast-data-table {
  table-layout: fixed;
}
.delivery-plan-table,
.delivery-history-table {
  min-width: 900px;
}
.response-table {
  min-width: 720px;
}

.plan-col-recipient { width: 20%; }
.plan-col-id { width: 12%; }
.plan-col-source { width: 16%; }
.plan-col-status { width: 14%; }
.plan-col-error { width: 26%; }
.delivery-plan-table-chat .plan-col-recipient { width: 24%; }
.delivery-plan-table-chat .plan-col-source { width: 20%; }
.delivery-plan-table-chat .plan-col-status { width: 16%; }
.delivery-plan-table-chat .plan-col-error { width: 40%; }

.history-col-recipient { width: 20%; }
.history-col-channel { width: 10%; }
.history-col-id { width: 13%; }
.history-col-status { width: 14%; }
.history-col-error { width: 25%; }
.history-col-sent { width: 18%; }
.delivery-history-table-chat .history-col-recipient { width: 24%; }
.delivery-history-table-chat .history-col-status { width: 16%; }
.delivery-history-table-chat .history-col-error { width: 38%; }
.delivery-history-table-chat .history-col-sent { width: 22%; }

.response-col-time { width: 22%; }
.response-col-button { width: 28%; }
.response-col-channel { width: 14%; }
.response-col-recipient { width: 36%; }

@media (max-width: 760px) {
  /* Глобальная мобильная таблица превращает строки в карточки; colgroup там не
     участвует в раскладке и не должен сохранять десктопную минимальную ширину. */
  .broadcast-data-table {
    min-width: 0;
    table-layout: auto;
  }
  .broadcast-data-table col {
    width: auto;
  }
}

/* Заголовок-переключатель у сворачиваемых секций. Кнопка, а не заголовок с
   иконкой: клик по всей строке — единственное разумное поведение, а роль кнопки
   даёт и фокус с клавиатуры, и Enter/Space без ручных обработчиков. */
.collapse-head {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  width: 100%;
  padding: 0;
  margin: 0 0 14px;
  background: none;
  border: none;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.count-pill {
  font-size: 0.78rem;
  font-weight: 700;
  color: var(--muted);
  background: var(--surface-muted);
  border-radius: 999px;
  padding: 3px 10px;
}
.collapse-toggle {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-left: auto;
  font-size: 0.85rem;
  font-weight: 700;
  color: var(--link-color);
}
.collapse-head:hover .collapse-toggle {
  text-decoration: underline;
}
.collapse-head:focus-visible {
  outline: none;
  box-shadow: var(--focus-ring-tight);
  border-radius: var(--radius-xs);
}

/* Шапка истории отправки: заголовок слева, компактный фильтр по каналам справа.
   Без ограничения ширины .select-menu (width: 100%) растягивался на всю строку. */
.log-head {
  margin-bottom: 14px;
}
/* Внутри шапки истории заголовок-переключатель делит строку с фильтром. */
.log-head .collapse-head {
  width: auto;
  flex: 1 1 auto;
  margin-bottom: 0;
}
.log-head .collapse-toggle {
  margin-left: 12px;
}
.log-channel-filter {
  flex: 0 0 auto;
  width: 180px;
  margin-left: auto;
}
@media (max-width: 760px) {
  /* На узких экранах .section-head раскладывается в колонку — фильтр во всю ширину. */
  .log-channel-filter {
    width: 100%;
    margin-left: 0;
  }
}

/* ФИО получателя, для которого ссылки нет (нет прав или человек не опознан):
   тот же вес, что у ссылки, но без цвета — чтобы не выглядело кликабельным. */
.recipient-name {
  font-weight: 700;
}

.row-source {
  display: block;
}

/* Неактивное состояние основного блока: поля рассылки как сведения, а не инпуты. */
.sent-view {
  display: grid;
  gap: 18px;
}
.sent-view-item {
  display: grid;
  gap: 6px;
}
.sent-view-survey {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin: 0;
  color: var(--heading);
  font-weight: 600;
}
.sent-view-title {
  margin: 0;
  font-size: 1.02rem;
  font-weight: 600;
  color: var(--heading);
}
.sent-view-content {
  margin: 0;
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface-muted);
  color: var(--text);
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
}
.sent-view-content :deep(h1) {
  font-size: 1.1rem;
  margin: 0 0 6px;
}
.sent-view-content :deep(a) {
  color: var(--accent);
}
.sent-view-content :deep(blockquote) {
  margin: 6px 0;
  padding-left: 10px;
  border-left: 3px solid var(--border-strong);
  color: var(--muted);
}
.sent-view-content :deep(code) {
  font-family: ui-monospace, "Cascadia Code", Consolas, monospace;
  font-size: 0.85em;
}
.sent-view-attach {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  width: fit-content;
  max-width: 100%;
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface);
  color: inherit;
  text-decoration: none;
  transition: border-color 0.15s ease;
}
a.sent-view-attach:hover {
  border-color: var(--accent);
}
.sent-view-attach-thumb {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 40px;
  height: 40px;
  flex-shrink: 0;
  border-radius: var(--radius-sm);
  background: var(--surface-muted);
  color: var(--muted);
  overflow: hidden;
}
.sent-view-attach-thumb img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.sent-view-attach-name {
  overflow: hidden;
  font-size: 0.9rem;
  font-weight: 600;
  color: var(--heading);
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sent-view-buttons {
  display: grid;
  gap: 8px;
}
.sent-view-button-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.sent-view-button {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 8px 14px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface-muted);
  color: var(--heading);
  font-size: 0.88rem;
  font-weight: 600;
}
.sent-view-button-reply {
  color: var(--muted);
}

/* Кнопки отзыва/редактирования отправленного сообщения — по правому краю. */
.action-row.sent-actions {
  justify-content: flex-end;
}

/* Панель действий рассылки, закреплённая внизу — как в конструкторе. */
.sticky-actions {
  position: sticky;
  /* Над нижней панелью телефона и полосой жестов; на компьютере отступ нулевой. */
  bottom: var(--chrome-bottom);
  z-index: 5;
  display: flex;
  justify-content: flex-end;
  gap: 12px;
  margin-top: 4px;
  padding: 14px 16px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  box-shadow: var(--card-shadow);
}
</style>
