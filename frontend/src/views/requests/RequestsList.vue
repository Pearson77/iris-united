<script setup lang="ts">
import { computed, onActivated, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  listRequests,
  type RequestFilters,
  type RequestStatus,
  type RequestSummary,
} from '@/api/requests'
import { HttpError } from '@/api/errors'
import { useCan } from '@/composables/useCan'
import { useQuerySync } from '@/composables/useQuerySync'
import PageHeader from '@/components/ui/PageHeader.vue'
import FilterBar from '@/components/ui/FilterBar.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import DatePicker from '@/components/ui/DatePicker.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import PersonLink from '@/components/ui/PersonLink.vue'
import RequestStatusTag from './RequestStatusTag.vue'
import { formatDateTime } from './requestFormat'

// Список заявок для двух экранов раздела: «Мои заявки» (свои у каждого) и
// очередь рассмотрения одного вида заявок (все заявки этого вида — для тех, у
// кого есть право рассматривать). Экраны — разные компоненты-страницы поверх
// этого списка: под <KeepAlive> у каждого своё состояние фильтров.
const props = defineProps<{
  mode: 'mine' | 'review'
  /** Вид заявок очереди рассмотрения; в «Моих» — не задан, фильтр по виду открыт. */
  reviewType?: string
  title: string
  description: string
}>()

const router = useRouter()
const can = useCan()

// Заявки на обмен баллов рассматривает и тот, кто выдаёт призы, без общего права.
const canReviewHere = computed(() =>
  props.reviewType === 'appeal' ? can.canReviewAppeals() :
  props.reviewType === 'prize_exchange' ? can.canReviewPrizeRequests() : can.canManageRequests(),
)
const review = computed(() => props.mode === 'review' && canReviewHere.value)

const rows = ref<RequestSummary[]>([])
const total = ref(0)
const counts = ref<Partial<Record<RequestStatus, number>>>({})
const loading = ref(false)
const error = ref('')

const search = ref('')
const status = ref('')
const type = ref('')
const author = ref('')
const from = ref('')
const to = ref('')
const page = ref('1')
const size = ref('25')
const PAGE_SIZE_OPTIONS = [10, 25, 50]
useQuerySync({ q: search, status, type, author, from, to, page, size })

const pageSize = computed(() => {
  const value = Number(size.value)
  return PAGE_SIZE_OPTIONS.includes(value) ? value : 25
})
const pageNum = computed(() => Math.max(1, Number(page.value) || 1))
const filters = [search, status, type, author, from, to]
watch(filters, () => {
  page.value = '1'
})

const activeFilters = computed(
  () => [status.value, review.value ? author.value : type.value, from.value, to.value].filter(Boolean).length,
)

function resetFilters() {
  search.value = ''
  status.value = ''
  type.value = ''
  author.value = ''
  from.value = ''
  to.value = ''
}

const STATUS_LABELS: Array<[RequestStatus, string]> = [
  ['pending', 'В ожидании'],
  ['in_progress', 'В работе'],
  ['done', 'Выполнено'],
  ['cancelled', 'Отменено'],
]

// Счётчик рядом со статусом — сколько заявок в нём под остальными фильтрами:
// рассматривающему видно, сколько ждёт, не перебирая статусы по одному.
const statusOptions = computed<SelectOption<string>[]>(() => [
  { value: '', label: 'Все статусы' },
  ...STATUS_LABELS.map(([value, label]) => {
    const count = counts.value[value]
    return { value, label: count ? `${label} · ${count}` : label }
  }),
])

const typeOptions: SelectOption<string>[] = [
  { value: '', label: 'Все виды' },
  { value: 'appeal', label: 'Обращение студента' },
  { value: 'news', label: 'Публикация новости' },
  { value: 'prize_exchange', label: 'Обмен баллов на приз' },
]

const authorOptions: SelectOption<string>[] = [
  { value: '', label: 'Все авторы' },
  { value: 'employee', label: 'Сотрудники' },
  { value: 'student', label: 'Студенты' },
]

const columns = computed<Column<RequestSummary>[]>(() => [
  { key: 'id', label: '№', width: '70px', mobile: 'hidden' },
  { key: 'title', label: 'Заявка', mobile: 'primary' },
  ...(!review.value ? [{ key: 'type_title', label: 'Вид', width: '180px' }] : []),
  ...(review.value ? [{ key: 'author_name', label: 'Автор', width: '200px' }] : []),
  { key: 'status', label: 'Статус', width: '140px' },
  { key: 'created_at', label: 'Подана', width: '150px' },
])

const emptyMessage = computed(() => {
  if (activeFilters.value || search.value.trim()) return 'Под выбранные фильтры заявок нет'
  return review.value ? 'Заявок пока нет' : 'Вы ещё не подавали заявок'
})

async function load() {
  loading.value = true
  error.value = ''
  const query: RequestFilters = {
    scope: review.value ? 'all' : 'mine',
    status: status.value as RequestFilters['status'],
    type: review.value ? props.reviewType : type.value,
    author_kind: review.value ? (author.value as RequestFilters['author_kind']) : '',
    search: search.value,
    created_from: from.value,
    created_to: to.value,
    limit: pageSize.value,
    offset: (pageNum.value - 1) * pageSize.value,
  }
  try {
    const response = await listRequests(query)
    rows.value = response.items
    total.value = response.total
    counts.value = response.status_counts
  } catch (err) {
    error.value = err instanceof HttpError ? err.message : 'Не удалось загрузить заявки'
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch([...filters, page, size], load)

// Страница живёт под <KeepAlive>: после карточки, где сменили статус или
// отозвали заявку, список иначе показал бы старое.
let activatedOnce = false
onActivated(() => {
  if (!activatedOnce) {
    activatedOnce = true
    return
  }
  void load()
})

function open(row: RequestSummary) {
  router.push({ name: 'request-detail', params: { id: row.id } })
}
</script>

<template>
  <div class="page">
    <PageHeader :title="title" :description="description">
      <template v-if="!review" #actions>
        <RouterLink :to="{ name: 'request-create' }" class="btn btn-primary">
          <Icon name="plus" :size="16" /> Подать заявку
        </RouterLink>
      </template>
    </PageHeader>

    <ErrorBanner v-if="error" :message="error" @retry="load" />

    <FilterBar
      class="request-filters"
      v-model:search="search"
      :search-placeholder="review ? 'Номер, заголовок, автор...' : 'Номер или заголовок...'"
      :active-count="activeFilters"
    >
      <label class="field filter-field">
        <span class="field-label sr-only">Статус</span>
        <SelectMenu v-model="status" :options="statusOptions" aria-label="Статус" />
      </label>
      <label v-if="!review" class="field filter-field request-kind-filter">
        <span class="field-label sr-only">Вид заявки</span>
        <SelectMenu v-model="type" :options="typeOptions" aria-label="Вид заявки" />
      </label>
      <label v-if="review" class="field filter-field">
        <span class="field-label sr-only">Автор</span>
        <SelectMenu v-model="author" :options="authorOptions" aria-label="Автор" />
      </label>
      <label class="field filter-field request-date-filter">
        <span class="field-label sr-only">Подана с</span>
        <DatePicker v-model="from" placeholder="Подана с" aria-label="Подана с" :max="to || undefined" />
      </label>
      <label class="field filter-field request-date-filter">
        <span class="field-label sr-only">Подана по</span>
        <DatePicker v-model="to" placeholder="Подана по" aria-label="Подана по" :min="from || undefined" />
      </label>
    </FilterBar>

    <DataTable
      class="request-table"
      :columns="columns"
      :rows="rows"
      row-key="id"
      :loading="loading"
      clickable
      :empty-message="emptyMessage"
      :page="pageNum"
      :page-size="pageSize"
      :total="total"
      :page-size-options="PAGE_SIZE_OPTIONS"
      @row-click="open"
      @update:page="(value: number) => (page = String(value))"
      @update:page-size="(value: number) => (size = String(value))"
    >
      <template #cell-id="{ row }">
        <span class="numeric muted">№&nbsp;{{ row.id }}</span>
      </template>

      <template #cell-title="{ row }">
        <div class="request-title" :title="row.title">{{ row.title }}</div>
      </template>

      <template #cell-author_name="{ row }">
        <PersonLink
          :name="row.author_name"
          :profile-id="row.author_profile_id"
          :kind="row.author_kind === 'student' ? 'student' : 'employee'"
          short
          avatar
        />
      </template>

      <template #cell-status="{ row }">
        <RequestStatusTag :status="row.status" :title="row.status_title" />
      </template>

      <template #cell-created_at="{ row }">
        <span class="numeric">{{ formatDateTime(row.created_at) }}</span>
      </template>
    </DataTable>

    <div v-if="!loading && !error && !rows.length && (activeFilters || search)" class="reset-row">
      <button type="button" class="btn btn-secondary" @click="resetFilters">Сбросить фильтры</button>
    </div>
  </div>
</template>

<style scoped>
.request-filters :deep(.filter-search) {
  flex: 1 1 280px;
}

.request-filters :deep(.filter-controls) {
  flex: 0 1 auto;
  display: grid;
  grid-template-columns: 144px 176px 128px 128px;
  gap: 10px;
}

.filter-field {
  min-width: 0;
}

.request-date-filter :deep(.date-picker),
.request-date-filter :deep(.date-picker-trigger) {
  width: 100%;
  min-width: 0;
}

.request-date-filter :deep(.date-picker-trigger) {
  padding-left: 10px;
  padding-right: 6px;
}

.request-date-filter :deep(.date-picker-icon) {
  flex-basis: 24px;
  width: 24px;
}

.request-table :deep(.data-table) {
  table-layout: fixed;
  min-width: 0;
}

.request-title {
  font-weight: 600;
  color: var(--heading);
  line-height: 1.35;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.muted {
  color: var(--muted);
}

.numeric {
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

@media (max-width: 760px) {
  .request-filters :deep(.filter-search) {
    flex: 1 1 auto;
    min-width: 0;
  }
}

@media (min-width: 761px) and (max-width: 1100px) {
  .request-filters :deep(.filter-controls) {
    flex: 1 1 100%;
    grid-template-columns: repeat(2, minmax(0, 1fr)) 128px 128px;
  }
}

.reset-row {
  display: flex;
  justify-content: center;
  margin-top: 14px;
}
</style>
