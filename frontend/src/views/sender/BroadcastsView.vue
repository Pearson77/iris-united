<script setup lang="ts">
import { isDepartmentType } from "@/api/subdivisions"
import { computed, onMounted, ref, watch } from "vue"
import { useRouter } from "vue-router"
import { useBroadcastsStore } from "@/stores/broadcasts"
import { useToast } from "@/composables/useToast"
import { useAuthStore } from "@/stores/auth"
import { useStructureStore } from "@/stores/structure"
import { useQuerySync } from "@/composables/useQuerySync"
import { useAutoRefresh } from "@/composables/useAutoRefresh"
import { useBroadcastAuthors } from "@/composables/useBroadcastAuthors"
import RowActions from "@/components/ui/RowActions.vue"
import PersonLink from "@/components/ui/PersonLink.vue"
import PageHeader from "@/components/ui/PageHeader.vue"
import TabNav from "@/components/ui/TabNav.vue"
import FilterBar from "@/components/ui/FilterBar.vue"
import FilterResultsBar from "@/components/ui/FilterResultsBar.vue"
import SelectMenu, { type SelectOption } from "@/components/ui/SelectMenu.vue"
import DatePicker from "@/components/ui/DatePicker.vue"
import DataTable, { type Column } from "@/components/ui/DataTable.vue"
import ErrorBanner from "@/components/ErrorBanner.vue"
import type { BroadcastListItem } from "@/types"
import { formatDateTime } from "@/utils/datetime"
import { broadcastStatusClass, broadcastStatusLabel } from "@/utils/broadcastStatus"

const router = useRouter()
const store = useBroadcastsStore()
const auth = useAuthStore()
const structure = useStructureStore()
// Ошибки действий показываем уведомлением в правом нижнем углу — страница
// при этом остаётся на месте, а баннер вверху резервируем за ошибками загрузки.
const toast = useToast()

const canSeeAll = computed(() => auth.canViewAllBroadcasts)

// Состояние фильтров синхронизируется с URL.
const tab = ref(canSeeAll.value ? "all" : "mine")
const search = ref("")
const statusFilter = ref("")
const subdivisionFilter = ref("")
const authorFilter = ref("")
const dateFrom = ref("")
const dateTo = ref("")
const page = ref("1")
const size = ref("25")
const PAGE_SIZE_OPTIONS = [10, 25, 50]
useQuerySync({ tab, search, statusFilter, subdivisionFilter, authorFilter, dateFrom, dateTo, page, size })
if (tab.value === "all" && !canSeeAll.value) tab.value = "mine"

const error = ref("")
const duplicatingId = ref<number | null>(null)
const broadcasts = computed(() => store.broadcasts)
const total = computed(() => store.broadcastTotal)
const loading = computed(() => store.listLoading && !store.hasLoadedList)
const hasActiveFilters = computed(() => Boolean(
  search.value.trim()
  || statusFilter.value
  || subdivisionFilter.value
  || authorFilter.value
  || dateFrom.value
  || dateTo.value,
))
// Счётчик на кнопке «Фильтры» телефона — поиск в него не входит, он стоит на виду.
const activeFilterCount = computed(
  () => [statusFilter, subdivisionFilter, authorFilter, dateFrom, dateTo].filter((f) => f.value).length,
)

// Размер страницы из URL/селектора; неизвестные значения нормализуем к 25.
const pageSize = computed(() => {
  const n = Number(size.value)
  return PAGE_SIZE_OPTIONS.includes(n) ? n : 25
})
const pageNum = computed(() => Math.max(1, Number(page.value) || 1))

const TARGET_TYPE_LABELS: Record<string, string> = {
  all_employees: "Все сотрудники",
  role: "По роли",
  person: "Конкретные люди",
  all_students: "Все студенты",
  all_entrants: "Все абитуриенты",
  direction: "По направлению",
  department: "По кафедре",
  study_group: "По группе",
}

const statusOptions: SelectOption<string>[] = [
  { value: "", label: "Все статусы" },
  { value: "draft", label: "Черновик" },
  { value: "scheduled", label: "Запланирована" },
  { value: "queued", label: "В очереди" },
  { value: "sending", label: "Отправляется" },
  { value: "sent", label: "Отправлено" },
  { value: "partial_failed", label: "Частично с ошибками" },
  { value: "skipped", label: "Пропущена по правилам аудитории" },
  { value: "failed", label: "Ошибка" },
  { value: "cancelled", label: "Отменена" },
  { value: "revoked", label: "Отозвана" },
]

const subdivisionOptions = computed<SelectOption<string>[]>(() => [
  { value: "", label: "Все кафедры" },
  ...structure.subdivisions
    .filter((s) => isDepartmentType(s.type))
    .map((s) => ({ value: String(s.id), label: s.name })),
])

// Имена авторов для колонки «Автор» — она есть только на вкладке «Все рассылки»,
// поэтому справочник грузим лишь тем, кому эта вкладка доступна.
const { ensureAuthorNames, authorLabel, authorName } = useBroadcastAuthors()

// Список авторов собираем из загруженных рассылок (без отдельного запроса).
const authorOptions = computed<SelectOption<string>[]>(() => {
  const seen = new Map<number, string>()
  for (const b of broadcasts.value) {
    if (b.created_by_id != null && !seen.has(b.created_by_id)) seen.set(b.created_by_id, authorLabel(b))
  }
  return [{ value: "", label: "Все авторы" }, ...[...seen].map(([id, name]) => ({ value: String(id), label: name }))]
})

function statusLabel(status: string) {
  return broadcastStatusLabel(status)
}
function statusClass(status: string) {
  return broadcastStatusClass(status)
}

const columns = computed<Column<BroadcastListItem>[]>(() => {
  // На телефоне карточка рассылки — заголовок, статус, получатели и даты; тип
  // аудитории и автор видны в самой рассылке.
  const cols: Column<BroadcastListItem>[] = [
    { key: "title", label: "Заголовок", mobile: "primary" },
    { key: "status", label: "Статус", width: "14%" },
    { key: "audience", label: "Аудитория", mobile: "hidden" },
  ]
  if (tab.value === "all") cols.push({ key: "author", label: "Автор", width: "14%", mobile: "hidden" })
  cols.push({ key: "target_count", label: "Получателей", width: "10%" })
  cols.push({ key: "created", label: "Создана", width: "13%" })
  cols.push({ key: "sent", label: "Отправлена", width: "13%" })
  return cols
})

async function load(silent = false) {
  if (!silent) error.value = ""
  if (tab.value === "all" && !canSeeAll.value) tab.value = "mine"
  try {
    if (canSeeAll.value) {
      await structure.ensureSubdivisionsLoaded()
      void ensureAuthorNames()
    }
    await store.loadBroadcasts({
      scope: tab.value === "all" ? "all" : "mine",
      // Личные диалоги живут в своей вкладке и в списке рассылок не показываются.
      search: search.value || null,
      status: statusFilter.value || null,
      subdivision_id: subdivisionFilter.value ? Number(subdivisionFilter.value) : null,
      author_id: authorFilter.value ? Number(authorFilter.value) : null,
      date_from: dateFrom.value ? new Date(dateFrom.value).toISOString() : null,
      date_to: dateTo.value ? new Date(dateTo.value).toISOString() : null,
      limit: pageSize.value,
      offset: (pageNum.value - 1) * pageSize.value,
    }, silent)
    error.value = ""
  } catch (e) {
    if (!silent) error.value = e instanceof Error ? e.message : "Не удалось загрузить рассылки"
  }
}

function resetFilters() {
  search.value = ""
  statusFilter.value = ""
  subdivisionFilter.value = ""
  authorFilter.value = ""
  dateFrom.value = ""
  dateTo.value = ""
}

// Три вкладки по новым грантам. «Все» доступна и unit-, и global-читателю: бэкенд
// сам ограничит выдачу тем, до чего читатель дотягивается, поэтому для заведующего
// кафедрой это де-факто «рассылки моих подразделений».
const tabs = computed(() => {
  const list = [{ key: "mine", label: "Мои рассылки" }]
  if (canSeeAll.value) {
    list.unshift({ key: "all", label: auth.canViewAllBroadcasts && auth.can("broadcasts.view.global") ? "Все рассылки" : "Рассылки подразделения" })
  }
  return list
})

// Смена вкладки/фильтров — всегда возвращаемся на первую страницу. Если мы уже на
// ней, грузим сразу; иначе сброс page сам инициирует загрузку через watch ниже.
watch([tab, search, statusFilter, subdivisionFilter, authorFilter, dateFrom, dateTo], () => {
  if (pageNum.value !== 1) page.value = "1"
  else void load()
})

// Навигация по страницам / смена размера страницы.
watch([page, size], () => void load())

async function duplicate(id: number) {
  if (duplicatingId.value !== null) return
  error.value = ""
  duplicatingId.value = id
  try {
    const newId = await store.copyBroadcast(id)
    router.push("/communications/broadcasts/" + newId)
  } catch (e) {
    toast.error(e instanceof Error ? e.message : "Не удалось создать копию рассылки")
  } finally {
    duplicatingId.value = null
  }
}

onMounted(() => {
  void load()
})
useAutoRefresh(() => load(true), { intervalMs: 30_000 })
</script>

<template>
  <div class="page">
    <PageHeader title="Рассылки">
      <template #actions>
        <button class="btn btn-primary" type="button" @click="router.push('/communications/broadcasts/new')">
          Создать рассылку
        </button>
      </template>
    </PageHeader>

    <TabNav v-if="tabs.length > 1" v-model="tab" :tabs="tabs" />

    <FilterBar
      v-model:search="search"
      search-placeholder="Поиск по заголовку и тексту"
      :active-count="activeFilterCount"
    >
      <label class="field filter-field">
        <span class="field-label sr-only">Статус</span>
        <SelectMenu v-model="statusFilter" :options="statusOptions" aria-label="Статус" placeholder="Все статусы" />
      </label>
      <template v-if="tab === 'all'">
        <label class="field filter-field">
          <span class="field-label sr-only">Кафедра</span>
          <SelectMenu v-model="subdivisionFilter" :options="subdivisionOptions" aria-label="Кафедра" placeholder="Все кафедры" />
        </label>
        <label class="field filter-field">
          <span class="field-label sr-only">Автор</span>
          <SelectMenu v-model="authorFilter" :options="authorOptions" aria-label="Автор" placeholder="Все авторы" />
        </label>
        <label class="field filter-field">
          <span class="field-label sr-only">С даты</span>
          <DatePicker v-model="dateFrom" aria-label="С даты" placeholder="С даты" />
        </label>
        <label class="field filter-field">
          <span class="field-label sr-only">По дату</span>
          <DatePicker v-model="dateTo" aria-label="По дату" placeholder="По дату" />
        </label>
      </template>
    </FilterBar>

    <FilterResultsBar v-if="hasActiveFilters" :count="total" @reset="resetFilters" />

    <ErrorBanner v-if="error" :message="error" @retry="load" />

    <DataTable
      :columns="columns"
      :rows="broadcasts"
      :loading="loading"
      :page="pageNum"
      :page-size="pageSize"
      :page-size-options="PAGE_SIZE_OPTIONS"
      :total="total"
      empty-message="Рассылки не найдены"
      clickable
      @update:page="(p) => (page = String(p))"
      @update:page-size="(s) => { size = String(s); page = '1' }"
      @row-click="(b) => router.push('/communications/broadcasts/' + b.id)"
    >
      <template #cell-title="{ row }">
        <span class="table-link">{{ row.title || "—" }}</span>
        <span v-if="row.recurrence_id" class="chip" style="margin-left: 6px">из шаблона</span>
      </template>
      <template #cell-status="{ row }">
        <span :class="statusClass(row.status)">{{ statusLabel(row.status) }}</span>
      </template>
      <template #cell-audience="{ row }">
        <span class="table-note">
          {{ TARGET_TYPE_LABELS[row.target_type ?? ""] ?? row.target_summary ?? "—" }}
        </span>
      </template>
      <template #cell-author="{ row }">
        <PersonLink v-if="authorName(row)" :name="authorName(row)" :profile-id="row.created_by_id" short />
        <span v-else class="table-note broadcast-author">{{ authorLabel(row) }}</span>
      </template>
      <template #cell-target_count="{ row }"><span class="table-note">{{ row.target_count }}</span></template>
      <template #cell-created="{ row }"><span class="table-note">{{ formatDateTime(row.created_at) }}</span></template>
      <!-- Ещё не ушедшая запланированная рассылка показывает, когда уйдёт, — иначе
           после удаления столбца «Запланирована» это время было бы негде увидеть. -->
      <template #cell-sent="{ row }">
        <span v-if="row.sent_at" class="table-note">{{ formatDateTime(row.sent_at) }}</span>
        <span v-else-if="row.scheduled_at" class="table-note scheduled-hint" title="Запланированное время отправки">
          план: {{ formatDateTime(row.scheduled_at) }}
        </span>
        <span v-else class="table-note">—</span>
      </template>
      <template #actions="{ row }">
        <RowActions :title="`Действия: ${row.title}`" icon="more-vertical" :actions="[
          { label: 'Открыть', onSelect: () => router.push('/communications/broadcasts/' + row.id) },
          { label: duplicatingId === row.id ? 'Копирование…' : 'Дублировать', disabled: duplicatingId !== null, onSelect: () => duplicate(row.id) },
        ]" />
      </template>
    </DataTable>
  </div>
</template>

<style scoped>
/* Фильтры дат могут быть уже полей выбора шириной 180 пикселей. */
.filter-field:has(.date-picker) {
  min-width: 150px;
}
/* Кнопки действий строки — всегда в одну строку, без переноса. */
.broadcast-author { overflow-wrap: normal; word-break: normal; }
.scheduled-hint { font-style: italic; }
</style>
