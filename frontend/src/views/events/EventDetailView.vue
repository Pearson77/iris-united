<script setup lang="ts">
import { computed, onActivated, onDeactivated, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import {
  cancelEvent,
  confirmMemoParticipants,
  getDraftReportingPreview,
  confirmDraftReporting,
  type DraftReportingPreview,
  type ScanPreview,
  confirmRequisites,
  confirmReportingEvidence,
  deleteDocument,
  deleteEvent,
  exportParticipants,
  getEvent,
  getEventHistory,
  getReportingEvidence,
  prepareEventTemplates,
  submitOrderTemplate,
  holdEvent,
  previewExcelRoster,
  type ExcelRosterPreview,
  participantsTemplateUrl,
  recognizeDocument,
  removeParticipants,
  restoreEvent,
  resolveParticipant,
  reviewEvent,
  updateEvent,
  uploadDocument,
  type EventDetail,
  type EventDocument,
  type EventHistoryItem,
  type MemoParticipantRow,
  type OrderType,
  type ParticipantCandidate,
  type Recognition,
  type ReportingEvidenceConfirmation,
  type ReportingEvidenceSnapshot,
  type UploadResult,
} from '@/api/events'
import { HttpError } from '@/api/errors'
import { me } from '@/api/auth'
import { useCan } from '@/composables/useCan'
import { useConfirm } from '@/composables/useConfirm'
import { useToast } from '@/composables/useToast'
import PageHeader from '@/components/ui/PageHeader.vue'
import DatePicker from '@/components/ui/DatePicker.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import LoadingSpinner from '@/components/LoadingSpinner.vue'
import { triggerBase64Download } from '@/utils/downloads'
import EventStatusTag from './EventStatusTag.vue'
import ArtifactProgress from './ArtifactProgress.vue'
import ResponsibleLink from './ResponsibleLink.vue'
import OrderRequisitesDialog from './OrderRequisitesDialog.vue'
import MemoParticipantsDialog from './MemoParticipantsDialog.vue'
import EventStudentSelection from './EventStudentSelection.vue'
import DocumentaryEvidenceList from './DocumentaryEvidenceList.vue'
import ReportingEvidenceDialog from './ReportingEvidenceDialog.vue'
import EventParticipantGroupEditor from './EventParticipantGroupEditor.vue'
import ExcelRosterPreviewDialog from './ExcelRosterPreviewDialog.vue'
import EventReportingControls from './EventReportingControls.vue'
import EventNewsSubmission from './EventNewsSubmission.vue'
import { eventUploadError } from '@/api/eventNews'
const reportingSettingsBusy = ref(false)
const excelPreview = ref<ExcelRosterPreview | null>(null)
const excelDraftRevision = ref(0)
function excelConfirmed() { excelPreview.value = null; excelDraftRevision.value++; toast.success('Проверенный список сохранён в проект СЗ. Word обновляется автоматически.'); void loadHistory() }
import GroupEventSummaryPanel from '@/components/profile/GroupEventSummaryPanel.vue'
import { fetchEventWithGroupFallback, positiveGroupContext, type GroupEventSummary } from '@/api/eventActivity'
import { formatDate, formatDateTime, formatSize, plural, shortPersonName } from './eventFormat'
import './events.css'

const route = useRoute()
const router = useRouter()
const can = useCan()
const toast = useToast()
function participantGroupSaving(value: boolean) { if (value) busy.value = 'participant-group'; else if (busy.value === 'participant-group') busy.value = '' }
const { confirm } = useConfirm()

// Страница лежит под <KeepAlive>: один экземпляр обслуживает все мероприятия, так что
// id нельзя прочитать один раз при создании — он меняется вместе с адресом.
const eventId = ref(Number(route.params.id))
const event = ref<EventDetail | null>(null)
const groupSummary = ref<GroupEventSummary | null>(null)
let eventLoadRequest = 0
const loading = ref(true)
const error = ref('')
const busy = ref('')

// Кандидаты пересчитываются по общей базе при открытии карточки, поэтому
// неоднозначный результат можно разобрать и после перезагрузки страницы.
const candidates = ref<Record<string, ParticipantCandidate[]>>({})

const heldOn = ref('')
const newsUrl = ref('')
async function newsPublished(_url: string) {
  const id = eventId.value
  const draft = newsUrl.value
  const unsaved = !!event.value && draft !== event.value.news_url
  await load(true)
  if (id === eventId.value && unsaved) newsUrl.value = draft
}
const reviewComment = ref('')

// История действий из журнала. Грузится отдельно от карточки: журнал живёт в
// другом сервисе, и его молчание не должно мешать работать с мероприятием.
const historyItems = ref<EventHistoryItem[]>([])
const historyAvailable = ref(true)
const historyLoading = ref(false)
const historyExpanded = ref(false)
const HISTORY_PREVIEW = 6
const visibleHistory = computed(() =>
  historyExpanded.value ? historyItems.value : historyItems.value.slice(0, HISTORY_PREVIEW),
)

// Причина отмены вводится в диалоге приложения, а не в нативном
// window.prompt, который не оформить под тему.
const cancelDialog = reactive({ open: false, reason: '' })

// ИИ применяет проверенные данные автоматически. Диалоги нужны
// для ожидания загрузки и исключений, которые требуют уточнения.
const orderDialog = reactive({
  open: false,
  loading: false,
  documentId: 0,
  fileName: '',
  orderType: 'directive' as OrderType,
  recognition: null as Recognition | null,
  number: '',
  date: '' as string | null,
})
const memoDialog = reactive({
  open: false,
  loading: false,
  documentId: 0,
  fileName: '',
  recognition: null as Recognition | null,
})
const draftPreview = ref<DraftReportingPreview | null>(null)
const draftLoading = ref(false), draftError = ref('')
let draftRequest = 0
const memoScanPreview = ref<ScanPreview | null>(null)
const studentPicker = ref<HTMLElement | null>(null)
function fillParticipants() { studentPicker.value?.scrollIntoView({ behavior: 'smooth', block: 'start' }); studentPicker.value?.focus({ preventScroll: true }) }
const reportingDialog = reactive({ open: false, loading: false, documentId: 0, fileName: '', documentKind: '', snapshot: null as ReportingEvidenceSnapshot | null })
let reportingRequest = 0

// Вид распорядительного документа, пока ничего не загружено. Дальше он
// берётся из загруженного: проект бывает только у распоряжения.
const chosenOrderType = ref<OrderType>('directive')

const manageable = computed(() => can.canManageEvent(event.value))
const reviewable = computed(() => can.canReviewEvent(event.value))
const canConfirmReporting = computed(() => Boolean(event.value && (manageable.value || reviewable.value) &&
  event.value.review_status !== 'accepted' && event.value.status !== 'cancelled' && event.value.held_on &&
  event.value.participants_total > 0 && latest.value.order?.requisites_confirmed && latest.value.order.doc_number && latest.value.order.doc_date))
function reportingEligible(document: EventDocument) {
  return canConfirmReporting.value && ['other', 'memo'].includes(document.kind) && Boolean(document.file_id) &&
    document.recognition_status !== 'pending' &&
    (document.content_type?.split(';')[0]?.trim().toLowerCase() === 'application/pdf' || /\.pdf$/i.test(document.file_name)) &&
    !['queued', 'processing'].includes(document.documentary_evidence?.status ?? '')
}

/** Последняя загрузка каждого вида: полнота считается по ней, а не по числу строк. */
const latest = computed(() => {
  const map: Record<string, EventDocument> = {}
  for (const document of event.value?.documents ?? []) {
    if (!map[document.kind]) map[document.kind] = document
  }
  return map
})

const orderType = computed<OrderType>(() => {
  const order = latest.value.order
  if (order?.order_type) return order.order_type
  if (latest.value.order_draft) return 'directive'
  return chosenOrderType.value
})
/** Переключать вид можно, пока не загружено ни проекта, ни скана. */
const orderTypeLocked = computed(() => Boolean(latest.value.order || latest.value.order_draft))
const templatesPrepared = computed(() => ['directive', 'memo'].every(
  kind => !!latest.value[kind === 'directive' ? 'order' : 'memo'] ||
    (!!event.value?.templates?.[kind]?.file_id && (event.value?.templates?.[kind]?.version ?? 0) >= 2),
))
const memoDocuments = computed(() => event.value?.documents.filter(document => document.kind === 'memo') ?? [])
const participantSourceUploaded = computed(() => event.value?.documentary_roster_complete === true ||
  (event.value?.memo_coverage_complete === true && memoDocuments.value.length > 0 && memoDocuments.value.every(memoIsConfirmed)))
const memoDepartments = computed(() => event.value?.subdivisions?.length ? event.value.subdivisions
  : event.value?.subdivision_id ? [{ id: event.value.subdivision_id, name: event.value.subdivision_name, short_name: '' }] : [])
const memoReviewQueue = ref<number[]>([])
const memoBatch = reactive({ active: false, eventId: 0, completed: 0, total: 0, filename: '' })
function memoIsConfirmed(document: EventDocument) {
  return document.memo_confirmed ?? Boolean(document.confirmed_at)
}
function isCurrentEvent(id: number) {
  return eventId.value === id && route.name === 'event-detail'
}
function memoNeedsReview(document: EventDocument) {
  if (['queued','processing'].includes(document.documentary_evidence?.status ?? '')) return false
  return !memoIsConfirmed(document) && document.recognition?.auto_apply?.status !== 'pending_order'
}
function recognitionNotice(document: EventDocument) {
  if (document.documentary_evidence?.status === 'queued') return 'Документ в очереди распознавания ИИ.'
  if (document.documentary_evidence?.status === 'processing') return 'ИИ распознаёт все страницы документа. Карточка обновится автоматически.'
  const result = document.recognition?.auto_apply
  if (result?.status === 'pending_order') return 'СЗ сохранена. Участники добавятся автоматически после распознавания распоряжения или приказа.'
  if (result?.status === 'needs_review') return result.reasons.join(' ') || 'Нужны уточнения по скану.'
  return document.recognition?.error || 'Не удалось автоматически применить данные. Проверьте скан.'
}
function advanceMemoReview() {
  memoDialog.open = false
  while (memoReviewQueue.value.length) {
    const id = memoReviewQueue.value.shift()
    const document = memoDocuments.value.find(document => document.id === id)
    if (document && memoNeedsReview(document)) {
      openMemo(document, true)
      return
    }
  }
}
function templateUrl(kind: 'directive' | 'memo', edit = false) {
  return '/api/events/events/' + eventId.value + '/templates/' + kind + (edit ? '/edit' : '')
}
const templateOpening = ref(false)
async function openTemplate(kind: 'directive' | 'memo', edit = false) {
  if (templateOpening.value) return
  // Capture the event before awaiting: this view is reused by KeepAlive.
  const url = templateUrl(kind, edit)
  // Create the editor tab during the click, before any asynchronous request.
  const tab = edit ? window.open('about:blank', '_blank') : null
  if (edit && !tab) {
    toast.error('Разрешите открытие новой вкладки для редактирования документа.')
    return
  }
  if (tab) tab.opener = null
  templateOpening.value = true
  try {
    // Direct navigation bypasses the API client's 401 -> refresh -> retry.
    // This read uses that existing flow, including return-to-card on login.
    await me()
    if (tab) {
      if (!tab.closed) tab.location.replace(url)
    } else {
      const link = document.createElement('a')
      link.href = url
      link.download = ''
      document.body.appendChild(link)
      link.click()
      link.remove()
    }
  } catch (error) {
    if (tab && !tab.closed) tab.close()
    toast.error(error instanceof Error ? error.message : 'Не удалось открыть документ. Повторите попытку.')
  } finally {
    templateOpening.value = false
  }
}

function prepareDocuments() {
  return run('templates', () => prepareEventTemplates(eventId.value), 'Подготовка проектов запущена')
}
async function submitOrder() {
  if (busy.value) return
  const ok = await confirm({
    title: 'Отправить проект на подписание?',
    message: 'Сохраните изменения в облачном редакторе и закройте его. Система сохранит эту версию проекта и уведомит администратора в MAX.',
    confirmLabel: 'Отправить на подписание',
  })
  if (ok) await run('order-submit', () => submitOrderTemplate(eventId.value), 'Проект отправлен на подписание')
}

const history = computed(() =>
  (event.value?.documents ?? []).filter((document) => document.kind !== 'memo' && latest.value[document.kind]?.id !== document.id),
)

const newsChanged = computed(() => newsUrl.value.trim() !== (event.value?.news_url ?? ''))
const heldChanged = computed(() => heldOn.value !== (event.value?.held_on ?? ''))

const headerDescription = computed(() =>
  [event.value?.subdivisions?.map(d => d.short_name || d.name).join(', ') || event.value?.subdivision_name, event.value?.academic_year && `${event.value.academic_year} уч. год`]
    .filter(Boolean)
    .join(' · '),
)

/** Подписи справочников приходят строчными («обучающее») — в карточке это значение поля. */
function capitalize(value: string | null | undefined): string {
  const text = (value ?? '').trim()
  return text ? text[0].toUpperCase() + text.slice(1) : '—'
}

/** Облачные документы открываются во вкладке, файлы из хранилища скачиваются. */
function isExternal(document: EventDocument): boolean {
  return Boolean(document.cloud_url)
}

function apply(next: EventDetail, keepEdits = false) {
  const dirtyNews = keepEdits && newsUrl.value !== event.value?.news_url
  const dirtyHeld = keepEdits && heldOn.value !== (event.value?.held_on ?? '')
  if (next.participant_candidates !== undefined) candidates.value = next.participant_candidates
  event.value = next
  if (!dirtyNews) newsUrl.value = next.news_url
  if (!dirtyHeld) heldOn.value = next.held_on ?? ''
  // Выбор переживает обновление карточки, но только для тех, кто ещё в списке.
  const alive = new Set(next.participants.map((participant) => participant.id))
  selected.value = new Set([...selected.value].filter((id) => alive.has(id)))
  scheduleRecognitionPoll()
}

let recognitionTimer: ReturnType<typeof setTimeout> | undefined
let recognitionPollEvent = 0
let recognitionPollAttempts = 0
let recognitionViewActive = true
function stopRecognitionPoll() {
  if (recognitionTimer !== undefined) clearTimeout(recognitionTimer)
  recognitionTimer = undefined
}
function scheduleRecognitionPoll() {
  stopRecognitionPoll()
  const id = eventId.value
  if (recognitionPollEvent !== id) { recognitionPollEvent = id; recognitionPollAttempts = 0 }
  const templatesPending = !templatesPrepared.value && ['queued', 'processing', 'retrying'].includes(event.value?.template_preparation?.status ?? '')
  if (!recognitionViewActive || !isCurrentEvent(id) || (!templatesPending && (recognitionPollAttempts >= 120 ||
      !event.value?.documents.some(doc => ['queued','processing'].includes(doc.documentary_evidence?.status ?? ''))))) return
  recognitionTimer = setTimeout(async () => {
    recognitionTimer = undefined
    if (!recognitionViewActive || !isCurrentEvent(id)) return
    recognitionPollAttempts++
    if (!busy.value && !memoDialog.open && !orderDialog.open) {
      try {
        const next = await getEvent(id)
        if (recognitionViewActive && isCurrentEvent(id)) apply(next, true)
      } catch { /* A bounded later GET retries; paid recognition is never invoked here. */ }
    }
    scheduleRecognitionPoll()
  }, 3000)
}
onDeactivated(() => {
  recognitionViewActive = false
  stopRecognitionPoll()
  reportingDialog.open = false
  reportingDialog.snapshot = null
  reportingDialog.loading = false
  reportingRequest++
})
onBeforeUnmount(() => { recognitionViewActive = false; stopRecognitionPoll() })

// --- участники: сворачивание и выбор для удаления -------------------------

// Длинный список сворачивается до первых строк: иначе на мероприятии со
// двумя сотнями участников до приёмки и истории приходится долго листать.
const PARTICIPANTS_PREVIEW = 10
const participantsExpanded = ref(false)
const participantsInput = ref<HTMLInputElement | null>(null)
const selected = ref<Set<number>>(new Set())

const visibleParticipants = computed(() => {
  const all = event.value?.participants ?? []
  return participantsExpanded.value ? all : all.slice(0, PARTICIPANTS_PREVIEW)
})
const allSelected = computed(() => {
  const all = event.value?.participants ?? []
  return all.length > 0 && all.every((participant) => selected.value.has(participant.id))
})
const someSelected = computed(() => selected.value.size > 0 && !allSelected.value)

function toggleParticipant(id: number) {
  const next = new Set(selected.value)
  if (next.has(id)) next.delete(id)
  else next.add(id)
  selected.value = next
}

/** «Выбрать все» — весь список, включая свёрнутую часть: так и сказано в счётчике. */
function toggleAllParticipants() {
  selected.value = allSelected.value
    ? new Set()
    : new Set((event.value?.participants ?? []).map((participant) => participant.id))
}

async function deleteParticipants(ids: number[]) {
  if (!ids.length) return
  const names = (event.value?.participants ?? [])
    .filter((participant) => ids.includes(participant.id))
    .map((participant) => participant.full_name)
  const ok = await confirm({
    title: ids.length === 1 ? 'Удалить участника?' : `Удалить ${ids.length} ${plural(ids.length, 'участника', 'участников', 'участников')}?`,
    message:
      ids.length === 1
        ? `«${names[0]}» будет удалён из списка участников мероприятия.`
        : 'Выбранные строки будут удалены из списка участников мероприятия.',
    confirmLabel: 'Удалить',
    danger: true,
  })
  if (!ok) return
  await run(
    'participants-delete',
    () => removeParticipants(eventId.value, ids),
    ids.length === 1 ? 'Участник удалён' : `Удалено: ${ids.length}`,
  )
}

async function loadHistory() {
  const id = eventId.value
  historyLoading.value = true
  try {
    const response = await getEventHistory(id)
    if (id !== eventId.value) return
    historyItems.value = response.items
    historyAvailable.value = response.available
  } catch {
    if (id === eventId.value) historyAvailable.value = false
  } finally {
    if (id === eventId.value) historyLoading.value = false
  }
}

/** Тон точки на ленте: что случилось — видно, не читая подпись. */
function historyTone(action: string): string {
  if (action.endsWith('_delete') || action.endsWith('_remove') || action === 'event_cancel') return 'tone-danger'
  if (action === 'event_review' || action === 'event_hold') return 'tone-success'
  if (action.includes('document') || action.includes('participant') || action === 'event_news_update') {
    return 'tone-accent'
  }
  return ''
}

async function load(silent = false) {
  const id = eventId.value
  const token = ++eventLoadRequest
  const context = route.query.from_group
  const current = () => token === eventLoadRequest && id === eventId.value && context === route.query.from_group && route.name === 'event-detail'
  if (!silent) {
    loading.value = true
    error.value = ''
  }
  try {
    const result = await fetchEventWithGroupFallback(id, positiveGroupContext(context))
    // Ответ на уже неактуальный id (успели открыть другое мероприятие) выбрасываем.
    if (current()) {
      groupSummary.value = result.summary
      if (result.event) { apply(result.event); void loadHistory() }
      else event.value = null
    }
  } catch (err) {
    if (current() && !silent) {
      error.value = err instanceof HttpError ? err.message : 'Не удалось загрузить мероприятие'
    }
  } finally {
    if (current() && !silent) loading.value = false
  }
}

/** Всё, что относится к прошлому мероприятию, не должно просочиться в следующее. */
function reset() {
  stopRecognitionPoll()
  eventLoadRequest++
  groupSummary.value = null
  event.value = null
  candidates.value = {}
  reviewComment.value = ''
  reportingSettingsBusy.value = false
  newsUrl.value = ''
  heldOn.value = ''
  busy.value = ''
  error.value = ''
  cancelDialog.open = false
  orderDialog.open = false
  memoDialog.open = false
  reportingDialog.open = false
  reportingDialog.snapshot = null
  reportingDialog.loading = false
  reportingRequest++
  memoReviewQueue.value = []
  chosenOrderType.value = 'directive'
  historyItems.value = []
  historyAvailable.value = true
  historyExpanded.value = false
  participantsExpanded.value = false
  selected.value = new Set()
}

onMounted(() => void load())

// Уходя со страницы, маршрут перестаёт быть `event-detail`, а деактивированный
// экземпляр всё ещё слушает адрес — такие значения пропускаем.
watch(
  () => [route.name === 'event-detail' ? Number(route.params.id) : 0, route.query.from_group] as const,
  ([next, groupContext], previous) => {
    if (!next || (next === eventId.value && groupContext === previous?.[1])) return
    eventId.value = next
    reset()
    void load()
  },
)

// Возврат на то же мероприятие: показываем то, что есть, и тихо обновляем.
onActivated(() => {
  recognitionViewActive = true
  scheduleRecognitionPoll()
  if (event.value || groupSummary.value) void load(true)
})

async function run(key: string, action: () => Promise<EventDetail>, success: string) {
  busy.value = key
  try {
    apply(await action())
    toast.success(success)
    // Журнал пишется через очередь, поэтому новая запись появляется не сразу.
    window.setTimeout(() => void loadHistory(), 800)
  } catch (err) {
    // Сообщение бэкенда показываем как есть: там написано, что именно
    // произошло — например, что хранилище не ответило.
    toast.error(err instanceof HttpError ? err.message : 'Не удалось выполнить действие')
  } finally {
    busy.value = ''
  }
}

function hold() {
  if (!heldOn.value) {
    toast.error('Укажите дату проведения')
    return
  }
  return run('hold', () => holdEvent(eventId.value, heldOn.value), 'Дата проведения сохранена')
}

function saveNews() {
  return run('news', () => updateEvent(eventId.value, { news_url: newsUrl.value.trim() }), 'Ссылка сохранена')
}

/**
 * Галочка «Фундаментальная дисциплина» сохраняется сразу, без отдельной кнопки.
 * При ошибке возвращаем её в сохранённое состояние: `checked` привязан к карточке,
 * а та не изменилась — сама по себе галочка осталась бы переключённой.
 */
async function toggleFundamental(input: HTMLInputElement) {
  const next = input.checked
  await run(
    'fundamental',
    () => updateEvent(eventId.value, { is_fundamental: next }),
    next ? 'Отмечено как фундаментальная дисциплина' : 'Отметка «Фундаментальная дисциплина» снята',
  )
  input.checked = Boolean(event.value?.is_fundamental)
}

async function downloadParticipants() {
  busy.value = 'participants-export'
  try {
    triggerBase64Download(await exportParticipants(eventId.value))
  } catch (err) {
    toast.error(err instanceof HttpError ? err.message : 'Не удалось выгрузить участников в Excel')
  } finally {
    busy.value = ''
  }
}

watch(eventId, () => { excelPreview.value = null })
async function uploadParticipants(payload: Event) {
  const input = payload.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file || busy.value || !manageable.value) return
  const sizeIssue = eventUploadError([file])
  if (sizeIssue) { toast.error(sizeIssue); return }
  if (!/\.(xlsx|csv)$/i.test(file.name)) {
    toast.error('Выберите файл Excel (.xlsx) или CSV с колонками «ФИО» и «Группа»')
    return
  }
  const id = eventId.value
  busy.value = 'participants-import'
  try {
    const result = await previewExcelRoster(id, file)
    if (id !== eventId.value) return
    excelPreview.value = result
  } catch (err) {
    if (id === eventId.value) toast.error(err instanceof HttpError ? err.message : 'Не удалось загрузить список участников')
  } finally {
    if (id === eventId.value) busy.value = ''
  }
}

function cancel() {
  cancelDialog.reason = ''
  cancelDialog.open = true
}

async function submitCancel() {
  cancelDialog.open = false
  await run('cancel', () => cancelEvent(eventId.value, cancelDialog.reason.trim()), 'Мероприятие отменено')
}

function restore() {
  return run('restore', () => restoreEvent(eventId.value), 'Мероприятие возвращено в работу')
}

async function removeCancelledEvent() {
  const target = event.value
  if (!target || target.status !== 'cancelled' || !target.can_manage_plan || busy.value) return
  const id = target.id
  if (!(await confirm({
    title: 'Удалить мероприятие и папку?',
    message: `«${target.title}»: мероприятие, список участников и папка в облаке со всеми файлами будут удалены.`,
    confirmLabel: 'Удалить мероприятие и папку',
    danger: true,
  }))) return
  if (id !== eventId.value) return
  busy.value = 'delete-event'
  try {
    await deleteEvent(id)
    toast.success('Мероприятие и папка в облаке удалены')
    if (id === eventId.value) await router.replace({path:'/events',query:{year:target.academic_year}})
  } catch (err) {
    toast.error(err instanceof HttpError ? err.message : 'Не удалось удалить мероприятие и папку')
  } finally {
    busy.value = ''
  }
}

function accept() {
  if (reportingSettingsBusy.value || !reviewable.value) return
  return run('review', () => reviewEvent(eventId.value, true), 'Мероприятие принято')
}

function sendBack() {
  if (!reviewComment.value.trim()) {
    toast.error('Укажите, что именно нужно доработать')
    return
  }
  return run(
    'review',
    () => reviewEvent(eventId.value, false, reviewComment.value),
    'Мероприятие возвращено на доработку',
  )
}

const SCAN_ACCEPT = '.pdf,.jpg,.jpeg,.png'

/**
 * Загрузка скана с распознаванием. Окно открывается сразу и ждёт ответа:
 * загрузка вместе с нейросетью идёт до полутора минут, и без окна казалось бы,
 * что ничего не происходит.
 */
async function uploadScan(
  dialog: typeof orderDialog | typeof memoDialog,
  key: string,
  request: (file: File, eventId: number) => Promise<UploadResult>,
) {
  if (busy.value) return
  const id = eventId.value
  const type = orderType.value
  const file = await pickFile(SCAN_ACCEPT)
  if (!file) return
  const sizeIssue = eventUploadError([file])
  if (sizeIssue) { toast.error(sizeIssue); return }
  if (isCurrentEvent(id)) {
    Object.assign(dialog, { open: true, loading: true, documentId: 0, fileName: file.name, recognition: null })
    if ('number' in dialog) Object.assign(dialog, { number: '', date: '', orderType: type })
    busy.value = key
  }
  try {
    const result = await request(file, id)
    if (!isCurrentEvent(id)) {
      toast.success(`Скан сохранён в мероприятии №${id}.`)
      return
    }
    apply(result.event)
    const document = result.event.documents.find(item => item.id === result.document_id)
    const automatic = result.recognition?.auto_apply?.status
    Object.assign(dialog, { loading: false, documentId: result.document_id, recognition: result.recognition })
    if (automatic === 'applied' || automatic === 'preserved' || document?.requisites_confirmed) {
      dialog.open = false
      toast.success(automatic === 'preserved' ? 'Скан сохранён. Ранее сохранённые реквизиты оставлены без изменений.' : 'Скан сохранён. ИИ автоматически заполнил номер и дату.')
    }
    window.setTimeout(() => void loadHistory(), 800)
  } catch (err) {
    if (isCurrentEvent(id)) dialog.open = false
    toast.error(err instanceof HttpError ? err.message : 'Не удалось загрузить документ')
  } finally {
    if (isCurrentEvent(id)) busy.value = ''
  }
}

function uploadOrderScan() {
  const type = orderType.value
  return uploadScan(orderDialog, 'doc-order', (file, id) => uploadDocument(id, file, 'order', type))
}

async function uploadMemo() {
  if (busy.value || memoBatch.active) return
  const id = eventId.value
  const files = await pickMemoFiles()
  if (!files.length || busy.value || memoBatch.active) return
  const sizeIssue = eventUploadError(files)
  if (sizeIssue) { toast.error(sizeIssue); return }
  if (files.length > 16) {
    toast.error('За один раз можно выбрать до 16 сканов СЗ.')
    return
  }
  memoReviewQueue.value = []
  Object.assign(memoBatch, { active: true, eventId: id, completed: 0, total: files.length, filename: '' })
  if (isCurrentEvent(id)) busy.value = 'doc-memo'
  let failed = 0
  let saved = 0
  let applied = 0
  let pending = 0
  const review: number[] = []
  try {
    for (const file of files) {
      memoBatch.filename = file.name
      try {
        // Capture the destination once. Switching cards never discards the rest
        // of the chosen files and never applies the old response to a new card.
        const result = await uploadDocument(id, file, 'memo')
        saved++
        const document = result.event.documents.find(item => item.id === result.document_id)
        const status = result.recognition?.auto_apply?.status
        if (document && memoIsConfirmed(document)) applied++
        else if (status === 'pending_order' || ['queued','processing'].includes(document?.documentary_evidence?.status ?? '')) pending++
        else if (status !== 'applied' && status !== 'preserved') review.push(result.document_id)
        if (isCurrentEvent(id)) apply(result.event)
      } catch (error) {
        failed++
        toast.error(`${file.name}: ${error instanceof Error ? error.message : 'Не удалось загрузить скан'}`)
      } finally {
        memoBatch.completed++
      }
    }
  } finally {
    memoBatch.active = false
    if (isCurrentEvent(id) || busy.value === 'doc-memo') busy.value = ''
    if (isCurrentEvent(id)) {
      memoReviewQueue.value = review
      if (saved) toast.success(`Сохранено сканов: ${saved}. СЗ обработано автоматически: ${applied}.` +
        (pending ? ` Ожидают распоряжение: ${pending}.` : '') + (review.length ? ` Требуют уточнения: ${review.length}.` : ''))
      advanceMemoReview()
      // GET resolves all department employee names in one backend batch.
      void load(true)
      window.setTimeout(() => void loadHistory(), 800)
    } else if (saved) toast.success(`Сканы сохранены в мероприятии №${id}: ${saved}.`)
    if (failed) toast.error(`Не загружено файлов: ${failed}. Успешно загруженные сканы сохранены; повторите только неудачные.`)
  }
}

function pickMemoFiles(): Promise<File[]> {
  return new Promise(resolve => {
    const input = document.createElement('input')
    input.type = 'file'
    input.accept = SCAN_ACCEPT
    input.multiple = true
    input.onchange = () => resolve(Array.from(input.files ?? []))
    input.oncancel = () => resolve([])
    input.click()
  })
}

function openRequisites(document: EventDocument) {
  Object.assign(orderDialog, {
    open: true,
    loading: false,
    documentId: document.id,
    fileName: document.file_name,
    orderType: document.order_type || orderType.value,
    recognition: document.recognition,
    number: document.doc_number,
    date: document.doc_date ?? '',
  })
}

function openMemo(document: EventDocument, fromQueue = false) {
  if (!fromQueue) memoReviewQueue.value = []
  const request = ++draftRequest, id = eventId.value
  draftPreview.value = null; draftError.value = ''; draftLoading.value = true
  memoScanPreview.value = document.scan_preview ?? document.recognition?.scan_preview ?? null
  void getDraftReportingPreview(id, document.id).then(value => {
    if (request === draftRequest && eventId.value === id && memoDialog.open && memoDialog.documentId === document.id) draftPreview.value = value
  }).catch(() => {
    if (request === draftRequest && eventId.value === id && memoDialog.open && memoDialog.documentId === document.id) draftError.value = 'Сохранённый проект недоступен для подтверждения этого документа.'
  }).finally(() => { if (request === draftRequest) draftLoading.value = false })
  Object.assign(memoDialog, {
    open: true,
    loading: false,
    documentId: document.id,
    fileName: document.file_name,
    recognition: document.recognition,
  })
}

async function saveDraftParticipants() {
  const snapshot = draftPreview.value
  if (event.value?.review_status === 'accepted' || busy.value || !snapshot || !memoDialog.open || snapshot.event_id !== eventId.value || snapshot.document_id !== memoDialog.documentId) return
  const id = eventId.value, documentId = memoDialog.documentId
  busy.value = 'memo-participants'
  try {
    await confirmDraftReporting(id, documentId, {
      expected_selection_version: snapshot.expected_selection_version,
      expected_draft_fingerprint: snapshot.expected_draft_fingerprint,
      expected_document_sha256: snapshot.expected_document_sha256,
      coverage_subdivision_ids: snapshot.coverage_subdivision_ids,
      evidence_role: snapshot.evidence_role,
      confirm_document_supports_event: true, confirm_roster_is_actual: true,
    })
    if (!isCurrentEvent(id)) return
    await load(true)
    if (isCurrentEvent(id) && memoDialog.documentId === documentId) { advanceMemoReview(); toast.success('Сохранённый список участников и отчётный документ подтверждены'); void loadHistory() }
  } catch (cause) { if (isCurrentEvent(id)) toast.error(cause instanceof Error ? cause.message : 'Не удалось подтвердить список') }
  finally { if (isCurrentEvent(id)) busy.value = '' }
}

/** «Распознать ещё раз» — тот же файл из хранилища, без повторной загрузки. */
async function recognizeAgain(dialog: typeof orderDialog | typeof memoDialog) {
  if (dialog.loading || busy.value) return
  const id = eventId.value
  const documentId = dialog.documentId
  dialog.loading = true
  try {
    const result = await recognizeDocument(id, documentId)
    if (!isCurrentEvent(id) || dialog.documentId !== documentId) return
    apply(result.event)
    // Saved manual data and unsaved dialog corrections take precedence over a
    // fresh OCR suggestion. The backend also refuses to replace confirmed data.
    dialog.recognition = result.recognition
    const status = result.recognition?.auto_apply?.status
    if (status === 'applied' || status === 'preserved') {
      // This explicitly opened editor may contain unsaved corrections. Keep it
      // open; its own dirty guard retains them while showing the new outcome.
      toast.success(status === 'preserved' ? 'Ранее сохранённые данные оставлены без изменений.' : 'ИИ автоматически применил распознанные данные.')
    } else if (status === 'pending_order') {
      toast.success('СЗ сохранена. Участники добавятся автоматически после распознавания распоряжения или приказа.')
    }
  } catch (err) {
    if (isCurrentEvent(id) && dialog.documentId === documentId) toast.error(err instanceof HttpError ? err.message : 'Не удалось распознать документ')
  } finally {
    if (isCurrentEvent(id) && dialog.documentId === documentId) dialog.loading = false
  }
}

async function retryEvidence(documentId: number) {
  if (busy.value || !manageable.value) return
  const id = eventId.value
  busy.value = 'evidence-recognition'
  try {
    const result = await recognizeDocument(id, documentId)
    if (isCurrentEvent(id)) { apply(result.event); toast.success('Проверка ИИ поставлена в очередь') }
  } catch (err) {
    if (isCurrentEvent(id)) toast.error(err instanceof HttpError ? err.message : 'Не удалось запустить проверку ИИ')
  } finally { if (isCurrentEvent(id)) busy.value = '' }
}

function closeReportingEvidence() {
  if (busy.value === 'reporting-evidence') return
  reportingRequest++
  reportingDialog.open = false
  reportingDialog.snapshot = null
  reportingDialog.loading = false
}
async function openReportingEvidence(document: EventDocument) {
  if (busy.value || !reportingEligible(document)) return
  const id = eventId.value
  const request = ++reportingRequest
  Object.assign(reportingDialog, { open: true, loading: true, documentId: document.id,
    fileName: document.file_name, documentKind: document.kind, snapshot: null })
  const current = () => isCurrentEvent(id) && reportingDialog.open && reportingDialog.documentId === document.id && reportingRequest === request
  try {
    const snapshot = await getReportingEvidence(id, document.id)
    if (!current()) return
    if (snapshot.event_id !== id || snapshot.document_id !== document.id) throw new Error('Получены данные другого документа. Откройте подтверждение заново.')
    reportingDialog.snapshot = snapshot
  } catch (err) {
    if (current()) { toast.error(err instanceof HttpError || err instanceof Error ? err.message : 'Не удалось проверить отчётный документ'); closeReportingEvidence() }
  } finally { if (current()) reportingDialog.loading = false }
}
function openReportingEvidenceById(documentId: number) {
  const document = event.value?.documents.find(item => item.id === documentId)
  if (document) void openReportingEvidence(document)
}
async function saveReportingEvidence(body: ReportingEvidenceConfirmation) {
  const snapshot = reportingDialog.snapshot
  if (busy.value || !snapshot || !canConfirmReporting.value || !reportingDialog.open) return
  const id = eventId.value
  const documentId = reportingDialog.documentId
  const request = reportingRequest
  busy.value = 'reporting-evidence'
  try {
    const result = await confirmReportingEvidence(id, documentId, snapshot, body)
    if (!isCurrentEvent(id) || reportingRequest !== request || reportingDialog.documentId !== documentId) return
    apply(result.event, true)
    reportingDialog.open = false
    reportingDialog.snapshot = null
    toast.success('Отчётный документ и актуальный список участников подтверждены')
    void loadHistory()
  } catch (err) {
    if (isCurrentEvent(id) && reportingRequest === request) {
      toast.error(err instanceof HttpError ? err.message : 'Не удалось подтвердить отчётный документ. Откройте проверку заново.')
      reportingDialog.open = false
      reportingDialog.snapshot = null
      void load(true)
    }
  } finally { if (eventId.value === id && busy.value === 'reporting-evidence') busy.value = '' }
}

async function saveRequisites(body: { doc_number: string; doc_date: string; doc_title: string; order_type: OrderType }) {
  const id = eventId.value
  const documentId = orderDialog.documentId
  busy.value = 'requisites'
  try {
    const next = await confirmRequisites(id, documentId, body)
    if (!isCurrentEvent(id) || orderDialog.documentId !== documentId) return
    apply(next)
    orderDialog.open = false
    toast.success('Номер и дата сохранены')
    window.setTimeout(() => void loadHistory(), 800)
  } catch (err) {
    if (isCurrentEvent(id)) toast.error(err instanceof HttpError ? err.message : 'Не удалось сохранить реквизиты')
  } finally {
    if (isCurrentEvent(id)) busy.value = ''
  }
}

async function saveMemoParticipants(
  rows: MemoParticipantRow[],
  _leftover: Record<string, ParticipantCandidate[]>,
  heldOnFromMemo: string | null,
  subdivisionIds: number[],
) {
  const targetEventId = eventId.value
  const targetDocumentId = memoDialog.documentId
  const wasHeld = Boolean(event.value?.held_on)
  busy.value = 'memo-participants'
  try {
    const next = await confirmMemoParticipants(targetEventId, targetDocumentId, rows, heldOnFromMemo, subdivisionIds)
    if (eventId.value !== targetEventId || route.name !== 'event-detail') return
    apply(next)
    candidates.value = next.participant_candidates ?? {}
    memoDialog.open = false
    const heldNow = !wasHeld && next.held_on
    toast.success(
      `Список сохранён: ${next.participants_total} ${plural(next.participants_total, 'участник', 'участника', 'участников')}, ` +
        `сопоставлено ${next.participants_resolved}` +
        (heldNow ? `. Мероприятие отмечено проведённым ${formatDate(next.held_on)}` : ''),
    )
    advanceMemoReview()
    window.setTimeout(() => void loadHistory(), 800)
  } catch (err) {
    if (eventId.value === targetEventId && route.name === 'event-detail') toast.error(err instanceof HttpError ? err.message : 'Не удалось сохранить список участников')
  } finally {
    if (eventId.value === targetEventId || busy.value === 'memo-participants') busy.value = ''
  }
}

async function removeDocument(documentId: number, title: string) {
  const ok = await confirm({
    title: 'Удалить документ?',
    message: `«${title}» будет удалён из мероприятия вместе с файлом.`,
    confirmLabel: 'Удалить',
    danger: true,
  })
  if (!ok) return
  await run('doc-delete', () => deleteDocument(eventId.value, documentId), 'Документ удалён')
}

async function choose(participantId: number, candidate: ParticipantCandidate) {
  busy.value = `participant-${participantId}`
  try {
    await resolveParticipant(eventId.value, participantId, {
      profile_id: candidate.profile_id,
      full_name: candidate.full_name,
      study_group_id: candidate.study_group_id,
      study_group_title: candidate.study_group_title,
    })
    apply(await getEvent(eventId.value))
    toast.success('Участник сопоставлен')
  } catch (err) {
    toast.error(err instanceof HttpError ? err.message : 'Не удалось сопоставить участника')
  } finally {
    busy.value = ''
  }
}

/** Диалог выбора файла без скрытого input в шаблоне. */
function pickFile(accept: string): Promise<File | null> {
  return new Promise((resolve) => {
    const input = document.createElement('input')
    input.type = 'file'
    input.accept = accept
    input.onchange = () => resolve(input.files?.[0] ?? null)
    input.oncancel = () => resolve(null)
    input.click()
  })
}
</script>

<template>
  <ExcelRosterPreviewDialog :event-id="eventId" :preview="excelPreview" :departments="memoDepartments" @close="excelPreview = null" @saved="excelConfirmed" />
  <div class="page">
    <LoadingSpinner v-if="loading" />
    <ErrorBanner v-else-if="error" :message="error" @retry="load" />
    <GroupEventSummaryPanel v-else-if="groupSummary" :summary="groupSummary" />

    <template v-else-if="event">
      <PageHeader :title="event.title" :description="headerDescription">
        <template #title-tag>
          <EventStatusTag :event="event" />
        </template>
        <template #actions>
          <a
            v-if="event.cloud_folder_url"
            class="btn btn-secondary"
            :href="event.cloud_folder_url"
            target="_blank"
            rel="noopener"
          >
            <Icon name="link" :size="16" /> Папка в облаке
          </a>
          <button
            v-if="event.can_manage_plan && event.status === 'cancelled'"
            type="button"
            class="btn btn-danger"
            :disabled="Boolean(busy)"
            @click="removeCancelledEvent"
          >
            <Icon name="trash" :size="16" /> {{ busy === 'delete-event' ? 'Удаление…' : 'Удалить мероприятие' }}
          </button>
          <button
            v-if="manageable && event.status !== 'cancelled'"
            class="btn btn-secondary"
            :disabled="busy === 'cancel'"
            @click="cancel"
          >
            Отменить мероприятие
          </button>
          <button
            v-if="manageable && event.status === 'cancelled'"
            class="btn btn-secondary"
            :disabled="Boolean(busy)"
            @click="restore"
          >
            <Icon name="refresh" :size="16" /> Вернуть в работу
          </button>
        </template>
      </PageHeader>

      <div class="ev-stack">
        <div v-if="event.status === 'cancelled'" class="ev-notice ev-notice-danger">
          <span>
            <strong>Мероприятие отменено.</strong>
            {{ event.cancel_reason || 'Причина не указана.' }}
          </span>
        </div>

        <div v-if="event.review_status === 'rework'" class="ev-notice ev-notice-warning">
          <span>
            <strong>Возвращено на доработку.</strong> {{ event.review_comment }}
            <span class="ev-notice-meta">— {{ shortPersonName(event.reviewed_by_name) }}, {{ formatDate(event.reviewed_at) }}</span>
          </span>
        </div>

        <div v-if="event.review_status === 'accepted'" class="ev-notice ev-notice-success">
          <Icon name="check" :size="18" />
          <span>Принято дирекцией {{ formatDate(event.reviewed_at) }} — {{ shortPersonName(event.reviewed_by_name) }}.</span>
        </div>

        <!-- Паспорт мероприятия: плановые поля -->
        <section class="ev-card">
          <dl class="facts">
            <div class="fact">
              <dt>Ответственный</dt>
              <dd><ResponsibleLink :name="event.responsible_name" :profile-id="event.responsible_profile_id" /></dd>
            </div>
            <div v-if="event.accompanying_staff?.length" class="fact">
              <dt>Сопровождающие</dt>
              <dd class="companion-list">
                <div v-for="(person, index) in event.accompanying_staff" :key="`${person.profile_id ?? 'unknown'}-${person.subdivision_id ?? index}`" class="companion-entry">
                  <ResponsibleLink :name="person.full_name" :profile-id="person.profile_id" />
                  <span v-if="person.needs_review" class="requisites-missing">Требуется проверка</span>
                  <span v-if="person.position || person.subdivision_name" class="companion-caption">{{ [person.position, person.subdivision_name].filter(Boolean).join(' · ') }}</span>
                </div>
              </dd>
            </div>
            <div class="fact"><dt>Направленность</dt><dd>{{ capitalize(event.direction_title) }}</dd></div>
            <div class="fact"><dt>Уровень</dt><dd>{{ capitalize(event.level_title) }}</dd></div>
            <div class="fact"><dt>Срок по плану</dt><dd>{{ event.period_text || '—' }}</dd></div>
            <div v-if="event.actual_dates_text" class="fact"><dt>Фактические даты</dt><dd>{{ event.actual_dates_text }}</dd></div>
            <div class="fact"><dt>{{ event.held_on ? 'Участников' : 'Плановая численность' }}</dt><dd>{{ event.held_on ? `${event.participants_total} чел.` : event.target_headcount ? `${event.target_headcount} чел.` : '—' }}</dd></div>
            <div class="fact"><dt>Место проведения</dt><dd>{{ event.venue || '—' }}</dd></div>
            <div class="fact"><dt>Индустриальный партнёр</dt><dd>{{ event.industrial_partner || '—' }}</dd></div>
            <div class="fact">
              <dt id="event-fundamental-label">Фундаментальная дисциплина</dt>
              <dd>
                <label class="fact-check" :class="{ 'fact-check-readonly': !manageable }">
                  <input
                    type="checkbox"
                    :checked="event.is_fundamental"
                    :disabled="!manageable || busy === 'fundamental'"
                    aria-labelledby="event-fundamental-label"
                    @change="toggleFundamental($event.target as HTMLInputElement)"
                  />
                  <span>{{ event.is_fundamental ? 'Да' : 'Нет' }}</span>
                </label>
              </dd>
            </div>
          </dl>
        </section>

        <!-- Проведение -->
        <section class="ev-card">
          <header class="ev-card-head">
            <h2 class="ev-card-title">
              <span class="ev-card-title-icon"><Icon name="calendar" :size="16" /></span>
              Проведение
            </h2>
            <span v-if="event.held_on" class="badge-pass">Проведено {{ event.actual_dates_text || formatDate(event.held_on) }}</span>
            <span v-else class="badge-inactive">Не проведено</span>
          </header>

          <div class="inline-form">
            <label class="ev-field date-field">
              <span class="ev-field-label">Фактическая дата</span>
              <DatePicker v-model="heldOn" aria-label="Фактическая дата" :disabled="!manageable" />
            </label>
            <button
              v-if="manageable"
              class="btn btn-primary"
              :disabled="busy === 'hold' || !heldOn || !heldChanged"
              @click="hold"
            >
              {{ event.held_on ? 'Сохранить дату' : 'Отметить проведённым' }}
            </button>
          </div>

          <p v-if="!event.held_on" class="ev-hint">
            Пока дата не указана, мероприятие считается запланированным и не попадает в отчёты об участии.
          </p>
        </section>

        <!-- Документы -->
        <section class="ev-card">
          <header class="ev-card-head">
            <h2 class="ev-card-title">
              <span class="ev-card-title-icon"><Icon name="file" :size="16" /></span>
              Документы
            </h2>
            <ArtifactProgress :event="event" />
          </header>

          <div class="document-examples" aria-label="Примеры оформления документов">
            <a class="btn btn-secondary btn-sm" href="/examples/events/directive-example.docx?v=20261021-forum" download="Распоряжение_ИРИП_ПРИМЕР.docx">
              <Icon name="download" :size="14" /> Пример проекта распоряжения
            </a>
            <a class="btn btn-secondary btn-sm" href="/examples/events/memo-example.docx?v=20261021-forum" download="СЗ_ИРИП_ПРИМЕР.docx">
              <Icon name="download" :size="14" /> Пример служебной записки
            </a>
            <a class="btn btn-secondary btn-sm" href="https://www.mirea.ru/news/studenty-iptip-rtu-mirea-oznakomilis-s-rabotoy-ao-npo-orion-sostoyalas-ekskursiya-na-proizvodstvenny/" target="_blank" rel="noopener noreferrer">
              Пример новости
            </a>
          </div>

          <div v-if="manageable && event.status === 'planned' && !templatesPrepared" class="ev-notice" role="status">
            <template v-if="['failed', 'error'].includes(event.template_preparation?.status || '')">
              <p>{{ event.template_preparation?.error || 'Не удалось подготовить проекты документов.' }}</p>
              <button class="btn btn-secondary btn-sm" :disabled="!!busy" @click="prepareDocuments">Повторить подготовку</button>
            </template>
            <p v-else>Проекты документов готовятся автоматически. Можно продолжать заполнять карточку; ссылки появятся после подготовки.</p>
          </div>
          <p class="doc-meta">Сначала заполните проект распоряжения в облаке и отправьте на подписание. Администратор загрузит подписанный скан — ИИ автоматически внесёт номер и дату. Затем заполните СЗ, скачайте её, подпишите у заведующего кафедрой и загрузите скан с приложением студентов. Участники добавятся автоматически; уточнение потребуется только для неоднозначных данных.</p>

          <p class="doc-meta">Размер каждого загружаемого документа — не более 40 МиБ.</p>
          <ul class="docs">
            <!-- Этап 1: распорядительный документ -->
            <li class="doc" :class="{ 'doc-ok': event.order_stage === 'done' }">
              <span class="doc-state" aria-hidden="true">
                <Icon :name="event.order_stage === 'done' ? 'check' : 'file'" :size="16" />
              </span>
              <div class="doc-text">
                <span class="doc-title">Распорядительный документ</span>
                <div
                  v-if="manageable && !orderTypeLocked"
                  class="segment-tabs order-type"
                  role="radiogroup"
                  aria-label="Вид распорядительного документа"
                >
                  <button
                    type="button"
                    role="radio"
                    class="segment-tab"
                    :class="{ 'segment-tab-active': orderType === 'directive' }"
                    :aria-checked="orderType === 'directive'"
                    @click="chosenOrderType = 'directive'"
                  >
                    Распоряжение
                  </button>
                  <button
                    type="button"
                    role="radio"
                    class="segment-tab"
                    :class="{ 'segment-tab-active': orderType === 'decree' }"
                    :aria-checked="orderType === 'decree'"
                    @click="chosenOrderType = 'decree'"
                  >
                    Приказ
                  </button>
                </div>
                <span v-else class="doc-meta">{{ orderType === 'decree' ? 'Приказ' : 'Распоряжение' }}</span>

                <ol class="doc-steps">
                  <!-- Проект в Word: только у распоряжения -->
                  <li v-if="orderType === 'directive' && !latest.order" class="doc-step" :class="{ 'step-ok': latest.order_draft }">
                    <div class="step-text">
                      <span class="step-title">Проект распоряжения (Word)</span>
                      <span class="doc-meta">Проект предзаполнен данными мероприятия. Откройте его в облаке, заполните курсы и проверьте текст. Сохраните изменения и закройте редактор перед отправкой.</span>
                      <span v-if="event.templates?.directive?.submitted_at" class="requisites-line">
                        Отправлено на подписание {{ formatDateTime(event.templates.directive.submitted_at) }}
                        · {{ event.templates.directive.submitted_by }}
                      </span>
                      <a v-if="latest.order_draft" class="doc-file" :href="latest.order_draft.url" target="_blank" rel="noopener">
                        <Icon name="download" :size="14" /> Версия, отправленная на подписание
                      </a>
                    </div>
                    <div v-if="manageable && event.templates?.directive?.file_id" class="doc-actions">
                      <button class="btn btn-secondary btn-sm" type="button" :disabled="templateOpening" @click="openTemplate('directive', true)">
                        <Icon name="edit" :size="14" /> Заполнить распоряжение
                      </button>
                      <button v-if="!latest.order" class="btn btn-primary btn-sm" :disabled="!!busy" @click="submitOrder">
                        {{ busy === 'order-submit' ? 'Отправляем…' : latest.order_draft ? 'Отправить изменения на подписание' : 'Отправить на подписание' }}
                      </button>
                    </div>
                  </li>

                  <!-- Подписанный и зарегистрированный скан -->
                  <li class="doc-step" :class="{ 'step-ok': event.order_stage === 'done' }">
                    <div class="step-text">
                      <span class="step-title">
                        {{ orderType === 'decree' ? 'Скан приказа' : 'Подписанное распоряжение (скан)' }}
                      </span>
                      <template v-if="latest.order">
                        <a
                          class="doc-file"
                          :href="latest.order.url"
                          :target="isExternal(latest.order) ? '_blank' : undefined"
                          :rel="isExternal(latest.order) ? 'noopener' : undefined"
                          :title="`Скачать «${latest.order.file_name}»`"
                        >
                          <Icon name="download" :size="14" />
                          <span>{{ latest.order.file_name }}</span>
                        </a>
                        <span v-if="latest.order.requisites_confirmed" class="requisites-line">
                          № {{ latest.order.doc_number }} от {{ formatDate(latest.order.doc_date) }}
                        </span>
                        <span v-else class="requisites-missing">
                          <Icon name="alert" :size="13" /> {{ recognitionNotice(latest.order) }}
                        </span>
                        <span class="doc-meta">
                          {{ [formatSize(latest.order.size_bytes), shortPersonName(latest.order.uploaded_by_name), formatDate(latest.order.uploaded_at)].filter(Boolean).join(' · ') }}
                        </span>
                      </template>
                      <span v-else-if="orderType === 'directive' && !latest.order_draft" class="doc-meta">
                        Администратор загружает подписанный скан. ИИ распознаёт номер и дату, сохраняет их и добавляет в проект СЗ. При неоднозначных данных появится запрос на уточнение.
                      </span>
                      <span v-else class="doc-meta">PDF или фото; ИИ автоматически прочитает и сохранит номер и дату</span>
                    </div>
                    <div v-if="manageable" class="doc-actions">
                      <button
                        v-if="latest.order"
                        class="btn btn-sm"
                        :class="latest.order.requisites_confirmed ? 'btn-ghost' : 'btn-primary'"
                        @click="openRequisites(latest.order)"
                      >
                        <Icon name="edit" :size="14" /> {{ latest.order.requisites_confirmed ? 'Номер и дата' : 'Указать номер и дату' }}
                      </button>
                      <button
                        v-if="latest.order"
                        class="btn btn-ghost btn-sm doc-remove"
                        :disabled="busy === 'doc-delete'"
                        @click="removeDocument(latest.order.id, latest.order.order_type_title || 'Распорядительный документ')"
                      >
                        Удалить
                      </button>
                      <button
                        class="btn btn-sm"
                        :class="latest.order || (orderType === 'directive' && !latest.order_draft) ? 'btn-secondary' : 'btn-primary'"
                        :disabled="busy === 'doc-order'"
                        @click="uploadOrderScan"
                      >
                        <Icon name="upload" :size="14" />
                        {{ busy === 'doc-order' ? 'Загрузка…' : latest.order ? 'Заменить' : 'Загрузить скан' }}
                      </button>
                    </div>
                  </li>
                </ol>
              </div>
            </li>

            <!-- Этап 2: служебные записки кафедр -->
            <li class="doc" :class="{ 'doc-ok': memoDocuments.length && memoDocuments.every(memoIsConfirmed) && event.memo_coverage_complete !== false }">
              <span class="doc-state" aria-hidden="true"><Icon name="file" :size="16" /></span>
              <div class="doc-text">
                <span class="doc-title">Служебные записки</span>
                <span v-if="event.templates?.memo?.file_id" class="doc-meta">В Word для каждой кафедры идут своя СЗ и приложение. Заполните, скачайте, подпишите и загрузите сканы. Можно выбрать несколько PDF одновременно.</span>
                <span v-if="!latest.order?.requisites_confirmed" class="doc-meta">Пока номер и дата распоряжения не подтверждены, эти реквизиты в СЗ не указываются.</span>
                <span v-else-if="event.templates?.memo?.requisites_status === 'pending'" class="requisites-missing">
                  {{ event.templates.memo.requisites_error || 'Реквизиты распоряжения обновляются в проектах СЗ.' }}
                  <button class="btn btn-ghost btn-sm" @click="load(true)">Проверить обновление</button>
                </span>
                <span v-else-if="event.templates?.memo?.file_id" class="doc-meta">В проекты автоматически добавляются подтверждённые номер и дата распоряжения.</span>
                <span v-if="memoDocuments.length && event.memo_coverage_complete === false" class="doc-meta">Загрузите СЗ от всех кафедр. ИИ добавит участников автоматически; уточнение понадобится только при неоднозначных данных. До завершения общий Word остаётся доступным.</span>
                <div v-for="document in memoDocuments" :key="document.id" class="memo-scan-entry">
                  <a class="doc-file" :href="document.url" :target="isExternal(document) ? '_blank' : undefined" :rel="isExternal(document) ? 'noopener' : undefined">
                    <Icon name="download" :size="14" /><span>{{ document.file_name }}</span>
                  </a>
                  <span class="doc-meta">{{ [formatSize(document.size_bytes), shortPersonName(document.uploaded_by_name), formatDate(document.uploaded_at)].filter(Boolean).join(' · ') }}</span>
                  <span v-if="!memoIsConfirmed(document)" class="requisites-missing">{{ recognitionNotice(document) }}</span>
                  <span v-else class="doc-meta">{{ document.recognition?.participants_source === 'manual' ? 'Участники подтверждены вручную.' : document.recognition?.participants_source === 'draft' ? 'Подтверждён список из сохранённого проекта СЗ.' : 'Участники из этой СЗ сохранены.' }}</span>
                  <span v-if="document.reporting_evidence?.status === 'confirmed'" class="doc-meta">Отчётный документ и список из {{ document.reporting_evidence.participants }} участников подтверждены вручную.</span>
                  <span v-else-if="document.reporting_evidence?.status === 'stale'" class="requisites-missing">Данные изменились после ручного подтверждения. Проверьте документ и список повторно.</span>
                  <div v-if="document.recognition?.companions?.length" class="doc-meta">
                    Сопровождающие по скану:
                    <span v-for="(person, index) in document.recognition.companions" :key="index">{{ index ? '; ' : '' }}{{ [person.full_name, person.position, person.department].filter(Boolean).join(', ') }}</span>
                  </div>
                  <span v-if="document.recognition?.accompanying_auto_apply?.status === 'needs_review'" class="requisites-missing">{{ document.recognition.accompanying_auto_apply.reasons.join(' ') }}</span>
                  <div v-if="manageable" class="memo-scan-actions">
                    <button class="btn btn-ghost btn-sm" :disabled="!!busy" @click="openMemo(document)"><Icon name="users" :size="14" /> {{ memoIsConfirmed(document) ? 'Посмотреть участников' : document.recognition?.auto_apply?.status === 'pending_order' ? 'Посмотреть распознавание' : 'Уточнить участников' }}</button>
                    <button class="btn btn-ghost btn-sm doc-remove" :disabled="!!busy" @click="removeDocument(document.id, document.file_name)">Удалить скан</button>
                  </div>
                </div>
                <p v-if="memoBatch.active && memoBatch.eventId === eventId" class="doc-meta" role="status" aria-live="polite">ИИ обрабатывает {{ memoBatch.filename }}. Завершено {{ memoBatch.completed }} из {{ memoBatch.total }}. Выбранные сканы продолжат сохраняться в это мероприятие при переходе на другую карточку.</p>
                <span v-if="memoDocuments.length && !event.templates?.memo?.file_id" class="doc-meta">Подписанные сканы сохранены в папке мероприятия. Word-проект удаляется автоматически после завершения сбора СЗ.</span>
              </div>
              <div v-if="manageable" class="doc-actions">
                <button v-if="!participantSourceUploaded" class="btn btn-secondary btn-sm" :disabled="!!busy" @click="fillParticipants">Заполнить участников</button>
                <template v-if="event.templates?.memo?.file_id">
                  <button class="btn btn-secondary btn-sm" type="button" :disabled="templateOpening || !!busy" @click="openTemplate('memo', true)"><Icon name="edit" :size="14" /> Заполнить СЗ</button>
                  <button class="btn btn-secondary btn-sm" type="button" :disabled="templateOpening || !!busy" @click="openTemplate('memo')"><Icon name="download" :size="14" /> Скачать СЗ для подписи</button>
                </template>
                <button class="btn btn-primary btn-sm" :disabled="!!busy || memoBatch.active" @click="uploadMemo"><Icon name="upload" :size="14" /> {{ memoBatch.active ? 'Загрузка и распознавание…' : memoDocuments.length ? 'Добавить сканы СЗ' : 'Загрузить сканы СЗ' }}</button>
              </div>
            </li>

            <DocumentaryEvidenceList :documents="event.documents" :can-manage="manageable" :can-confirm="canConfirmReporting" :participant-count="event.participants_total" :busy="!!busy || reportingDialog.loading" @retry="retryEvidence" @confirm-report="openReportingEvidenceById" />


          </ul>



          <details v-if="history.length" class="history">
            <summary>Предыдущие версии · {{ history.length }}</summary>
            <ul>
              <li v-for="document in history" :key="document.id">
                <span class="ev-muted">{{ document.kind_title }}:</span>
                <a
                  :href="document.url"
                  :target="isExternal(document) ? '_blank' : undefined"
                  :rel="isExternal(document) ? 'noopener' : undefined"
                >{{ document.file_name }}</a>
                <span class="doc-meta">{{ formatDate(document.uploaded_at) }}, {{ shortPersonName(document.uploaded_by_name) }}</span>
              </li>
            </ul>
          </details>
        </section>

        <!-- Участники -->
        <section class="ev-card">
          <header class="ev-card-head">
            <h2 class="ev-card-title">
              <span class="ev-card-title-icon"><Icon name="users" :size="16" /></span>
              Участники
            </h2>
            <div class="ev-card-meta">
              <span v-if="event.participants_total">
                {{ event.participants_resolved }} из {{ event.participants_total }} сопоставлено
              </span>
              <template v-if="manageable">
                <a :href="participantsTemplateUrl(eventId)" class="btn btn-ghost btn-sm">Шаблон Excel</a>
                <button type="button" class="btn btn-secondary btn-sm" :disabled="!!busy" @click="participantsInput?.click()">
                  <Icon name="upload" :size="14" />
                  {{ busy === 'participants-import' ? 'Загрузка…' : 'Загрузить из Excel' }}
                </button>
                <input ref="participantsInput" hidden type="file" accept=".xlsx,.csv" :disabled="!!busy" @change="uploadParticipants" />
              </template>
              <button
                v-if="event.participants.length"
                class="btn btn-ghost btn-sm"
                :disabled="busy === 'participants-export'"
                title="Выгрузить список участников в Excel"
                @click="downloadParticipants"
              >
                <Icon name="download" :size="14" /> {{ busy === 'participants-export' ? 'Выгрузка…' : 'Excel' }}
              </button>
            </div>
          </header>

          <div v-if="manageable && !participantSourceUploaded" id="event-student-picker" ref="studentPicker" tabindex="-1">
          <EventStudentSelection :key="`${eventId}:${excelDraftRevision}`" :event-id="eventId" :departments="memoDepartments" :disabled="!!busy" :revision="event.documents.map(document => `${document.id}:${document.confirmed_at}:${document.recognition_status}`).join('|')" />
          </div>
          <h3 v-if="event.participants.length">Участники мероприятия</h3>

          <div v-if="manageable && selected.size" class="bulk-bar" role="status">
            <span>
              Выбрано: <strong>{{ selected.size }}</strong>
              <span class="ev-muted">из {{ event.participants.length }}</span>
            </span>
            <div class="bulk-actions">
              <button class="btn btn-ghost btn-sm" @click="selected = new Set()">Снять выбор</button>
              <button
                class="btn btn-danger btn-sm"
                :disabled="busy === 'participants-delete'"
                @click="deleteParticipants([...selected])"
              >
                <Icon name="trash" :size="14" /> Удалить выбранных
              </button>
            </div>
          </div>

          <div v-if="event.participants.length" class="ev-table-wrap">
            <table class="ev-table participants">
              <thead>
                <tr>
                  <th v-if="manageable" class="check-cell">
                    <input
                      type="checkbox"
                      :checked="allSelected"
                      :indeterminate="someSelected"
                      aria-label="Выбрать всех участников"
                      @change="toggleAllParticipants"
                    />
                  </th>
                  <th>№</th>
                  <th>ФИО</th>
                  <th>Группа</th>
                  <th>Сопоставление</th>
                  <th v-if="manageable" class="action-cell"><span class="sr-only">Действия</span></th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="(participant, participantIndex) in visibleParticipants"
                  :key="participant.id"
                  :class="{ 'row-selected': selected.has(participant.id) }"
                >
                  <td v-if="manageable" class="check-cell">
                    <input
                      type="checkbox"
                      :checked="selected.has(participant.id)"
                      :aria-label="`Выбрать: ${participant.full_name}`"
                      @change="toggleParticipant(participant.id)"
                    />
                  </td>
                  <td class="ev-num">{{ participantIndex + 1 }}</td>
                  <td><RouterLink v-if="participant.profile_id" :to="`/structure/students/${participant.profile_id}?tab=initiative`" class="ev-link">{{ participant.full_name }}</RouterLink><span v-else>{{ participant.full_name }}</span><small v-if="participant.participant_changed" class="ev-local-change">Изменено</small></td>
                  <td><EventParticipantGroupEditor :event-id="eventId" :participant="participant" :can-edit="manageable" :disabled="!!busy" @saving="participantGroupSaving" @saved="load(true)" /></td>
                  <td>
                    <span v-if="participant.match_status === 'matched'" class="badge-pass">Автоматически</span>
                    <span v-else-if="participant.match_status === 'manual'" class="badge-pass">Вручную</span>
                    <span v-else class="badge-scheduled ev-match-unresolved" title="Участник может учиться в другом институте">Несопоставлен</span>
                    <div v-if="manageable && !participant.profile_id && candidates[String(participant.row_number)]?.length" class="candidates">
                      <button
                        v-for="candidate in candidates[String(participant.row_number)]"
                        :key="candidate.profile_id"
                        class="candidate"
                        :disabled="busy === `participant-${participant.id}`"
                        @click="choose(participant.id, candidate)"
                      >
                        {{ candidate.full_name }}<span v-if="candidate.study_group_title">, {{ candidate.study_group_title }}</span>
                      </button>
                    </div>
                  </td>
                  <td v-if="manageable" class="action-cell">
                    <button
                      class="row-remove"
                      :aria-label="`Удалить: ${participant.full_name}`"
                      title="Удалить участника"
                      :disabled="busy === 'participants-delete'"
                      @click="deleteParticipants([participant.id])"
                    >
                      <Icon name="trash" :size="15" />
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <button
            v-if="event.participants.length > PARTICIPANTS_PREVIEW"
            class="btn btn-ghost btn-sm list-toggle"
            @click="participantsExpanded = !participantsExpanded"
          >
            <Icon :name="participantsExpanded ? 'chevron-down' : 'chevron-right'" :size="14" />
            {{
              participantsExpanded
                ? 'Свернуть список'
                : `Показать всех (${event.participants.length})`
            }}
          </button>
          <p v-if="!event.participants.length" class="empty-block">
            Загрузите участников из Excel с колонками «ФИО» и «Группа» или из служебной записки.
          </p>
        </section>

        <section class="ev-card">
          <h2>Новость на mirea.ru</h2>
          <ul class="docs">
            <!-- Ссылка на новость -->
            <li class="doc" :class="{ 'doc-ok': event.news_url }">
              <span class="doc-state" aria-hidden="true">
                <Icon :name="event.news_url ? 'check' : 'link'" :size="16" />
              </span>
              <div class="doc-text doc-news">
                <label class="doc-title" for="event-news-url">Новость на mirea.ru</label>
                <p class="doc-meta">Ссылка на публикацию на сайте РТУ МИРЭА.</p>
                <input
                  id="event-news-url"
                  v-model="newsUrl"
                  class="input"
                  type="url"
                  inputmode="url"
                  placeholder="https://mirea.ru/news/..."
                  :disabled="!manageable"
                  @keydown.enter.prevent="newsChanged && saveNews()"
                />
                <a v-if="event.news_url && !manageable" class="doc-meta" :href="event.news_url" target="_blank" rel="noopener">
                  Открыть новость
                </a>
              </div>
              <div v-if="manageable" class="doc-actions">
                <a
                  v-if="event.news_url"
                  class="btn btn-ghost btn-sm"
                  :href="event.news_url"
                  target="_blank"
                  rel="noopener"
                  title="Открыть сохранённую ссылку в новой вкладке"
                >
                  <Icon name="link" :size="14" /> Открыть
                </a>
                <button class="btn btn-secondary btn-sm" :disabled="busy === 'news' || !newsChanged" @click="saveNews">
                  Сохранить
                </button>
              </div>
            </li>
          </ul>
          <EventNewsSubmission :event-id="eventId" :can-submit="event.status !== 'cancelled'" :disabled="!!busy || memoBatch.active" @published="newsPublished" />
        </section>

        <!-- Приёмка -->
        <section v-if="reviewable" class="ev-card">
          <header class="ev-card-head">
            <h2 class="ev-card-title">
              <span class="ev-card-title-icon"><Icon name="user-shield" :size="16" /></span>
              Приёмка дирекцией
            </h2>
          </header>
          <p v-if="event.review_status !== 'pending'" class="ev-hint review-hint">
            Принять можно мероприятие, собравшее все четыре документа. Вернуть на доработку — в любой момент.
          </p>
          <EventReportingControls v-if="event.can_manage_reporting === true" :event-id="eventId" :can-manage="reviewable && event.can_manage_reporting === true" :enabled="event.curator_reporting_enabled ?? true" :version="event.reporting_settings_version ?? 0" @updated="apply($event, true)" @busy="reportingSettingsBusy = $event" />
          <div class="review">
            <label class="ev-field review-comment">
              <span class="ev-field-label">Что доработать</span>
              <textarea
                v-model="reviewComment"
                class="textarea"
                rows="2"
                maxlength="4000"
                placeholder="Нужен только для возврата на доработку"
              />
            </label>
            <div class="review-actions">
              <button
                class="btn btn-secondary"
                :disabled="busy === 'review' || reportingSettingsBusy || !reviewComment.trim()"
                @click="sendBack"
              >
                Вернуть на доработку
              </button>
              <button
                class="btn btn-primary"
                :disabled="busy === 'review' || reportingSettingsBusy || event.review_status !== 'pending'"
                @click="accept"
              >
                <Icon name="check" :size="16" /> Принять
              </button>
            </div>
          </div>
        </section>

        <!-- История -->
        <section class="ev-card">
          <header class="ev-card-head">
            <h2 class="ev-card-title">
              <span class="ev-card-title-icon"><Icon name="list" :size="16" /></span>
              История
            </h2>
            <button
              class="btn btn-ghost btn-sm"
              :disabled="historyLoading"
              aria-label="Обновить историю"
              @click="loadHistory"
            >
              <Icon name="refresh" :size="14" /> Обновить
            </button>
          </header>

          <p v-if="!historyAvailable" class="empty-block">
            Журнал действий сейчас недоступен — история появится, когда он ответит.
          </p>
          <p v-else-if="!historyItems.length && !historyLoading" class="empty-block">
            Действий с мероприятием пока не было.
          </p>
          <template v-else>
            <ol class="timeline">
              <li v-for="item in visibleHistory" :key="item.id" class="timeline-item" :class="historyTone(item.action)">
                <span class="timeline-dot" aria-hidden="true" />
                <div class="timeline-body">
                  <div class="timeline-head">
                    <span class="timeline-title">{{ item.action_title }}</span>
                    <time class="timeline-time" :datetime="item.created_at ?? undefined">{{ formatDateTime(item.created_at) }}</time>
                  </div>
                  <div v-if="item.summary" class="timeline-summary">{{ item.summary }}</div>
                  <div class="timeline-actor" :title="item.actor_name">{{ shortPersonName(item.actor_name) || 'Система' }}</div>
                </div>
              </li>
            </ol>
            <button
              v-if="historyItems.length > HISTORY_PREVIEW"
              class="btn btn-ghost btn-sm timeline-more"
              @click="historyExpanded = !historyExpanded"
            >
              {{ historyExpanded ? 'Свернуть' : `Показать всё (${historyItems.length})` }}
            </button>
          </template>
        </section>
      </div>
    </template>

    <Teleport to="body">
      <div v-if="cancelDialog.open" class="modal-overlay" @click.self="cancelDialog.open = false">
        <section class="modal-panel" role="dialog" aria-modal="true" aria-label="Отмена мероприятия">
          <h3 class="modal-title">Отменить мероприятие?</h3>
          <p class="ev-hint dialog-hint">
            Отменённое остаётся в плане и объясняет, почему его нет в факте. Вернуть в работу можно в любой момент.
          </p>
          <label class="field">
            <span class="field-label">Причина (необязательно)</span>
            <textarea
              v-model="cancelDialog.reason"
              class="textarea reason-input"
              maxlength="500"
              placeholder="Почему мероприятие не состоялось"
            />
          </label>
          <div class="action-row dialog-actions">
            <button class="btn btn-secondary" type="button" @click="cancelDialog.open = false">Назад</button>
            <button class="btn btn-danger" type="button" @click="submitCancel">Отменить мероприятие</button>
          </div>
        </section>
      </div>

    </Teleport>

    <OrderRequisitesDialog
      :open="orderDialog.open"
      :loading="orderDialog.loading"
      :saving="busy === 'requisites'"
      :file-name="orderDialog.fileName"
      :document-id="orderDialog.documentId"
      :order-type="orderDialog.orderType"
      :recognition="orderDialog.recognition"
      :number="orderDialog.number"
      :date="orderDialog.date"
      :title="event?.documents.find(d => d.id === orderDialog.documentId)?.doc_title || ''"
      @close="orderDialog.open = false"
      @save="saveRequisites"
      @recognize="recognizeAgain(orderDialog)"
    />
    <MemoParticipantsDialog
      :open="memoDialog.open"
      :loading="memoDialog.loading"
      :read-only="event?.review_status === 'accepted'"
      :saving="busy === 'memo-participants'"
      :file-name="memoDialog.fileName"
      :document-id="memoDialog.documentId"
      :recognition="memoDialog.recognition"
      :scan-preview="memoScanPreview"
      :draft-preview="draftPreview"
      :draft-loading="draftLoading"
      :draft-error="draftError"
      :replaces="event?.participants_total ?? 0"
      :departments="memoDepartments"
      :selected-departments="memoDocuments.find(d => d.id === memoDialog.documentId)?.subdivision_ids ?? []"
      :held="Boolean(event?.held_on)"
      @close="advanceMemoReview"
      @save="saveMemoParticipants"
      @save-draft="saveDraftParticipants"
      @recognize="recognizeAgain(memoDialog)"
    />
    <ReportingEvidenceDialog
      :open="reportingDialog.open"
      :loading="reportingDialog.loading"
      :saving="busy === 'reporting-evidence'"
      :file-name="reportingDialog.fileName"
      :document-id="reportingDialog.documentId"
      :document-kind="reportingDialog.documentKind"
      :snapshot="reportingDialog.snapshot"
      :participants="event?.participants ?? []"
      :departments="memoDepartments"
      @close="closeReportingEvidence"
      @save="saveReportingEvidence"
    />
  </div>
</template>

<style scoped>
.companion-list { display: grid; gap: 8px; }
.companion-caption { display: block; color: var(--muted); font-size: 12.5px; margin-top: 2px; }
.memo-scan-entry { display: grid; gap: 8px; margin-top: 16px; padding-top: 12px; border-top: 1px solid var(--border); }
.memo-scan-entry .doc-meta { line-height: 1.5; }
.memo-scan-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 4px; }
.memo-reporting-confirm { justify-self: start; max-width: 100%; white-space: normal; }
/* Четыре колонки на широком экране, две на телефоне. Ячейки одной ширины и
   идут подряд — без растянутых полей, которые оставляли пустоты в сетке. */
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

/* Галочка в паспорте: значение поля, а не элемент формы — поэтому без рамки
   и подписи сбоку, «Да» / «Нет» рядом читается как остальные факты. */
.fact-check {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  width: fit-content;
  cursor: pointer;
}

.fact-check input {
  width: 16px;
  height: 16px;
  margin: 0;
  accent-color: var(--accent);
  cursor: inherit;
}

.fact-check-readonly,
.fact-check:has(input:disabled) {
  cursor: default;
}

.inline-form {
  display: flex;
  gap: 12px;
  align-items: flex-end;
  flex-wrap: wrap;
}

.date-field {
  width: 220px;
  max-width: 100%;
}

.docs {
  list-style: none;
  margin: 0;
  padding: 0;
}

.doc {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 12px 0;
  border-top: 1px solid var(--border);
  flex-wrap: wrap;
}

.doc:first-child {
  border-top: none;
  padding-top: 2px;
}

.doc-state {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  flex: none;
  border-radius: 50%;
  background: var(--surface-muted);
  color: var(--muted);
  align-self: flex-start;
}

.doc-ok .doc-state {
  background: var(--success-soft);
  color: var(--success);
}

.doc-text {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
  flex: 1 1 260px;
}

.doc-title {
  font-weight: 600;
  color: var(--heading);
}

.doc-file {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  width: fit-content;
  color: var(--link-color);
  font-weight: 500;
  text-decoration: none;
}

.doc-file span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.doc-file:hover span {
  text-decoration: underline;
}

.doc-file svg {
  flex: none;
}

.doc-meta {
  font-size: 12.5px;
  color: var(--muted);
}

.order-type {
  margin: 4px 0 2px;
}

.doc-steps {
  list-style: none;
  margin: 6px 0 0;
  padding: 0;
  display: grid;
  /* Без minmax(0) длинное имя файла раздвигает колонку за край экрана. */
  grid-template-columns: minmax(0, 1fr);
  gap: 8px;
}

.doc-step {
  min-width: 0;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 12px;
  padding: 8px 10px;
  border: 1px solid var(--border);
  border-left: 3px solid var(--border-strong);
  border-radius: var(--radius-md);
}

.doc-step.step-ok {
  border-left-color: var(--success);
}

.step-text {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
  flex: 1 1 220px;
}

.step-title {
  font-weight: 600;
  font-size: 13.5px;
  color: var(--heading);
}

.requisites-line {
  font-weight: 600;
  font-size: 13.5px;
  color: var(--success);
}

.requisites-missing {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--warning);
}

.doc-news .input {
  width: min(100%, 440px);
  margin-top: 2px;
}

.doc-actions {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  margin-left: auto;
}

.doc-actions .btn,
.ev-card-meta .btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.doc-remove:hover:not(:disabled) {
  color: var(--danger);
}

.history {
  margin-top: 10px;
  padding-top: 12px;
  border-top: 1px solid var(--border);
  font-size: 13px;
}

.history summary {
  cursor: pointer;
  width: fit-content;
  color: var(--link-color);
  font-weight: 600;
}

.history ul {
  margin: 8px 0 0;
  padding-left: 18px;
  display: grid;
  gap: 4px;
}

.history li a {
  margin: 0 6px 0 4px;
  overflow-wrap: anywhere;
}

.document-examples {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}

.candidates {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  align-items: center;
}

.candidate {
  padding: 5px 10px;
  border: 1px solid var(--border);
  border-radius: 999px;
  background: var(--surface);
  color: var(--text);
  font: inherit;
  font-size: 13px;
  cursor: pointer;
  transition: border-color 0.15s ease, background 0.15s ease;
}

.candidate:hover:not(:disabled) {
  border-color: var(--accent);
  background: var(--accent-ghost);
}

.candidate:disabled {
  cursor: default;
  opacity: 0.7;
}

.participants {
  min-width: 520px;
}

.check-cell {
  width: 1%;
  padding-right: 0 !important;
}

.check-cell input {
  width: 16px;
  height: 16px;
  margin: 2px 0 0;
  accent-color: var(--accent);
  cursor: pointer;
}

.action-cell {
  width: 1%;
  text-align: right !important;
}

.participants tbody tr.row-selected td {
  background: var(--accent-ghost);
}

.row-remove {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border: none;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--muted);
  cursor: pointer;
}

.row-remove:hover:not(:disabled),
.row-remove:focus-visible {
  background: var(--danger-soft);
  color: var(--danger);
}

.bulk-bar {
  position: sticky;
  top: 8px;
  z-index: 2;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px 12px;
  flex-wrap: wrap;
  margin-bottom: 10px;
  padding: 8px 12px;
  border: 1px solid var(--accent-ring);
  border-radius: var(--radius-md);
  background: var(--card-bg);
  box-shadow: var(--card-shadow);
  font-size: 13.5px;
}

.bulk-actions {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.bulk-actions .btn,
.list-toggle {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.list-toggle {
  margin-top: 8px;
}

.empty-block {
  margin: 0;
  padding: 18px;
  border: 1px dashed var(--border-strong);
  border-radius: var(--radius-md);
  text-align: center;
  font-size: 13.5px;
  color: var(--muted);
}

.review-hint {
  margin: -4px 0 12px;
}

.review {
  display: flex;
  gap: 12px;
  align-items: flex-end;
  flex-wrap: wrap;
}

.review-comment {
  flex: 1 1 320px;
}

.review-comment .textarea {
  min-height: 64px;
  resize: vertical;
}

.review-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.review-actions .btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.reason-input {
  min-height: 96px;
}

.dialog-actions {
  margin-top: 18px;
}

.dialog-hint {
  margin: 0 0 12px;
  overflow-wrap: anywhere;
}

.timeline {
  list-style: none;
  margin: 0;
  padding: 0;
}

.timeline-item {
  position: relative;
  display: flex;
  gap: 12px;
  padding-bottom: 14px;
}

/* Вертикальная линия между точками, кроме последней записи. */
.timeline-item:not(:last-child)::before {
  content: '';
  position: absolute;
  left: 5px;
  top: 16px;
  bottom: 0;
  width: 2px;
  background: var(--border);
}


.timeline-dot {
  width: 12px;
  height: 12px;
  margin-top: 4px;
  flex: none;
  border-radius: 50%;
  background: var(--card-bg);
  border: 2px solid var(--border-strong);
}

.tone-success .timeline-dot {
  border-color: var(--success);
}

.tone-danger .timeline-dot {
  border-color: var(--danger);
}

.tone-accent .timeline-dot {
  border-color: var(--accent);
}

.timeline-body {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  flex: 1;
}

.timeline-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 4px 12px;
  flex-wrap: wrap;
}

.timeline-title {
  font-weight: 600;
  color: var(--heading);
}

.timeline-time {
  font-size: 12.5px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.timeline-summary {
  font-size: 13.5px;
  color: var(--text);
  overflow-wrap: anywhere;
}

.timeline-actor {
  font-size: 12.5px;
  color: var(--muted);
}

.timeline-more {
  margin-left: 18px;
}

@media (max-width: 640px) {
  .doc-actions {
    margin-left: 44px;
  }
}
</style>

<style scoped>.ev-local-change { display: block; color: var(--muted); font-size: 12px; }</style>
