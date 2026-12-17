<script setup lang="ts">
import { isDepartmentType } from "@/api/subdivisions"
import { computed, onMounted, ref, watch } from "vue"
import type {
  AudiencePreview,
  AudienceTargetItem,
  BroadcastTargetType,
  CustomPlaceholderColumn,
  RecipientVariablesItem,
} from "@/types"
import { previewBroadcastAudience } from "@/api/broadcasts"
import {
  fetchAudienceOptions,
  importAudience,
  lookupAudience,
  type AudienceImportResult,
  type AudienceImportRow,
  type AudienceLookupPerson,
  type AudienceOptions,
} from "@/api/audience"
import {
  importChatAudience,
  type ChatAudienceImportResult,
} from "@/api/chatAudience"
import { fetchAuthRoles, type AuthRole } from "@/api/adminUsers"
import { useAuthStore } from "@/stores/auth"
import { useDirectoryStore } from "@/stores/directory"
import { useStructureStore } from "@/stores/structure"
import { courseLabel, courseOptionsFromTargets } from "@/utils/course"
import { dialogChannelLabel, messengerNote } from "@/utils/messengers"
import { chatImportTargets, importedChats } from "@/utils/chatAudience"
import { eligibleBroadcastConversations, eligibleConversationTargets } from "@/utils/broadcastConversations"
import CheckboxFilter from "@/components/ui/CheckboxFilter.vue"
import { cascadingGroupOptions, reconcileGroupFilters, hasGroupFilters, matchesGroupFilters, groupEducationLevel, groupFilterCounts, type GroupFilters } from "@/utils/audienceGroupFilters"
import EmptyState from "@/components/EmptyState.vue"
import SelectMenu, { type SelectOption } from "@/components/ui/SelectMenu.vue"
import FilterResultsBar from "@/components/ui/FilterResultsBar.vue"
import LoadingSpinner from "@/components/LoadingSpinner.vue"

const props = defineProps<{ peopleLabels?: Record<number, string> }>()

const targetType = defineModel<BroadcastTargetType | string>("targetType", { required: true })
const targetIds = defineModel<number[]>("targetIds", { required: true })
const targets = defineModel<AudienceTargetItem[]>("targets", { default: () => [] })
const sendToGroupChats = defineModel<boolean>("sendToGroupChats", { default: false })
const groupChatPersonalMessages = defineModel<boolean>("groupChatPersonalMessages", { default: false })
const recipientVariables = defineModel<RecipientVariablesItem[]>("recipientVariables", { default: () => [] })
const customPlaceholders = defineModel<CustomPlaceholderColumn[]>("customPlaceholders", { default: () => [] })

const auth = useAuthStore()
const structure = useStructureStore()
const directory = useDirectoryStore()

type DeliveryMode = "direct" | "chat"
type ChatSelectionMode = "manual" | "individual" | "import"

interface AudienceOption {
  value: string
  label: string
  needsIds: boolean
  allowed: () => boolean
}

const canInstitute = computed(() => auth.can("broadcasts.create.global"))
const canDepartment = computed(() => auth.can("broadcasts.create.unit") || canInstitute.value)
const canGroup = computed(() => auth.can("broadcasts.create.curated") || canDepartment.value)

const DIRECT_OPTIONS: AudienceOption[] = [
  { value: "all_students", label: "Все студенты", needsIds: false, allowed: () => canInstitute.value },
  { value: "all_employees", label: "Все сотрудники", needsIds: false, allowed: () => canInstitute.value },
  // Абитуриенты, запустившие бота по QR-коду стенда приёмной комиссии.
  { value: "all_entrants", label: "Все абитуриенты", needsIds: false, allowed: () => canDepartment.value },
  { value: "study_group", label: "Учебные группы", needsIds: true, allowed: () => canGroup.value },
  { value: "search", label: "Поиск людей по ФИО", needsIds: false, allowed: () => canGroup.value },
  { value: "import", label: "Импорт получателей из Excel", needsIds: false, allowed: () => canGroup.value },
  { value: "role", label: "Должности", needsIds: true, allowed: () => canDepartment.value },
  { value: "department", label: "Кафедры", needsIds: true, allowed: () => canDepartment.value },
  { value: "direction", label: "Направления", needsIds: true, allowed: () => canDepartment.value },
  { value: "course", label: "Курсы", needsIds: true, allowed: () => canDepartment.value },
]

const directOptions = computed(() => DIRECT_OPTIONS.filter((option) => option.allowed()))
// Оба выпадающих списка — общий SelectMenu приложения: у нативного <select>
// список опций рисует ОС, и он не подчиняется теме портала.
// Режим «По чатам» открыт с уровня куратора, а не кафедры: сообщение в беседу
// курируемой группы заменяет ему личные сообщения её студентам. Сузить выдачу до
// его групп — работа бэкенда, и она там уже сделана: список бесед режет
// `chat_service.list_chats` по `can_view_chat` (у куратора это
// `chats.view.curated` → сверка со своими `curated_group_ids`), порог создания
// `_TARGET_MIN_CREATE_SCOPE["conversation"]` равен SCOPE_CURATED, а присланные
// идентификаторы проверяет `_require_conversation_targets_in_scope`. Здесь
// оставалось единственное лишнее условие — оно и скрывало режим от куратора.
const modeOptions = computed<SelectOption<DeliveryMode>[]>(() => [
  { value: "direct", label: "В личные сообщения" },
  ...(auth.canViewChats && canGroup.value
    ? ([{ value: "chat", label: "По чатам" }] as SelectOption<DeliveryMode>[])
    : []),
])
const typeOptions = computed<SelectOption<string>[]>(() =>
  directOptions.value.map((option) => ({ value: option.value, label: option.label })),
)
const currentOption = computed(() => DIRECT_OPTIONS.find((option) => option.value === targetType.value))
const additionalGroupChats = computed({
  get: () => sendToGroupChats.value && groupChatPersonalMessages.value,
  set: (value: boolean) => { sendToGroupChats.value = value; groupChatPersonalMessages.value = value },
})
const deliveryMode = ref<DeliveryMode>(targetType.value === "conversation" ? "chat" : "direct")
const chatSelectionMode = ref<ChatSelectionMode>("manual")
const chatSelectionOptions: SelectOption<ChatSelectionMode>[] = [
  { value: "manual", label: "Учебные группы — все их чаты" },
  { value: "individual", label: "Конкретные чаты MAX / Telegram" },
  { value: "import", label: "Импорт получателей из Excel" },
]

const roles = ref<AuthRole[]>([])
const rolesLoaded = ref(false)
const optionSearch = ref("")
const chatSearch = ref("")

async function ensureRoles() {
  if (rolesLoaded.value) return
  try {
    roles.value = (await fetchAuthRoles()).items.filter((role) => role.code !== "admin")
  } finally {
    rolesLoaded.value = true
  }
}

// Справочники выбора аудитории приходят уже суженными до зоны доступа автора.
// Общая структура (`structure`) для этого не годится: право видеть кафедры и
// группы шире права рассылать по ним, и куратор выбирал там любую группу
// института — рассылка потом уходила в никуда, потому что бэкенд чужой выбор
// отбрасывает. Список бесед ниже остаётся на справочнике структуры: у чатов
// своя область (`chats.*`), и сужать их фильтры областью рассылок нельзя.
const audienceOptions = ref<AudienceOptions>({
  study_groups: [],
  directions: [],
  departments: [],
  courses: [],
})
const audienceOptionsLoaded = ref(false)
const audienceOptionsError = ref("")
let audienceOptionsPromise: Promise<void> | null = null

async function ensureAudienceOptions() {
  if (audienceOptionsLoaded.value) return
  if (!audienceOptionsPromise) {
    audienceOptionsPromise = (async () => {
      try {
        audienceOptions.value = await fetchAudienceOptions()
        audienceOptionsLoaded.value = true
        audienceOptionsError.value = ""
      } catch (error) {
        audienceOptionsError.value =
          error instanceof Error ? error.message : "Не удалось загрузить доступную аудиторию"
      } finally {
        audienceOptionsPromise = null
      }
    })()
  }
  await audienceOptionsPromise
}

const departments = computed(() =>
  audienceOptions.value.departments.filter((item) => isDepartmentType(item.type)),
)
const courseOptions = computed(() => courseOptionsFromTargets(audienceOptions.value.courses))
// Пусто здесь значит «в вашей зоне доступа таких адресатов нет», а не «их нет в
// институте»: у куратора кафедры, направления и курсы недоступны целиком.
const audienceOptionsEmptyMessage = computed(() =>
  audienceOptionsLoaded.value
    ? "В вашей зоне доступа нет подходящих вариантов"
    : "Загружаем доступную аудиторию…",
)

// null means all available options, [] means none. Options cascade downstream;
// filters are combined with AND and their checked values are combined with OR.
const chatFilters = ref<GroupFilters>({ departments: null, directions: null, levels: null, courses: null })
const hasChatFilters = computed(() => hasGroupFilters(chatFilters.value))
const studyGroupById = computed(
  () => new Map(structure.studyGroups.map((group) => [group.id, group])),
)
function chatGroup(chat: { study_group_id: number | null }) {
  return chat.study_group_id != null ? studyGroupById.value.get(chat.study_group_id) ?? null : null
}
const eligibleConversations = computed(() => eligibleBroadcastConversations(directory.conversations, structure.studyGroups))
const eligibleChatIds = computed(() => new Set(eligibleConversations.value.map(chat => chat.id)))
const chatDataLoading = ref(false)
const chatDataError = ref("")
const removedChatSelection = ref(false)
const chatGroups = computed(() => eligibleConversations.value.map(chatGroup)
  .filter((group): group is NonNullable<typeof group> => Boolean(group)))
// У каждого варианта — число учебных групп с чатами, как в автофильтре Excel.
function withGroupCounts<T extends { value: string | number }>(options: T[], key: keyof GroupFilters) {
  const counts = groupFilterCounts(chatGroups.value, chatFilters.value, key)
  return options.map(option => ({ ...option, count: counts.get(option.value) ?? 0 }))
}
const chatSubdivisionOptions = computed(() => {
  const present = new Set(chatGroups.value.map(group => group.subdivision_id))
  return withGroupCounts(structure.subdivisions.filter(item => isDepartmentType(item.type) && present.has(item.id))
    .map(item => ({ value: item.id, label: item.short_name || item.name })), 'departments')
})
const cascadingChatOptions = computed(() => cascadingGroupOptions(chatGroups.value, chatFilters.value))
const chatLevelOptions = computed(() => withGroupCounts(cascadingChatOptions.value.levels, 'levels'))
const chatDirectionOptions = computed(() => {
  // Use the same authorized group data as the other filters. A separate
  // catalog request can fail independently and must not empty this selector.
  const options = new Map<number, { value: number; label: string }>()
  for (const group of chatGroups.value) {
    if (!cascadingChatOptions.value.directionIds.has(group.direction_id)) continue
    const parts = [group.direction_code, group.direction_name, group.profile_name]
      .filter((part): part is string => Boolean(part))
    options.set(group.direction_id, {
      value: group.direction_id,
      label: [...new Set(parts)].join(' · ') || `Направление №${group.direction_id}`,
    })
  }
  return withGroupCounts([...options.values()].sort((a, b) => a.label.localeCompare(b.label, 'ru')), 'directions')
})
const chatCourseOptions = computed(() => withGroupCounts(cascadingChatOptions.value.courses, 'courses'))
function updateChatFilter(key: keyof GroupFilters, value: (string | number)[] | null) {
  if (key === 'levels') chatFilters.value = { ...chatFilters.value, levels: value?.map(String) ?? null }
  else chatFilters.value = { ...chatFilters.value, [key]: value?.map(Number) ?? null }
  chatFilters.value = reconcileGroupFilters(chatGroups.value, chatFilters.value)
  selectVisibleChats()
}

// Пустое состояние списка бесед. Ровно то же различие, что и в справочнике:
// «под фильтры ничего не подошло» — это не «беседы недоступны». Для куратора
// вторая формулировка ещё и объясняет причину: список ему приходит уже
// суженным до курируемых групп, и пусто он бывает тогда, когда бота нет в их
// чатах, а не когда чатов нет в институте.
const chatEmptyMessage = computed(() => {
  if (chatDataLoading.value) return "Загружаем доступные чаты и учебные группы…"
  if (chatDataError.value) return "Не удалось загрузить доступные чаты"
  if (hasChatFilters.value || chatSearch.value.trim()) return "Под фильтры не подошёл ни один чат"
  return canDepartment.value
    ? "Доступных бесед нет — бот не добавлен ни в один чат"
    : "Бот не добавлен ни в один чат ваших групп"
})

function resetChatFilters() {
  chatFilters.value = { departments: null, directions: null, levels: null, courses: null }
  chatSearch.value = ""
  selectVisibleChats()
}

const chats = computed(() => {
  const query = chatSearch.value.trim().toLocaleLowerCase("ru")
  const matchingGroups = new Set(eligibleConversations.value
    .filter((chat) => `${chat.study_group_title || ''} ${chatGroup(chat)?.title || ''} ${chat.display_name || chat.name || ''}`
      .toLocaleLowerCase('ru').includes(query))
    .map((chat) => chat.study_group_id).filter((id): id is number => id != null))
  return eligibleConversations.value.filter((chat) => {
    const matchesSearch = chatSelectionMode.value === 'manual' && chat.study_group_id != null
      ? matchingGroups.has(chat.study_group_id)
      : (chat.display_name || chat.name || "").toLocaleLowerCase("ru").includes(query)
    if (query && !matchesSearch) {
      return false
    }
    return matchesGroupFilters(chatGroup(chat), chatFilters.value)
  })
})

// A group selection means all registered active chats of that group. The
// individual mode retains the original per-conversation selection behavior.
const selectableChatGroups = computed(() => {
  const grouped = new Map<string, { key: string; title: string; ids: number[]; channels: string[]; unavailable: number; mailingEmail: string }>()
  for (const chat of chats.value) {
    const key = chat.study_group_id == null ? `chat:${chat.id}` : `group:${chat.study_group_id}`
    const row = grouped.get(key) || { key, title: chat.study_group_title || chat.display_name || chat.name, ids: [], channels: [], unavailable: 0, mailingEmail: chatGroup(chat)?.mailing_email || '' }
    if (chat.bot_status === 'active' && chat.max_chat_id) {
      row.ids.push(chat.id)
      row.channels.push(chat.channel === 'telegram' ? 'Telegram' : 'MAX')
    } else row.unavailable += 1
    grouped.set(key, row)
  }
  return [...grouped.values()]
})
function toggleChatGroup(ids: number[]) {
  const allSelected = ids.every((id) => targetIds.value.includes(id))
  targetIds.value = allSelected
    ? targetIds.value.filter((id) => !ids.includes(id))
    : [...new Set([...targetIds.value, ...ids])]
}

let manualChatSelectionReady = false
let knownChatIds = new Set<number>()

function selectVisibleChats() {
  if (deliveryMode.value !== "chat" || chatSelectionMode.value === "import") return
  targetIds.value = chatSelectionMode.value === 'manual'
    ? selectableChatGroups.value.flatMap((group) => group.ids)
    : chats.value.map((chat) => chat.id)
  knownChatIds = new Set(eligibleConversations.value.map((chat) => chat.id))
  manualChatSelectionReady = true
}

// Select newly loaded chats without undoing checkboxes the author cleared.
watch(
  () => eligibleConversations.value.map((chat) => chat.id),
  (ids) => {
    if (!manualChatSelectionReady || deliveryMode.value !== "chat" || chatDataLoading.value) return
    pruneIneligibleChatSelection()
    if (chatSelectionMode.value === "import") return
    const visible = new Set(chatSelectionMode.value === 'manual'
      ? selectableChatGroups.value.flatMap((group) => group.ids) : chats.value.map((chat) => chat.id))
    const added = ids.filter((id) => !knownChatIds.has(id) && visible.has(id))
    knownChatIds = new Set(ids)
    if (added.length) targetIds.value = [...new Set([...targetIds.value, ...added])]
  },
)

function onChatSearchInput(event: Event) {
  chatSearch.value = (event.target as HTMLInputElement).value
  selectVisibleChats()
}

const importLoading = ref(false)
const importError = ref("")
const importResult = ref<AudienceImportResult | null>(null)
const chatImportLoading = ref(false)
const chatImportError = ref("")
const chatImportResult = ref<ChatAudienceImportResult | null>(null)
const excludedChatRows = ref<Set<number>>(new Set())
// «Отправлять повторные строки из Excel» — только режим «В личные сообщения» +
// Excel-импорт. Включён по умолчанию: каждую строку отправляем отдельно.
const duplicateExcelRows = ref(true)
const excludedImportRows = ref<Set<number>>(new Set())

function resetConcreteSelection() {
  targetIds.value = []
  targets.value = []
  recipientVariables.value = []
  customPlaceholders.value = []
  optionSearch.value = ""
  importResult.value = null
  importError.value = ""
  chatImportResult.value = null
  chatImportError.value = ""
  excludedChatRows.value = new Set()
  duplicateExcelRows.value = true
  excludedImportRows.value = new Set()
}

async function selectAllStudents() {
  await selectMode('direct')
  resetConcreteSelection()
  targetType.value = 'all_students'
  sendToGroupChats.value = true
  groupChatPersonalMessages.value = true
  await loadForType('all_students')
  await runPreview()
}

async function selectBachelorSpecialist() {
  resetConcreteSelection()
  targetType.value = 'study_group'
  try {
    await structure.ensureStudyGroupsLoaded(true)
    await selectMode('direct')
    resetConcreteSelection()
    targetType.value = 'study_group'
    await loadForType('study_group')
    targetIds.value = structure.studyGroups.filter(group => group.broadcast_eligible === true &&
      ['bachelor', 'specialist'].includes(groupEducationLevel(group))).map(group => group.id)
    sendToGroupChats.value = true
    groupChatPersonalMessages.value = true
    await runPreview()
  } catch {
    previewError.value = 'Не удалось загрузить состав бакалавриата и специалитета. Повторите выбор.'
  }
}

async function selectMode(mode: DeliveryMode) {
  if (deliveryMode.value === mode) return
  deliveryMode.value = mode
  sendToGroupChats.value = false
  groupChatPersonalMessages.value = false
  resetConcreteSelection()
  if (mode === "chat") {
    targetType.value = "conversation"
    chatSelectionMode.value = "manual"
    resetChatFilters()
    await ensureChatDataLoaded()
    selectVisibleChats()
  } else {
    targetType.value = directOptions.value[0]?.value || "study_group"
    loadForType(targetType.value)
  }
}

async function selectChatSelectionMode(mode: ChatSelectionMode) {
  if (chatSelectionMode.value === mode) return
  chatSelectionMode.value = mode
  resetConcreteSelection()
  targetType.value = "conversation"
  if (mode !== "import") {
    await ensureChatDataLoaded()
    selectVisibleChats()
  }
}

function selectType(value: string) {
  if (targetType.value === value) return
  targetType.value = value
  resetConcreteSelection()
  loadForType(value)
}

async function loadForType(value: string) {
  if (value === "role") await ensureRoles()
  else if (["department", "direction", "study_group", "course"].includes(value)) {
    await ensureAudienceOptions()
  } else if (value === "conversation") await ensureChatDataLoaded()
}

function pruneIneligibleChatSelection() {
  const allowed = eligibleChatIds.value
  const ids = targetIds.value.filter(id => allowed.has(id))
  const filtered = eligibleConversationTargets(targets.value, allowed)
  if (ids.length !== targetIds.value.length || filtered.length !== targets.value.length) removedChatSelection.value = true
  targetIds.value = ids
  targets.value = filtered
}

// Both datasets are required: the group response carries the broadcast policy.
// A failed request must be visible and cannot turn an unknown group into a target.
async function ensureChatDataLoaded() {
  chatDataLoading.value = true
  chatDataError.value = ""
  const results = await Promise.allSettled([
    directory.ensureConversationsLoaded(true),
    structure.ensureStudyGroupsLoaded(true),
    structure.ensureSubdivisionsLoaded(),
  ])
  if (results.some(result => result.status === 'rejected')) {
    chatDataError.value = "Не удалось загрузить справочник чатов. Повторите загрузку."
  } else pruneIneligibleChatSelection()
  chatDataLoading.value = false
}

function toggleId(id: number) {
  targetIds.value = targetIds.value.includes(id)
    ? targetIds.value.filter((value) => value !== id)
    : [...targetIds.value, id]
}

function matchesOptionSearch(value: string): boolean {
  const query = optionSearch.value.trim().toLocaleLowerCase("ru")
  return !query || value.toLocaleLowerCase("ru").includes(query)
}

const visibleRoles = computed(() => roles.value.filter((role) => matchesOptionSearch(role.name)))
const visibleDepartments = computed(() => departments.value.filter((item) => matchesOptionSearch(item.name)))
const visibleDirections = computed(() =>
  audienceOptions.value.directions.filter((item) => matchesOptionSearch(item.name)),
)

const groupQuery = ref("")
const groupMenuOpen = ref(false)
const groupSuggestions = computed(() => {
  const query = groupQuery.value.trim().toLocaleLowerCase("ru")
  const selected = new Set(targetIds.value)
  return audienceOptions.value.study_groups
    .filter((group) => !selected.has(group.id))
    .filter((group) => !query || group.title.toLocaleLowerCase("ru").includes(query))
    .sort((left, right) =>
      (left.course ?? 99) - (right.course ?? 99) || left.title.localeCompare(right.title, "ru", { numeric: true }),
    )
    .slice(0, 30)
})
const selectedGroups = computed(() =>
  targetIds.value
    .map((id) => audienceOptions.value.study_groups.find((group) => group.id === id))
    .filter((group): group is NonNullable<typeof group> => Boolean(group)),
)
function addGroup(id: number) {
  if (!targetIds.value.includes(id)) targetIds.value = [...targetIds.value, id]
  groupQuery.value = ""
  groupMenuOpen.value = false
}

function closeGroupMenuSoon() {
  window.setTimeout(() => (groupMenuOpen.value = false), 120)
}

const searchText = ref("")
const searchLoading = ref(false)
const searchError = ref("")
const searchRan = ref(false)
const foundGroups = ref<Array<{ id: number; title: string }>>([])
const foundPeople = ref<AudienceLookupPerson[]>([])
const unmatched = ref<string[]>([])

function parseSearchLines(text: string): string[] {
  return Array.from(new Set(text.split(/[\n,;]+/).map((value) => value.trim()).filter(Boolean)))
}

async function runSearch() {
  const queries = parseSearchLines(searchText.value)
  if (!queries.length) {
    searchError.value = "Введите названия групп или ФИО"
    return
  }
  searchLoading.value = true
  searchError.value = ""
  try {
    const result = await lookupAudience(queries)
    const groupsById = new Map(foundGroups.value.map((group) => [group.id, group]))
    result.groups.forEach((group) => groupsById.set(group.id, group))
    foundGroups.value = [...groupsById.values()]
    const peopleById = new Map(foundPeople.value.map((person) => [person.id, person]))
    result.people.forEach((person) => peopleById.set(person.id, person))
    foundPeople.value = [...peopleById.values()]
    unmatched.value = result.unmatched
    searchRan.value = true
  } catch (error) {
    searchError.value = error instanceof Error ? error.message : "Не удалось выполнить поиск"
  } finally {
    searchLoading.value = false
  }
}

function syncSearchTargets() {
  if (targetType.value !== "search") return
  const items: AudienceTargetItem[] = []
  if (foundGroups.value.length) items.push({ type: "study_group", ids: foundGroups.value.map((group) => group.id) })
  if (foundPeople.value.length) items.push({ type: "person", ids: foundPeople.value.map((person) => person.id) })
  targets.value = items
}
watch([foundGroups, foundPeople], syncSearchTargets, { deep: true })

// Строки импорта, которые реально станут получателями. Выключенный режим
// повторов — те же правила, что были всегда: только `status === 'matched'`
// (вторая строка того же ФИО уже помечена бэкендом как 'duplicate' и сюда не
// попадает). Включённый — добавляет и 'duplicate'-строки: единицей доставки
// становится строка Excel, а не профиль. Ручное «Убрать» на любой строке
// прячет её персонально, независимо от режима.
const includedImportRows = computed<AudienceImportRow[]>(() => {
  if (!importResult.value) return []
  return importResult.value.rows.filter((row) => {
    if (!row.profile) return false
    if (row.status !== "matched" && !(duplicateExcelRows.value && row.status === "duplicate")) return false
    return !(duplicateExcelRows.value && excludedImportRows.value.has(row.row_number))
  })
})
const duplicateImportSummary = computed(() => {
  if (!duplicateExcelRows.value || !importResult.value) return null
  const total = includedImportRows.value.length
  const duplicates = includedImportRows.value.filter((row) => row.status === "duplicate").length
  return { total, duplicates }
})

// Пересчитывает targets/recipientVariables из уже разобранного файла — без
// повторного чтения и без новой сетевой загрузки.
function applyImportSelection() {
  const rows = includedImportRows.value
  const profileIds = rows.map((row) => row.profile!.id)
  targets.value = profileIds.length ? [{ type: "person", ids: profileIds }] : []
  recipientVariables.value = rows.map((row) => ({
    profile_id: row.profile!.id,
    values: row.values,
    ...(duplicateExcelRows.value ? { source_row_number: row.row_number } : {}),
  }))
}

function setDuplicateExcelRows(value: boolean) {
  duplicateExcelRows.value = value
  applyImportSelection()
}

async function onImportFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  importLoading.value = true
  importError.value = ""
  importResult.value = null
  targets.value = []
  recipientVariables.value = []
  customPlaceholders.value = []
  duplicateExcelRows.value = true
  excludedImportRows.value = new Set()
  try {
    const result = await importAudience(file)
    importResult.value = result
    customPlaceholders.value = result.columns
    applyImportSelection()
  } catch (error) {
    importError.value = error instanceof Error ? error.message : "Не удалось импортировать файл"
  } finally {
    importLoading.value = false
    input.value = ""
  }
}

// Путь без режима повторов — как и раньше: убрать можно только первое
// вхождение профиля, и оно необратимо помечается «Дубликат».
function removeImportedProfile(profileId: number) {
  recipientVariables.value = recipientVariables.value.filter((item) => item.profile_id !== profileId)
  targets.value = recipientVariables.value.length
    ? [{ type: "person", ids: recipientVariables.value.map((item) => item.profile_id) }]
    : []
  if (importResult.value) {
    importResult.value.summary.matched = Math.max(0, importResult.value.summary.matched - 1)
    importResult.value.summary.duplicate += 1
    importResult.value.rows = importResult.value.rows.map((row) =>
      row.profile?.id === profileId && row.status === "matched" ? { ...row, status: "duplicate" } : row,
    )
  }
}

// Путь режима повторов — по номеру строки, а не по профилю: у одного
// профиля может быть несколько строк, и убрать нужно ровно одну. Обратимо —
// повторный клик возвращает строку в рассылку.
function toggleImportedRow(rowNumber: number) {
  const next = new Set(excludedImportRows.value)
  if (next.has(rowNumber)) next.delete(rowNumber)
  else next.add(rowNumber)
  excludedImportRows.value = next
  applyImportSelection()
}

function importRowStatusLabel(row: AudienceImportRow): string {
  if (row.status === "unmatched") return "Не найден"
  if (row.status === "ambiguous") return "Несколько совпадений"
  if (row.status === "matched") {
    const name = row.profile?.full_name || ""
    return duplicateExcelRows.value && excludedImportRows.value.has(row.row_number)
      ? `${name} — не отправим`
      : name
  }
  // status === 'duplicate'
  if (duplicateExcelRows.value && row.profile) {
    return excludedImportRows.value.has(row.row_number)
      ? `${row.profile.full_name} — повтор, не отправим`
      : `${row.profile.full_name} — повтор`
  }
  return "Дубликат"
}

function syncChatImportTargets() {
  const selected = chatImportTargets(
    chatImportResult.value?.rows || [],
    excludedChatRows.value,
  )
  targets.value = eligibleConversationTargets(selected, eligibleChatIds.value)
  targetIds.value = [...new Set(targets.value.flatMap((target) => target.ids))]
  if (selected.length !== targets.value.length) removedChatSelection.value = true
}

async function onChatImportFile(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  chatImportLoading.value = true
  chatImportError.value = ""
  chatImportResult.value = null
  targetIds.value = []
  targets.value = []
  customPlaceholders.value = []
  excludedChatRows.value = new Set()
  try {
    await ensureChatDataLoaded()
    if (chatDataError.value) throw new Error(chatDataError.value)
    const result = await importChatAudience(file)
    chatImportResult.value = result
    customPlaceholders.value = result.columns
    syncChatImportTargets()
  } catch (error) {
    chatImportError.value = error instanceof Error ? error.message : "Не удалось импортировать файл"
  } finally {
    chatImportLoading.value = false
    input.value = ""
  }
}

function toggleImportedChatRow(rowNumber: number) {
  const next = new Set(excludedChatRows.value)
  if (next.has(rowNumber)) next.delete(rowNumber)
  else next.add(rowNumber)
  excludedChatRows.value = next
  syncChatImportTargets()
}

function chatImportStatusLabel(row: ChatAudienceImportResult["rows"][number]): string {
  if (row.status === "matched") {
    const chats = importedChats(row)
      .map((chat) => `${chat.name} · ${dialogChannelLabel({ channel: chat.channel || 'max' })}`)
      .join('; ')
    const unavailable = row.unavailable_conversations?.length || 0
    return (chats || "Чат найден") + (unavailable ? `; недоступно чатов: ${unavailable}` : '')
  }
  if (row.status === "unmatched") return "Чат группы не найден"
  if (row.status === "ambiguous") return "Найдено несколько чатов"
  if (row.status === "unavailable") return "Бот или адрес чата недоступен"
  return "Повтор группы"
}

const preview = ref<AudiencePreview | null>(null)
const previewLoading = ref(false)
const previewError = ref("")
let previewTimer: number | undefined
let previewRequest = 0

const usesTargets = computed(
  () =>
    targetType.value === "search" ||
    targetType.value === "import" ||
    (deliveryMode.value === "chat" && chatSelectionMode.value === "import"),
)
const ready = computed(() => {
  if (deliveryMode.value === 'chat' && (chatDataLoading.value || chatDataError.value)) return false
  if (usesTargets.value) return targets.value.length > 0
  if (!targetType.value) return false
  return !(currentOption.value?.needsIds ?? targetType.value === "conversation") || targetIds.value.length > 0
})

const chatPreviewSummary = computed(() => {
  if (chatSelectionMode.value === 'import' && chatImportResult.value) {
    const total = targets.value.reduce((count, target) => count + target.ids.length, 0)
    return { total, deliverable: total, undeliverable: 0 }
  }
  const byId = new Map(eligibleConversations.value.map((chat) => [chat.id, chat]))
  const deliverable = targetIds.value.filter((id) => {
    const chat = byId.get(id)
    return Boolean(chat?.max_chat_id) && chat?.bot_status === 'active'
  }).length
  return {
    total: targetIds.value.length,
    deliverable,
    undeliverable: targetIds.value.length - deliverable,
  }
})

async function runPreview() {
  const request = ++previewRequest
  if (!ready.value) {
    preview.value = null
    previewError.value = ""
    return
  }
  if (targetType.value === 'conversation' && !groupChatPersonalMessages.value) {
    preview.value = { summary: chatPreviewSummary.value, sample: [] }
    previewError.value = ''
    previewLoading.value = false
    return
  }
  previewLoading.value = true
  previewError.value = ""
  try {
    const result = (
      usesTargets.value
        ? await previewBroadcastAudience(targetType.value, [], targets.value, targetType.value === 'conversation' && groupChatPersonalMessages.value)
        : await previewBroadcastAudience(targetType.value, targetIds.value, undefined, targetType.value === 'conversation' && groupChatPersonalMessages.value)
    ).data
    if (request === previewRequest) preview.value = result
  } catch (error) {
    if (request !== previewRequest) return
    preview.value = null
    previewError.value = error instanceof Error ? error.message : "Не удалось рассчитать получателей"
  } finally {
    if (request === previewRequest) previewLoading.value = false
  }
}

watch([targetType, targetIds, targets, groupChatPersonalMessages], () => {
  window.clearTimeout(previewTimer)
  previewTimer = window.setTimeout(runPreview, 350)
}, { deep: true })

// В самой рассылке от получателя сохранён только id. Имя и привязки
// мессенджеров спрашиваем у справочника аудитории — по нему же идёт обычный
// поиск, поэтому область доступа не обходится. Без этого запроса восстановленный
// выбор подписан как «Профиль #12 · без бота»: у копии рассылки плана доставки,
// из которого берутся подписи, ещё нет.
async function lookupPeople(ids: number[]): Promise<AudienceLookupPerson[]> {
  const fallback = (id: number): AudienceLookupPerson => ({
    id,
    full_name: props.peopleLabels?.[id] || `Профиль #${id}`,
    kind: "staff",
    max_user_id: null,
    telegram_user_id: null,
  })
  if (!ids.length) return []
  try {
    const found = new Map((await lookupAudience([], ids)).people.map((person) => [person.id, person]))
    return ids.map((id) => found.get(id) ?? fallback(id))
  } catch {
    return ids.map(fallback)
  }
}

async function hydrateExistingSelection() {
  let importedChats = targets.value.filter(
    (item) => item.type === "conversation" && item.recipient_variables !== undefined,
  )
  if (targetType.value === "conversation" && importedChats.length) {
    deliveryMode.value = "chat"
    chatSelectionMode.value = "import"
    await ensureChatDataLoaded()
    importedChats = eligibleConversationTargets(importedChats, eligibleChatIds.value)
    const byId = new Map(eligibleConversations.value.map((chat) => [chat.id, chat]))
    const keys = Array.from(
      new Set(importedChats.flatMap((item) => Object.keys(item.recipient_variables || {}))),
    )
    customPlaceholders.value = keys.map((key) => ({ key, header: key }))
    targetIds.value = [...new Set(importedChats.map((item) => item.ids[0]).filter(Boolean))]
    const savedRows = new Map<number, ChatAudienceImportResult['rows'][number]>()
    const lastRow = Math.max(0, ...importedChats.map((item) => item.source_row_number || 0))
    importedChats.forEach((item, index) => {
      const id = item.ids[0]
      const chat = byId.get(id)
      const rowNumber = item.source_row_number ?? lastRow + index + 1
      if (!savedRows.has(rowNumber)) {
        savedRows.set(rowNumber, {
          row_number: rowNumber,
          source_group: chat?.study_group_title || `Чат #${id}`,
          status: 'matched',
          values: item.recipient_variables || {},
          conversations: [],
        })
      }
      savedRows.get(rowNumber)!.conversations!.push({
        id,
        name: chat?.display_name || chat?.name || `Чат #${id}`,
        study_group_title: chat?.study_group_title || '',
        channel: chat?.channel === 'telegram' ? 'telegram' : 'max',
      })
    })
    chatImportResult.value = {
      filename: "Сохранённый импорт",
      group_column: "Группа",
      columns: customPlaceholders.value,
      summary: {
        total: savedRows.size,
        matched: savedRows.size,
        deliveries: importedChats.length,
        unmatched: 0,
        ambiguous: 0,
        unavailable: 0,
        duplicate: 0,
      },
      rows: [...savedRows.values()].sort((left, right) => left.row_number - right.row_number),
    }
    return
  }
  const personIds = targetIds.value.length
    ? targetIds.value
    : targets.value.find((item) => item.type === "person")?.ids || []
  if (recipientVariables.value.length) {
    const savedVariables = recipientVariables.value.map((item) => ({ ...item, values: { ...item.values } }))
    deliveryMode.value = "direct"
    targetType.value = "import"
    duplicateExcelRows.value = savedVariables.some((item) => item.source_row_number != null)
    targets.value = [{ type: "person", ids: savedVariables.map((item) => item.profile_id) }]
    const keys = Array.from(new Set(savedVariables.flatMap((item) => Object.keys(item.values))))
    customPlaceholders.value = keys.map((key) => ({ key, header: key }))
    const people = new Map((await lookupPeople(personIds)).map((person) => [person.id, person]))
    const seenProfiles = new Set<number>()
    const lastRow = Math.max(0, ...savedVariables.map((item) => item.source_row_number || 0))
    const savedRows: AudienceImportRow[] = savedVariables.map((item, index) => {
      const id = item.profile_id
      const status = seenProfiles.has(id) ? 'duplicate' : 'matched'
      seenProfiles.add(id)
      return {
        row_number: item.source_row_number ?? lastRow + index + 1,
        source_name: people.get(id)?.full_name || `Профиль #${id}`,
        status,
        values: item.values,
        profile: people.get(id),
        candidates: [],
      }
    })
    importResult.value = {
      filename: "Сохранённый импорт",
      full_name_column: "ФИО",
      columns: customPlaceholders.value,
      summary: { total: savedRows.length, matched: seenProfiles.size, unmatched: 0, ambiguous: 0, duplicate: savedRows.length - seenProfiles.size },
      rows: savedRows,
    }
  } else if (targetType.value === "person" || targetType.value === "search") {
    // Цели «поиска» лежат вперемешку — группы отдельным списком, люди отдельным.
    const groupIds = targets.value.find((item) => item.type === "study_group")?.ids || []
    targetType.value = "search"
    if (groupIds.length) {
      await ensureAudienceOptions()
      const byId = new Map(audienceOptions.value.study_groups.map((group) => [group.id, group]))
      foundGroups.value = groupIds.map((id) => ({ id, title: byId.get(id)?.title || `Группа #${id}` }))
    }
    foundPeople.value = await lookupPeople(personIds)
    syncSearchTargets()
  }
}

onMounted(async () => {
  const hadSavedChatSelection = targetType.value === 'conversation' && (targetIds.value.length > 0 || targets.value.length > 0)
  deliveryMode.value = targetType.value === "conversation" ? "chat" : "direct"
  if (
    targets.value.some(
      (item) => item.type === "conversation" && item.recipient_variables !== undefined,
    ) ||
    recipientVariables.value.length ||
    targetType.value === "person" ||
    targetType.value === "search"
  ) {
    await hydrateExistingSelection()
  } else if (
    deliveryMode.value === "direct" &&
    !directOptions.value.some((option) => option.value === targetType.value)
  ) {
    selectType(directOptions.value[0]?.value || "study_group")
  } else await loadForType(targetType.value)
  if (deliveryMode.value === "chat" && chatSelectionMode.value !== "import") {
    if (targetIds.value.length) {
      // Opening an existing draft must never enlarge its saved recipients.
      if (selectableChatGroups.value.some((group) => group.ids.some((id) => targetIds.value.includes(id))
          && !group.ids.every((id) => targetIds.value.includes(id)))) chatSelectionMode.value = 'individual'
      knownChatIds = new Set(eligibleConversations.value.map((chat) => chat.id))
      manualChatSelectionReady = true
    } else if (!hadSavedChatSelection) selectVisibleChats()
  }
  await runPreview()
})

defineExpose({ preview })
</script>

<template>
  <div class="audience-picker">
    <div v-if="canInstitute" class="selection-section">
      <button type="button" class="btn btn-secondary" @click="selectAllStudents">Все студенты: чаты и личные сообщения</button>
      <button type="button" class="btn btn-secondary" style="margin-left: 8px" @click="selectBachelorSpecialist">Бакалавриат и специалитет без магистратуры</button>
      <p class="table-note">Полный состав института, включая группы без чатов. Почта выбирается по актуальным спискам home.mirea.ru: общая рассылка и отдельные адреса, отсутствующие в ней.</p>
    </div>
    <div class="audience-flow">
      <div class="flow-field">
        <span class="flow-label"><b>1</b> Режим отправки</span>
        <SelectMenu
          :model-value="deliveryMode"
          :options="modeOptions"
          aria-label="Режим отправки"
          @update:model-value="selectMode"
        />
        <span class="table-note">{{ deliveryMode === 'direct' ? 'Каждый получатель получит персональное сообщение.' : 'Одно сообщение будет отправлено в каждый выбранный чат.' }}</span>
      </div>

      <div v-if="deliveryMode === 'direct'" class="flow-field">
        <span class="flow-label"><b>2</b> Кого выбрать</span>
        <SelectMenu
          :model-value="String(targetType)"
          :options="typeOptions"
          aria-label="Кого выбрать"
          @update:model-value="selectType"
        />
        <span class="table-note">Выберите способ, затем отметьте конкретные группы, людей или категории.</span>
      </div>
      <div v-else class="flow-field">
        <span class="flow-label"><b>2</b> Как выбрать чаты</span>
        <SelectMenu
          :model-value="chatSelectionMode"
          :options="chatSelectionOptions"
          aria-label="Как выбрать чаты"
          @update:model-value="selectChatSelectionMode"
        />
        <span class="table-note">{{ chatSelectionMode === 'manual'
          ? 'Одна галочка выбирает все доступные чаты учебной группы в MAX и Telegram. На почту группы отправится одно письмо.'
          : chatSelectionMode === 'individual'
            ? 'Выберите конкретные беседы, например только MAX. Личные сообщения и почта определяются по учебным группам выбранных чатов.'
            : 'Выберите группы из Excel; подстановки сохраняются для каждой строки.' }}</span>
      </div>
    </div>

    <div v-if="deliveryMode === 'chat'" class="selection-section">
      <p class="table-note">В этом режиме выбираются доступные чаты и студенты только этих групп. Чтобы охватить всех студентов, включая группы без чатов, выберите «В личные сообщения» → «Все студенты» и при необходимости включите отправку в чаты.</p>
      <p v-if="chatDataLoading" class="table-note">Загружаем доступные чаты и учебные группы…</p>
      <p v-if="chatDataError" class="field-error">{{ chatDataError }} <button type="button" class="btn btn-secondary" @click="ensureChatDataLoaded">Повторить</button></p>
      <p v-if="removedChatSelection" class="table-note">Исключённые или неподтверждённые учебные группы убраны из получателей этой рассылки.</p>
      <template v-if="chatSelectionMode !== 'import'">
      <div class="chat-filters">
        <CheckboxFilter :model-value="chatFilters.departments" :options="chatSubdivisionOptions"
          aria-label="Кафедры" all-label="Все кафедры" @update:model-value="updateChatFilter('departments', $event)" />
        <CheckboxFilter :model-value="chatFilters.levels" :options="chatLevelOptions"
          aria-label="Уровень образования" all-label="Все уровни" @update:model-value="updateChatFilter('levels', $event)" />
        <CheckboxFilter :model-value="chatFilters.courses" :options="chatCourseOptions"
          aria-label="Курсы" all-label="Все курсы" @update:model-value="updateChatFilter('courses', $event)" />
        <CheckboxFilter :model-value="chatFilters.directions" :options="chatDirectionOptions"
          aria-label="Направления" all-label="Все направления" @update:model-value="updateChatFilter('directions', $event)" />
        <label class="chat-search-field"><span>Поиск</span><input v-model="chatSearch" class="input" type="search" placeholder="Группа или чат" @input="onChatSearchInput" /></label>
      </div>
      <p class="table-note">Выберите кафедры, затем уровни образования, курсы и направления. Каждый следующий список учитывает предыдущий выбор; везде можно отметить несколько вариантов. Неподходящие галочки снимаются. Если список выбранного опустел, отметьте нужные варианты или «Все». Подходящие группы выбираются автоматически; лишние можно снять ниже.</p>
      <FilterResultsBar v-if="hasChatFilters || chatSearch" :count="chats.length" @reset="resetChatFilters" />
      <div v-if="chatSelectionMode === 'manual' && selectableChatGroups.length" class="selection-list">
        <label v-for="group in selectableChatGroups" :key="group.key" class="selection-row">
          <input type="checkbox" :disabled="!group.ids.length"
            :checked="group.ids.length > 0 && group.ids.every((id) => targetIds.includes(id))"
            :indeterminate="group.ids.some((id) => targetIds.includes(id)) && !group.ids.every((id) => targetIds.includes(id))"
            @change="toggleChatGroup(group.ids)" />
          <span class="selection-main"><strong>{{ group.title }}</strong><small>{{ [...new Set(group.channels)].join(' + ') || 'Нет доступных чатов' }}<template v-if="group.unavailable"> · недоступно чатов: {{ group.unavailable }}</template></small><small v-if="group.mailingEmail">Почта группы: {{ group.mailingEmail }}</small></span>
        </label>
      </div>
      <div v-else-if="chatSelectionMode === 'individual' && chats.length" class="selection-list">
        <label v-for="chat in chats" :key="chat.id" class="selection-row">
          <input type="checkbox" :checked="targetIds.includes(chat.id)" @change="toggleId(chat.id)" />
          <span class="selection-main"><strong>{{ chat.display_name || chat.name }}</strong><small>{{ chat.channel === 'telegram' ? 'Telegram' : 'MAX' }} · {{ chat.participants_count !== null ? `${chat.participants_count} участн.` : 'Количество участников неизвестно' }}<template v-if="chat.study_group_title"> · {{ chat.study_group_title }}</template><template v-if="chat.bot_status !== 'active'"> · бота нет в чате</template></small></span>
        </label>
      </div>
      <!-- Пустой список у куратора значит не «чатов нет вообще», а «бота нет ни в
           одной беседе моих групп»: выдача уже сужена его курируемыми группами. -->
      <EmptyState v-else :message="chatEmptyMessage" />
      </template>
      <template v-else>
        <div class="upload-row">
          <div>
            <strong>Excel-файл с учебными группами</strong>
            <p class="table-note">Первая непустая строка — заголовки. Обязателен столбец «Группа» или «Группы», до 1000 строк и 10 МБ.</p>
          </div>
          <label class="btn btn-secondary file-button">
            {{ chatImportLoading ? 'Обработка…' : 'Выбрать .xlsx' }}
            <input type="file" accept=".xlsx,.xlsm" :disabled="chatImportLoading" @change="onChatImportFile" />
          </label>
        </div>
        <p v-if="chatImportError" class="field-error">{{ chatImportError }}</p>
        <template v-if="chatImportResult">
          <div class="import-summary">
            <strong>{{ chatImportResult.filename }}</strong>
            <span>Найдено строк: {{ chatImportResult.summary.matched }}</span>
            <span>Сообщений: {{ chatPreviewSummary.total }}</span>
            <span v-if="chatImportResult.summary.unmatched">Не найдено: {{ chatImportResult.summary.unmatched }}</span>
            <span v-if="chatImportResult.summary.ambiguous">Неоднозначно: {{ chatImportResult.summary.ambiguous }}</span>
            <span v-if="chatImportResult.summary.unavailable">Недоступно: {{ chatImportResult.summary.unavailable }}</span>
            <span v-if="chatImportResult.summary.repeated_rows">Повторных строк: {{ chatImportResult.summary.repeated_rows }}</span>
            <span v-if="chatImportResult.summary.unavailable_chats">Недоступных чатов: {{ chatImportResult.summary.unavailable_chats }}</span>
          </div>
          <p v-if="customPlaceholders.length" class="table-note placeholder-line">
            Плейсхолдеры из таблицы:
            <code v-for="column in customPlaceholders" :key="column.key" :title="column.header">{{ '{' + column.key + '}' }}</code>
          </p>
          <div class="import-table-wrap">
            <table class="import-table">
              <thead><tr><th>Строка</th><th>Группа в файле</th><th>Результат</th><th></th></tr></thead>
              <tbody>
                <tr v-for="row in chatImportResult.rows" :key="row.row_number" :class="{ 'row-excluded': excludedChatRows.has(row.row_number) }">
                  <td>{{ row.row_number }}</td>
                  <td>{{ row.source_group || '—' }}</td>
                  <td><span :class="`import-status status-${row.status}`">{{ chatImportStatusLabel(row) }}</span></td>
                  <td>
                    <button v-if="row.status === 'matched'" type="button" class="btn-link-danger" @click="toggleImportedChatRow(row.row_number)">
                      {{ excludedChatRows.has(row.row_number) ? 'Вернуть' : 'Убрать' }}
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <p class="table-note">
            Каждая строка Excel отправляется отдельно во все доступные чаты группы в MAX и Telegram. Плейсхолдеры берутся из этой же строки.
          </p>
          <p v-if="chatImportResult.summary.unmatched || chatImportResult.summary.unavailable_chats" class="table-note warning-note">
            Не найденные группы и недоступные чаты пропускаются. Остальные чаты группы получат сообщение.
          </p>
        </template>
      </template>
      <label class="duplicate-toggle">
        <input v-model="groupChatPersonalMessages" type="checkbox" />
        Также отправить в личные сообщения MAX и Telegram студентам выбранных групп
      </label>
      <p class="table-note">С галочкой студенты добавятся к чатам в общий список и очередь. Каждый получит сообщение во все доступные ему мессенджеры. При включённой почте письмо уйдёт на адрес группы. Чат без привязки к учебной группе не добавляет студентов.</p>
    </div>

    <div v-else-if="targetType === 'role'" class="selection-section">
      <input v-model="optionSearch" class="input selection-search" type="search" placeholder="Поиск должности" />
      <div class="selection-list"><label v-for="role in visibleRoles" :key="role.id" class="selection-row"><input type="checkbox" :checked="targetIds.includes(role.id)" @change="toggleId(role.id)" /><span class="selection-main"><strong>{{ role.name }}</strong></span></label></div>
    </div>

    <div v-else-if="targetType === 'department'" class="selection-section">
      <input v-model="optionSearch" class="input selection-search" type="search" placeholder="Поиск кафедры" />
      <p v-if="audienceOptionsError" class="field-error">{{ audienceOptionsError }}</p>
      <div v-if="visibleDepartments.length" class="selection-list"><label v-for="item in visibleDepartments" :key="item.id" class="selection-row"><input type="checkbox" :checked="targetIds.includes(item.id)" @change="toggleId(item.id)" /><span class="selection-main"><strong>{{ item.short_name || item.name }}</strong><small>{{ item.name }}</small></span></label></div>
      <EmptyState v-else :message="audienceOptionsEmptyMessage" />
    </div>

    <div v-else-if="targetType === 'direction'" class="selection-section">
      <input v-model="optionSearch" class="input selection-search" type="search" placeholder="Поиск направления" />
      <p v-if="audienceOptionsError" class="field-error">{{ audienceOptionsError }}</p>
      <div v-if="visibleDirections.length" class="selection-list"><label v-for="item in visibleDirections" :key="item.id" class="selection-row"><input type="checkbox" :checked="targetIds.includes(item.id)" @change="toggleId(item.id)" /><span class="selection-main"><strong>{{ item.name }}</strong></span></label></div>
      <EmptyState v-else :message="audienceOptionsEmptyMessage" />
    </div>

    <div v-else-if="targetType === 'course'" class="selection-section">
      <p v-if="audienceOptionsError" class="field-error">{{ audienceOptionsError }}</p>
      <div v-if="courseOptions.length" class="selection-list"><label v-for="item in courseOptions" :key="item.id" class="selection-row"><input type="checkbox" :checked="targetIds.includes(item.id)" @change="toggleId(item.id)" /><span class="selection-main"><strong>{{ item.label }}</strong></span></label></div>
      <EmptyState v-else :message="audienceOptionsEmptyMessage" />
    </div>

    <div v-else-if="targetType === 'study_group'" class="selection-section">
      <div class="typeahead">
        <input v-model="groupQuery" class="input" placeholder="Начните вводить название группы" autocomplete="off" @focus="groupMenuOpen = true" @input="groupMenuOpen = true" @blur="closeGroupMenuSoon" />
        <ul v-if="groupMenuOpen && groupSuggestions.length" class="typeahead-menu"><li v-for="group in groupSuggestions" :key="group.id" @mousedown.prevent="addGroup(group.id)"><span>{{ group.title }}</span><small v-if="group.course != null">{{ courseLabel(group.course) }}</small></li></ul>
      </div>
      <p v-if="audienceOptionsError" class="field-error">{{ audienceOptionsError }}</p>
      <!-- Подсказка сужена до групп автора: у куратора это его курируемые. -->
      <p v-else-if="!audienceOptions.study_groups.length" class="table-note">{{ audienceOptionsEmptyMessage }}</p>
      <div v-if="selectedGroups.length" class="selected-table"><div v-for="group in selectedGroups" :key="group.id" class="selected-row"><span>{{ group.title }}</span><button type="button" class="btn-link-danger" @click="toggleId(group.id)">Убрать</button></div></div>
      <p v-else class="table-note groups-empty-note">Группы пока не выбраны.</p>
    </div>

    <div v-else-if="targetType === 'search'" class="selection-section">
      <textarea v-model="searchText" class="input" rows="4" placeholder="ФИО — по одному в строке (можно и название группы)"></textarea>
      <div class="search-actions"><button class="btn btn-secondary" type="button" :disabled="searchLoading" @click="runSearch">{{ searchLoading ? 'Поиск…' : 'Найти получателей' }}</button><span class="table-note">Выбрано групп: {{ foundGroups.length }}, людей: {{ foundPeople.length }}</span></div>
      <p v-if="searchError" class="field-error">{{ searchError }}</p>
      <div v-if="foundGroups.length || foundPeople.length" class="selected-table">
        <div v-for="group in foundGroups" :key="`group-${group.id}`" class="selected-row"><span><strong>{{ group.title }}</strong><small>Учебная группа</small></span><button type="button" class="btn-link-danger" @click="foundGroups = foundGroups.filter((item) => item.id !== group.id)">Убрать</button></div>
        <div v-for="person in foundPeople" :key="`person-${person.id}`" class="selected-row"><span><strong>{{ person.full_name }}</strong><small>{{ messengerNote(person) }}</small></span><button type="button" class="btn-link-danger" @click="foundPeople = foundPeople.filter((item) => item.id !== person.id)">Убрать</button></div>
      </div>
      <p v-if="unmatched.length" class="field-error">Не найдено: {{ unmatched.join(', ') }}</p>
      <EmptyState v-if="searchRan && !foundGroups.length && !foundPeople.length" message="Совпадений не найдено" />
    </div>

    <div v-else-if="targetType === 'import'" class="selection-section import-section">
      <div class="upload-row">
        <div><strong>Excel-файл с получателями</strong><p class="table-note">Первая строка — заголовки. Обязателен столбец «ФИО», до 1000 строк и 10 МБ.</p></div>
        <label class="btn btn-secondary file-button">{{ importLoading ? 'Обработка…' : 'Выбрать .xlsx' }}<input type="file" accept=".xlsx,.xlsm" :disabled="importLoading" @change="onImportFile" /></label>
      </div>
      <p v-if="importError" class="field-error">{{ importError }}</p>
      <template v-if="importResult">
        <div class="import-summary"><strong>{{ importResult.filename }}</strong><span>Найдено: {{ importResult.summary.matched }}</span><span v-if="importResult.summary.unmatched">Не найдено: {{ importResult.summary.unmatched }}</span><span v-if="importResult.summary.ambiguous">Неоднозначно: {{ importResult.summary.ambiguous }}</span><span v-if="importResult.summary.duplicate">Дубли: {{ importResult.summary.duplicate }}</span></div>
        <template v-if="deliveryMode === 'direct'">
          <label class="duplicate-toggle">
            <input
              type="checkbox"
              :checked="duplicateExcelRows"
              @change="setDuplicateExcelRows(($event.target as HTMLInputElement).checked)"
            />
            Отправлять повторные строки из Excel
          </label>
          <p class="table-note">Каждая строка Excel станет отдельным персональным сообщением во все привязанные мессенджеры получателя. Плейсхолдеры берутся из той же строки.</p>
          <p v-if="duplicateImportSummary" class="table-note">
            Строк к отправке: {{ duplicateImportSummary.total }}<template v-if="duplicateImportSummary.duplicates">; {{ duplicateImportSummary.duplicates }} — повторные строки</template>. Если привязаны MAX и Telegram, каждое сообщение уйдёт в оба.
          </p>
        </template>
        <p v-if="customPlaceholders.length" class="table-note placeholder-line">Плейсхолдеры из таблицы: <code v-for="column in customPlaceholders" :key="column.key" :title="column.header">{{ '{' + column.key + '}' }}</code></p>
        <div class="import-table-wrap">
          <table class="import-table">
            <thead><tr><th>Строка</th><th>ФИО в файле</th><th>Результат</th><th></th></tr></thead>
            <tbody>
              <tr
                v-for="row in importResult.rows"
                :key="row.row_number"
                :class="{ 'row-excluded': duplicateExcelRows && excludedImportRows.has(row.row_number) }"
              >
                <td>{{ row.row_number }}</td>
                <td>{{ row.source_name || '—' }}</td>
                <td><span :class="`import-status status-${row.status}`">{{ importRowStatusLabel(row) }}</span></td>
                <td>
                  <button
                    v-if="row.status === 'matched' && row.profile && !duplicateExcelRows"
                    type="button"
                    class="btn-link-danger"
                    @click="removeImportedProfile(row.profile.id)"
                  >Убрать</button>
                  <button
                    v-else-if="duplicateExcelRows && (row.status === 'matched' || row.status === 'duplicate') && row.profile"
                    type="button"
                    class="btn-link-danger"
                    @click="toggleImportedRow(row.row_number)"
                  >
                    {{ excludedImportRows.has(row.row_number) ? 'Вернуть' : 'Убрать' }}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-if="importResult.summary.unmatched || importResult.summary.ambiguous" class="table-note warning-note">В рассылку попадут только однозначно найденные получатели. Исправьте ФИО в файле и загрузите его повторно, чтобы добавить остальные строки.</p>
      </template>
    </div>

    <div v-if="deliveryMode === 'direct' && auth.canViewChats && canGroup" class="selection-section">
      <label class="duplicate-toggle"><input v-model="additionalGroupChats" type="checkbox" />Также отправить в доступные чаты выбранных учебных групп в MAX и Telegram</label>
      <p class="table-note">Личные сообщения и почта сохраняют всю выбранную аудиторию, включая студентов групп без доступного чата.</p>
      <p v-if="additionalGroupChats" class="table-note">В групповых чатах используются общий текст и данные группы. Личные поля студента и значения его строки Excel в чат не подставляются: на их месте будет пустой текст.</p>
      <p v-if="sendToGroupChats && !groupChatPersonalMessages" class="table-note">В этом старом черновике чаты заменяют личные сообщения. Включите галочку выше, чтобы добавить чаты и сохранить личные сообщения.</p>
    </div>
    <div class="audience-preview">
      <div class="preview-line"><strong>Итого</strong><LoadingSpinner v-if="previewLoading" /><template v-else-if="preview"><span>{{ deliveryMode === 'chat' ? (groupChatPersonalMessages ? 'чатов и студентов:' : chatSelectionMode === 'import' ? 'сообщений:' : 'выбрано чатов:') : '' }} {{ preview.summary.total }} {{ deliveryMode === 'chat' ? '' : 'получателей' }}</span><span class="preview-ok">доставим: {{ preview.summary.deliverable }}</span><span v-if="preview.summary.undeliverable" class="preview-warning">{{ deliveryMode === 'chat' ? 'недоступно' : 'без мессенджера' }}: {{ preview.summary.undeliverable }}</span></template></div>
      <template v-if="deliveryMode === 'chat' && groupChatPersonalMessages && preview">
        <p class="table-note">Чатов: {{ preview.summary.conversation_total || 0 }} · Студентов с мессенджерами: {{ preview.summary.student_total || 0 }}. Студент с MAX и Telegram считается одним получателем и получит два сообщения.</p>
        <div v-if="preview.sample.length" class="selection-list">
          <div v-for="(recipient, index) in preview.sample" :key="index" class="selected-row">
            <span><strong>{{ recipient.full_name }}</strong><small>{{ recipient.recipient_type === 'conversation' ? `Чат · ${recipient.channel === 'telegram' ? 'Telegram' : 'MAX'}` : ['Личные сообщения', recipient.max_user_id != null ? 'MAX' : '', recipient.telegram_user_id != null ? 'Telegram' : ''].filter(Boolean).join(' · ') }}<template v-if="recipient.source_row_number != null"> · строка Excel {{ recipient.source_row_number }}</template></small></span>
          </div>
        </div>
      </template>
      <p v-if="previewError" class="field-error">{{ previewError }}</p><p v-else-if="!ready" class="table-note">Сделайте конкретный выбор, чтобы увидеть число получателей.</p>
    </div>
  </div>
</template>

<style scoped>
.audience-picker { display: grid; gap: 18px; }
.audience-flow { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }
.flow-field { display: grid; align-content: start; gap: 7px; }
.flow-label { display: flex; align-items: center; gap: 8px; font-weight: 700; }
.flow-label b { display: inline-grid; place-items: center; width: 22px; height: 22px; border-radius: 50%; background: var(--accent-soft); color: var(--accent-strong); font-size: .78rem; }
.selection-section { border-top: 1px solid var(--border); padding-top: 16px; }
.selection-search { margin-bottom: 10px; }
/* Поиск и три фильтра чатов в одну строку; на узком экране — друг под другом. */
.chat-search-field { display: grid; gap: 5px; min-width: 0; grid-column: 1 / -1; }
.chat-search-field > span { font-size: 0.85rem; font-weight: 600; color: var(--muted); }
.chat-filters { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); align-items: end; gap: 8px; margin-bottom: 10px; }
.selection-list { max-height: 290px; overflow-y: auto; border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--surface); }
.selection-row { display: flex; align-items: center; gap: 12px; min-height: 48px; padding: 9px 12px; border-bottom: 1px solid var(--border); cursor: pointer; }
.selection-row:last-child { border-bottom: 0; }
.selection-row:hover { background: var(--surface-muted); }
/* Отмеченная строка подсвечивается целиком: в длинном списке искать глазами
   галочку чекбокса тяжело. */
.selection-row:has(input:checked) { background: var(--accent-ghost); }
.selection-row:has(input:checked) strong { color: var(--heading); }
.selection-row input { width: 17px; height: 17px; accent-color: var(--accent); flex: 0 0 auto; }
.selection-main { display: grid; gap: 2px; min-width: 0; }
.selection-main strong { font-size: .9rem; }
.selection-main small, .selected-row small { color: var(--text-muted); font-size: .78rem; }
.typeahead { position: relative; }
.typeahead-menu { position: absolute; z-index: 20; inset: calc(100% + 4px) 0 auto; max-height: 260px; overflow-y: auto; margin: 0; padding: 4px; list-style: none; border: 1px solid var(--border); border-radius: var(--radius-md); background: var(--surface); box-shadow: var(--shadow-strong); }
.typeahead-menu li { display: flex; justify-content: space-between; gap: 12px; padding: 8px 10px; border-radius: var(--radius-sm); cursor: pointer; }
.typeahead-menu li:hover { background: var(--accent-ghost); }
.typeahead-menu small { color: var(--text-muted); }
.selected-table { margin-top: 10px; border: 1px solid var(--border); border-radius: var(--radius-md); overflow: hidden; }
/* Тот же отступ от поля ввода, что и у заполненного .selected-table выше:
   без явного margin-top подпись «Группы пока не выбраны» слипалась с полем
   ввода — на неё не распространялся gap соседних грид/флекс-контейнеров. */
.groups-empty-note { margin-top: 10px; }
.selected-row { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 9px 12px; border-bottom: 1px solid var(--border); }
.selected-row:last-child { border-bottom: 0; }
.selected-row > span { display: grid; gap: 2px; }
.btn-link-danger { padding: 2px 0; border: 0; background: transparent; color: var(--danger); cursor: pointer; font: inherit; font-size: .82rem; }
.search-actions { display: flex; align-items: center; gap: 12px; margin-top: 9px; }
.field-error { margin: 8px 0 0; color: var(--danger); font-size: .84rem; }
.upload-row { display: flex; align-items: center; justify-content: space-between; gap: 18px; padding: 14px; border: 1px dashed var(--border-strong); border-radius: var(--radius-md); }
.upload-row p { margin: 4px 0 0; }
.file-button { position: relative; flex: 0 0 auto; overflow: hidden; cursor: pointer; }
.file-button input { position: absolute; inline-size: 1px; block-size: 1px; opacity: 0; }
.import-summary { display: flex; flex-wrap: wrap; gap: 10px 18px; margin-top: 14px; }
.duplicate-toggle { display: flex; align-items: center; gap: 8px; margin-top: 12px; font-weight: 600; cursor: pointer; }
.duplicate-toggle input { width: 17px; height: 17px; accent-color: var(--accent); }
.placeholder-line { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.placeholder-line code { color: var(--accent-strong); }
.import-table-wrap { max-height: 310px; overflow: auto; margin-top: 10px; border: 1px solid var(--border); border-radius: var(--radius-md); }
.import-table { width: 100%; border-collapse: collapse; font-size: .84rem; }
.import-table th, .import-table td { padding: 8px 10px; border-bottom: 1px solid var(--border); text-align: left; }
.import-table th { position: sticky; top: 0; background: var(--surface-muted); z-index: 1; }
.import-status { font-weight: 600; }
.status-matched { color: var(--success); }
.status-unmatched, .status-ambiguous, .status-unavailable { color: var(--danger); }
.status-duplicate { color: var(--text-muted); }
.row-excluded { opacity: .58; }
.warning-note { color: var(--text-muted); }
.audience-preview { padding-top: 14px; border-top: 1px solid var(--border); }
.preview-line { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 16px; }
.preview-ok { color: var(--success); }
.preview-warning { color: var(--danger); }
@media (max-width: 900px) { .chat-filters { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 720px) { .audience-flow { grid-template-columns: 1fr; } .chat-filters { grid-template-columns: 1fr; } .upload-row, .search-actions { align-items: stretch; flex-direction: column; } }
</style>
