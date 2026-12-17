<script setup lang="ts">
import { computed, onActivated, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { exportEvents, exportMonthlyEvents, listEvents, type EventFilters, type EventSummary, type MonthlyEventExport } from '@/api/events'
import { HttpError } from '@/api/errors'
import { useQuerySync } from '@/composables/useQuerySync'
import { useToast } from '@/composables/useToast'
import { triggerBase64Download } from '@/utils/downloads'
import { useStructureStore } from '@/stores/structure'
import { useAuthStore } from '@/stores/auth'
import PageHeader from '@/components/ui/PageHeader.vue'
import FilterBar from '@/components/ui/FilterBar.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
import MonthPicker from '@/components/ui/MonthPicker.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import ArtifactProgress from './ArtifactProgress.vue'
import EventStatusTag from './EventStatusTag.vue'
import ResponsibleLink from './ResponsibleLink.vue'
import { academicYearOptions, currentAcademicYear, formatDate, planPeriodLabel } from './eventFormat'

const router = useRouter()
const structure = useStructureStore()
const auth = useAuthStore()
const toast = useToast()
type MonthlyReportPreview = MonthlyEventExport & { excluded_participant_count?: number; excluded_participants?: Array<{ event_id: number; participant_id: number; event_title: string; full_name: string; reasons: string[] }> }
const monthlyPreview = ref<MonthlyReportPreview | null>(null)
function downloadMonthlyPreview() { if (monthlyPreview.value?.events_count) triggerBase64Download(monthlyPreview.value); monthlyPreview.value = null }

const rows = ref<EventSummary[]>([])
const total = ref(0)
const allowedSubdivisionIds = ref<number[] | null>([])
const canCreate = ref(false)
let loadVersion = 0
const loading = ref(false)
const error = ref('')

const search = ref('')
const year = ref(currentAcademicYear())
const subdivision = ref('')
// По умолчанию — все статусы: проведённые и закрытые мероприятия должны быть
// видны в таблице и в выгрузке сразу, без поиска нужного фильтра.
const status = ref('all')
// Пустой статус в старой сохранённой ссылке тоже означает «все».
const statusQuery = computed({
  get: () => status.value,
  set: (value: string) => { status.value = value === '' ? 'all' : value },
})
const review = ref('')
const direction = ref('')
const level = ref('')
const fundamental = ref<'' | 'true' | 'false'>('')
const incomplete = ref('')
const page = ref('1')
const size = ref('25')
const sortKey = ref('')
const sortDir = ref<'asc' | 'desc'>('asc')
// Отчёт за период: период выбирают в окне по кнопке «Отчёт за период», а не
// в шапке страницы. По умолчанию — прошлый месяц: отчитываются за прошедшее.
function previousMonth(): string {
  const now = new Date()
  const date = new Date(now.getFullYear(), now.getMonth() - 1, 1)
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}`
}
const periodDialogOpen = ref(false)
const monthly = ref(previousMonth())
const monthlyEnd = ref(monthly.value)
const uniqueOnly = ref(false)
watch([monthly, monthlyEnd, uniqueOnly], () => { monthlyPreview.value = null })
const monthlyExporting = ref(false)
function openPeriodDialog() { periodDialogOpen.value = true }
function closePeriodDialog() { if (!monthlyExporting.value) periodDialogOpen.value = false }
const monthlyRangeError = computed(() => {
  if (!monthly.value || !monthlyEnd.value) return 'Выберите начало и окончание периода'
  const validMonth = (value: string) => /^(20\d{2}|2100)-(0[1-9]|1[0-2])$/.test(value)
  if (!validMonth(monthly.value) || !validMonth(monthlyEnd.value)) return 'Выберите месяцы с 2000 по 2100 год'
  return monthlyEnd.value < monthly.value ? 'Окончание периода не может быть раньше начала' : ''
})
function onSort(key: string) {
  sortDir.value = sortKey.value === key && sortDir.value === 'asc' ? 'desc' : 'asc'
  sortKey.value = key
  page.value = '1'
}
const PAGE_SIZE_OPTIONS = [10, 25, 50]
useQuerySync({ q: search, year, sub: subdivision, status: statusQuery, review, direction, level, fund: fundamental, incomplete, page, size, sort:sortKey, dir:sortDir })

const pageSize = computed(() => {
  const value = Number(size.value)
  return PAGE_SIZE_OPTIONS.includes(value) ? value : 25
})
const pageNum = computed(() => Math.max(1, Number(page.value) || 1))

const filters = [search, year, subdivision, status, review, direction, level, fundamental, incomplete]

// Смена фильтра возвращает на первую страницу: иначе после сужения выборки
// человек со страницы 5 попадает на пустой экран.
watch(filters, () => {
  page.value = '1'
})

const activeFilters = computed(
  () =>
    [subdivision.value, status.value === 'all' ? '' : status.value, review.value, direction.value, level.value, fundamental.value, incomplete.value].filter(
      Boolean,
    ).length,
)

function resetFilters() {
  search.value = ''
  subdivision.value = ''
  status.value = 'all'
  review.value = ''
  direction.value = ''
  level.value = ''
  fundamental.value = ''
  incomplete.value = ''
}

// Кафедры в таблице и фильтре показываем сокращениями (ИП, ФТМ...), как и в
// остальных разделах. Справочник подразделений может не прийти — тогда в
// таблице остаётся полное название, а фильтр прячется.
const subdivisionById = computed(() => new Map(structure.subdivisions.map((item) => [item.id, item])))

function subdivisionAbbr(event: EventSummary): string {
  const item = event.subdivision_id != null ? subdivisionById.value.get(event.subdivision_id) : undefined
  return item?.short_name?.trim() || event.subdivision_name || '—'
}

const subdivisionOptions = computed<SelectOption<string>[]>(() => {
  const items = structure.subdivisions
    .filter((item) => ['department', 'base_department'].includes(item.type) && (allowedSubdivisionIds.value === null || allowedSubdivisionIds.value.includes(item.id)))
    .map((item) => ({ value: String(item.id), label: item.short_name?.trim() || item.name }))
    .sort((a, b) => a.label.localeCompare(b.label, 'ru'))
  return [{ value: '', label: allowedSubdivisionIds.value === null ? 'Все кафедры' : 'Все доступные кафедры' }, ...items]
})

const statusOptions = [
  { value: 'all', label: 'Все статусы' },
  { value: 'planned', label: 'Запланировано' },
  { value: 'held', label: 'Проведено' },
  { value: 'closed', label: 'Закрыто' },
  { value: 'cancelled', label: 'Отменено' },
]

// Приёмка дирекцией — отдельно от статуса. На «ждут приёмки» ведёт очередь со
// сводки института, поэтому фильтр живёт в адресе вместе с остальными.
const reviewOptions = [
  { value: '', label: 'Любая приёмка' },
  { value: 'pending', label: 'Ждут приёмки' },
  { value: 'accepted', label: 'Приняты' },
  { value: 'rework', label: 'На доработке' },
]

const directionOptions = [
  { value: '', label: 'Вся направленность' },
  { value: 'educational', label: 'Обучающее' },
  { value: 'competitive', label: 'Конкурсное' },
]

const levelOptions = [
  { value: '', label: 'Все уровни' },
  { value: 'international', label: 'Международный' },
  { value: 'national', label: 'Всероссийский' },
  { value: 'regional', label: 'Региональный' },
  { value: 'university', label: 'Университетский' },
]

const fundamentalOptions: SelectOption<'' | 'true' | 'false'>[] = [
  { value: '', label: 'Любые дисциплины' },
  { value: 'true', label: 'Фундаментальные' },
  { value: 'false', label: 'Не фундаментальные' },
]

const incompleteOptions = [
  { value: '', label: 'Все мероприятия' },
  { value: '1', label: 'Только незакрытые' },
]

const columns: Column<EventSummary>[] = [
  { key: 'title', label: 'Мероприятие', mobile: 'primary', sortable:true },
  { key: 'fundamental', label: 'ФД', width: '44px', align: 'center', mobile: 'hidden' },
  { key: 'subdivision_name', label: 'Кафедра', width: '90px', sortable:true },
  { key: 'responsible_name', label: 'Ответственный', width: '150px', sortable:true },
  { key: 'when', label: 'Срок', width: '150px', sortable:true },
  { key: 'status', label: 'Статус', width: '150px', sortable:true },
  { key: 'artifacts', label: 'Документы', width: '110px', sortable:true },
]



const emptyMessage = computed(() =>
  activeFilters.value || search.value.trim()
    ? 'Под выбранные фильтры мероприятий нет'
    : 'За выбранный учебный год мероприятий нет',
)

/** Фильтры экрана — одни и те же для списка и для выгрузки в Excel. */
function currentFilters(): EventFilters {
  return {
    academic_year: year.value,
    subdivision_id: subdivision.value ? Number(subdivision.value) : null,
    status: status.value === 'all' ? '' : status.value,
    review_status: review.value,
    direction: direction.value,
    level: level.value,
    is_fundamental: fundamental.value,
    search: search.value,
    incomplete_only: incomplete.value === '1',
    sort:sortKey.value,
    sort_dir:sortDir.value,
  }
}

async function load() {
  const version = ++loadVersion
  loading.value = true
  error.value = ''
  const query: EventFilters = {
    ...currentFilters(),
    limit: pageSize.value,
    offset: (pageNum.value - 1) * pageSize.value,
  }
  try {
    const response = await listEvents(query)
    if (version !== loadVersion) return
    allowedSubdivisionIds.value = response.allowed_subdivision_ids !== undefined ? response.allowed_subdivision_ids : (auth.canViewEventReports ? null : [])
    if (subdivision.value && allowedSubdivisionIds.value !== null && !allowedSubdivisionIds.value.includes(Number(subdivision.value))) { subdivision.value = ''; page.value = '1'; return }
    canCreate.value = response.can_manage
    rows.value = response.items
    total.value = response.total
  } catch (err) {
    if (version !== loadVersion) return
    error.value = err instanceof HttpError ? err.message : 'Не удалось загрузить мероприятия'
  } finally {
    if (version === loadVersion) loading.value = false
  }
}

async function loadSubdivisions() {
  try {
    await structure.ensureSubdivisionsLoaded()
  } catch {
    // Без справочника таблица остаётся рабочей: кафедры покажутся полными названиями.
  }
}

onMounted(() => {
  void loadSubdivisions()
  void load()
})
watch([...filters, page, size, sortKey, sortDir], load)

// Страница живёт под <KeepAlive>: после карточки мероприятия, где загрузили
// документ или сменили статус, список иначе показал бы старые цифры.
let activatedOnce = false
onActivated(() => {
  if (!activatedOnce) {
    activatedOnce = true
    return
  }
  void load()
})

const exporting = ref(false)

async function exportXlsx() {
  if (exporting.value) return
  exporting.value = true
  try {
    triggerBase64Download(await exportEvents(currentFilters()))
  } catch (err) {
    toast.error(err instanceof HttpError ? err.message : 'Не удалось выгрузить мероприятия в Excel')
  } finally {
    exporting.value = false
  }
}

function open(event: EventSummary) {
  router.push({ name: 'event-detail', params: { id: event.id } })
}

async function exportMonthly() {
  if (monthlyRangeError.value || monthlyExporting.value) return
  monthlyExporting.value = true
  try {
    const [reportYear,reportMonth] = monthly.value.split('-').map(Number)
    const [endYear,endMonth] = monthlyEnd.value.split('-').map(Number)
    const report = await exportMonthlyEvents(reportYear!,reportMonth!,endYear!,endMonth!,uniqueOnly.value) as MonthlyReportPreview
    periodDialogOpen.value = false
    if (report.excluded_count || report.excluded_participant_count) monthlyPreview.value = report
    else triggerBase64Download(report)
  } catch(err) {
    toast.error(err instanceof HttpError ? err.message : 'Не удалось сформировать отчёт за период')
  } finally { monthlyExporting.value = false }
}
</script>

<template>
  <div class="page">
    <PageHeader
      title="Мероприятия"
      description="План института и то, что по нему уже проведено и оформлено."
    >
      <template #actions>
        <!-- Выгружается вся выборка под текущими фильтрами, а не только эта страница. -->
        <button
          type="button"
          class="btn btn-secondary"
          :disabled="exporting || !total"
          title="Выгрузить в Excel все мероприятия под текущими фильтрами"
          @click="exportXlsx"
        >
          <Icon name="download" :size="16" /> {{ exporting ? 'Выгрузка…' : 'Скачать всё' }}
        </button>
        <button v-if="auth.canViewEventReports" type="button" class="btn btn-secondary"
          :disabled="monthlyExporting" @click="openPeriodDialog">
          <Icon name="download" :size="16" /> {{ monthlyExporting ? 'Формирование…' : 'Отчёт за период' }}
        </button>
        <RouterLink v-if="canCreate" class="btn btn-primary" :to="{ name: 'event-create', query: { year } }">
          <Icon name="plus" :size="16" /> Добавить мероприятие
        </RouterLink>
      </template>
    </PageHeader>

    <ErrorBanner v-if="error" :message="error" @retry="load" />

    <FilterBar
      v-model:search="search"
      search-placeholder="Название, кафедра, ответственный..."
      :active-count="activeFilters"
    >
      <label class="field filter-field">
        <span class="field-label sr-only">Учебный год</span>
        <SelectMenu v-model="year" :options="academicYearOptions()" aria-label="Учебный год" />
      </label>
      <label v-if="subdivisionOptions.length > 1" class="field filter-field">
        <span class="field-label sr-only">Кафедра</span>
        <SelectMenu v-model="subdivision" :options="subdivisionOptions" aria-label="Кафедра" />
      </label>
      <label class="field filter-field">
        <span class="field-label sr-only">Статус</span>
        <SelectMenu v-model="status" :options="statusOptions" aria-label="Статус" />
      </label>
      <label class="field filter-field">
        <span class="field-label sr-only">Приёмка</span>
        <SelectMenu v-model="review" :options="reviewOptions" aria-label="Приёмка" />
      </label>
      <label class="field filter-field">
        <span class="field-label sr-only">Направленность</span>
        <SelectMenu v-model="direction" :options="directionOptions" aria-label="Направленность" />
      </label>
      <label class="field filter-field">
        <span class="field-label sr-only">Уровень</span>
        <SelectMenu v-model="level" :options="levelOptions" aria-label="Уровень" />
      </label>
      <label class="field filter-field">
        <span class="field-label sr-only">Фундаментальная дисциплина</span>
        <SelectMenu v-model="fundamental" :options="fundamentalOptions" aria-label="Фундаментальная дисциплина" />
      </label>
      <label class="field filter-field">
        <span class="field-label sr-only">Полнота</span>
        <SelectMenu v-model="incomplete" :options="incompleteOptions" aria-label="Полнота" />
      </label>
    </FilterBar>

    <DataTable
      :columns="columns"
      :rows="rows"
      row-key="id"
      :loading="loading"
      :sort-key="sortKey"
      :sort-dir="sortDir"
      @sort="onSort"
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
      <!-- Название — одна строка; что не поместилось — многоточие, полное
           название — во всплывающей подсказке. -->
      <template #cell-title="{ row }">
        <div class="event-title" :title="row.title">{{ row.title }}</div>
      </template>

      <!-- Обёртка есть всегда: пустой слот DataTable заменил бы прочерком, а у
           нефундаментальных ячейка должна оставаться пустой. -->
      <template #cell-fundamental="{ row }">
        <span class="fundamental-cell"><Icon v-if="row.is_fundamental" name="check" :size="16"
          class="fundamental-check" role="img" aria-label="Фундаментальная дисциплина" /></span>
      </template>

      <template #cell-subdivision_name="{ row }">
        <span class="nowrap" :title="row.subdivision_name">{{ subdivisionAbbr(row) }}</span>
      </template>

      <template #cell-responsible_name="{ row }">
        <ResponsibleLink :name="row.responsible_name" :profile-id="row.responsible_profile_id" short />
      </template>

      <template #cell-when="{ row }">
        <span v-if="row.held_on" class="numeric" title="Дата проведения">{{ formatDate(row.held_on) }}</span>
        <span
          v-else-if="planPeriodLabel(row.planned_from, row.planned_to)"
          class="muted period"
          :title="row.period_text ? `По плану: ${row.period_text}` : 'Срок по плану'"
        >{{ planPeriodLabel(row.planned_from, row.planned_to) }}</span>
        <span v-else class="muted" title="Срок по плану">{{ row.period_text || '—' }}</span>
      </template>

      <template #cell-status="{ row }">
        <EventStatusTag :event="row" />
      </template>

      <template #cell-artifacts="{ row }">
        <ArtifactProgress :event="row" />
      </template>

    </DataTable>

    <div v-if="!loading && !error && !rows.length && (activeFilters || search)" class="reset-row">
      <button type="button" class="btn btn-secondary" @click="resetFilters">Сбросить фильтры</button>
    </div>
  </div>
  <Teleport to="body">
    <div v-if="periodDialogOpen" class="modal-overlay" @click.self="closePeriodDialog">
      <section class="modal-panel period-dialog" role="dialog" aria-modal="true" aria-labelledby="period-dialog-title">
        <div class="section-header">
          <h3 id="period-dialog-title" class="modal-title">Отчёт за период</h3>
          <button class="btn btn-ghost" type="button" :disabled="monthlyExporting" @click="closePeriodDialog">Закрыть</button>
        </div>
        <p class="muted">В отчёт войдут принятые мероприятия, проведённые в выбранные месяцы.</p>
        <div class="period-fields">
          <label class="field">
            <span class="field-label">С</span>
            <MonthPicker v-model="monthly" min="2000-01" max="2100-12" aria-label="Первый месяц отчёта" />
          </label>
          <label class="field">
            <span class="field-label">По (включительно)</span>
            <MonthPicker v-model="monthlyEnd" min="2000-01" max="2100-12" aria-label="Последний месяц отчёта включительно" />
          </label>
        </div>
        <span v-if="monthlyRangeError" class="form-error" role="status">{{ monthlyRangeError }}</span>
        <label class="check-inline period-unique" title="По одной строке на сопоставленного студента: первое участие за период. Несопоставленные участники сохраняются отдельно.">
          <input v-model="uniqueOnly" type="checkbox" :disabled="monthlyExporting" /> Только уникальные студенты
        </label>
        <div class="action-row">
          <button class="btn btn-primary" type="button" :disabled="monthlyExporting || !!monthlyRangeError" @click="exportMonthly">
            <Icon name="download" :size="16" /> {{ monthlyExporting ? 'Формирование…' : 'Скачать отчёт' }}
          </button>
          <button class="btn btn-secondary" type="button" :disabled="monthlyExporting" @click="closePeriodDialog">Отмена</button>
        </div>
      </section>
    </div>
    <div v-if="monthlyPreview" class="modal-overlay" @click.self="monthlyPreview = null">
      <section class="modal-panel" role="dialog" aria-modal="true" aria-label="Проверка отчёта за период">
        <h3>Проверка отчёта за период</h3>
        <p>В Excel войдут мероприятия с заполненными обязательными реквизитами: {{ monthlyPreview.events_count }}. Исключены целиком: {{ monthlyPreview.excluded_count }}.</p>
        <p v-if="monthlyPreview.excluded_participant_count">Пропущено строк участников без полных ФИО или группы: {{ monthlyPreview.excluded_participant_count }}. Остальные участники этих мероприятий включены. Сами записи сохранены в карточках.</p>
        <p>Причины приведены только здесь. В официальном Excel сохраняются существующие 11 граф.</p>
        <ul class="period-exclusions"><li v-for="item in monthlyPreview.excluded_events" :key="item.event_id"><RouterLink :to="`/events/${item.event_id}`" @click="monthlyPreview = null">{{ item.title }}</RouterLink><ul><li v-for="reason in item.reasons" :key="reason">{{ reason }}</li></ul></li></ul>
        <div class="action-row"><button v-if="monthlyPreview.events_count" class="btn btn-primary" @click="downloadMonthlyPreview">Скачать Excel</button><button class="btn btn-secondary" @click="monthlyPreview = null">Закрыть</button></div>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
/* Фильтры делят строку поровну, а не жмутся влево с пустым хвостом; при
   переносе колонки остаются ровными, а не растягивают последний фильтр. */
:deep(.filter-controls) {
  flex: 1 1 100%;
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
}

.filter-field {
  min-width: 0;
}

.event-title {
  font-weight: 600;
  color: var(--heading);
  line-height: 1.35;
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 1;
  line-clamp: 1;
  overflow: hidden;
  overflow-wrap: anywhere;
}

.fundamental-check {
  color: var(--accent-text);
  vertical-align: middle;
}

.muted {
  color: var(--muted);
}

.period {
  white-space: nowrap;
}

.numeric {
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

.reset-row {
  display: flex;
  justify-content: center;
  margin-top: 14px;
}
</style>

<style scoped>
.period-exclusions { max-height: 50vh; overflow: auto; padding-left: 20px; }
.period-exclusions > li { margin-bottom: 12px; }
.period-dialog { max-width: 520px; }
.period-fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; margin: 14px 0 6px; }
.period-unique { margin: 10px 0 18px; }
</style>
