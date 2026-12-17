<script setup lang="ts">
import { computed, onActivated, onBeforeUnmount, onDeactivated, onMounted, reactive, ref, watch } from 'vue'
import { queryInstituteCuratorWork, exportInstituteCuratorWork, type CuratorWorkQuery, type CuratorWorkFacets, type CuratorWorkRow } from '@/api/instituteCuratorWork'
import { triggerBase64Download } from '@/utils/downloads'
import { useAuthStore } from '@/stores/auth'
import PageHeader from '@/components/ui/PageHeader.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import CheckboxFilter from '@/components/ui/CheckboxFilter.vue'
import SelectMenu from '@/components/ui/SelectMenu.vue'
import DatePicker from '@/components/ui/DatePicker.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
const auth = useAuthStore()
const moscowToday = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Europe/Moscow', year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date())
const startYear = Number(moscowToday.slice(0,4)) - (Number(moscowToday.slice(5,7)) < 9 ? 1 : 0)
const academicYears = ref([`${startYear}/${startYear + 1}`])
const filters = reactive({ academicYear: academicYears.value[0]!, search: '', from: '', to: '', departments: null as number[] | null, curators: null as number[] | null, groups: null as number[] | null, courses: null as string[] | null, types: null as string[] | null, levels: null as string[] | null })
const emptyFacets = (): CuratorWorkFacets => ({ departments: [], curators: [], groups: [], courses: [], event_types: [], levels: [] })
const facets = ref<CuratorWorkFacets>(emptyFacets())
const rows = ref<CuratorWorkRow[]>([])
const total = ref(0), page = ref(1), pageSize = ref(50)
const sort = ref('date'), order = ref<'asc' | 'desc'>('desc')
const loading = ref(false), exporting = ref(false), error = ref('')
let request = 0, active = true
let exportGeneration = 0
let activatedOnce = false
let timer: ReturnType<typeof setTimeout> | undefined
let immediateVersion = 0
let resettingPage = false
const options = computed(() => ({
  departments: facets.value.departments.map(item => ({ value: item.id, label: item.short_name || item.name })),
  curators: facets.value.curators.map(item => ({ value: item.id, label: item.name })),
  groups: facets.value.groups.map(item => ({ value: item.id, label: item.title })),
  courses: (facets.value.courses || []).map(item => ({ value: item.code, label: item.title })),
  types: facets.value.event_types.map(item => ({ value: item.code, label: item.title })),
  levels: facets.value.levels.map(item => ({ value: item.code, label: item.title })),
}))
function displayDate(value: string) { const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value); return match ? `${match[3]}.${match[2]}.${match[1]}` : '—' }
const columns: Column<CuratorWorkRow>[] = [
  { key: 'date', label: 'Дата', sortable: true, format: row => displayDate(row.date) },
  { key: 'title', label: 'Мероприятие', sortable: true, mobile: 'primary' },
  { key: 'event_type', label: 'Тип', sortable: true },
  { key: 'level', label: 'Уровень', sortable: true, format: row => row.level_title },
  { key: 'group', label: 'Группа', sortable: true },
  { key: 'curator', label: 'Куратор', sortable: true },
  { key: 'department', label: 'Кафедра', sortable: true },
  { key: 'participant_count', label: 'Участников / всего', sortable: true, format: row => `${row.participant_count} / ${row.group_total}` },
  { key: 'participation_percent', label: 'Участие, %', sortable: true, format: row => row.participation_percent === null ? '—' : `${new Intl.NumberFormat('ru', { maximumFractionDigits: 2 }).format(row.participation_percent)} %` },
]
function updateFilter(key: 'departments' | 'curators' | 'groups' | 'courses' | 'types' | 'levels', value: (number | string)[] | null) {
  if (value?.length && value.length === options.value[key].length && options.value[key].every(item => value!.includes(item.value))) value = null
  if (key === 'types' || key === 'levels' || key === 'courses') filters[key] = value === null ? null : value.map(String)
  else filters[key] = value === null ? null : value.map(Number)
  if (key === 'departments') { filters.curators = null; filters.courses = null; filters.groups = null; facets.value.curators = []; facets.value.courses = []; facets.value.groups = [] }
  if (key === 'curators') { filters.courses = null; filters.groups = null; facets.value.courses = []; facets.value.groups = [] }
  if (key === 'courses') { filters.groups = null; facets.value.groups = [] }
}
function onSort(key: string) {
  if (!columns.some(column => column.key === key)) return
  if (sort.value === key) order.value = order.value === 'asc' ? 'desc' : 'asc'
  else { sort.value = key; order.value = 'asc' }
}
function cancelPending() {
  clearTimeout(timer)
  timer = undefined
  immediateVersion++
}
function resetPage() {
  resettingPage = true
  page.value = 1
  resettingPage = false
}
function scheduleImmediate() {
  request++
  cancelPending()
  if (!active) return
  const version = immediateVersion
  queueMicrotask(() => { if (active && version === immediateVersion) void load() })
}
function scheduleSearch() {
  request++
  cancelPending()
  resetPage()
  if (active) timer = setTimeout(() => { timer = undefined; void load() }, 250)
}
function queryBody(): CuratorWorkQuery {
  return { academic_year: filters.academicYear, search: filters.search, date_from: filters.from || null, date_to: filters.to || null,
    event_types: filters.types || [], levels: filters.levels || [], department_ids: filters.departments || [],
    curator_ids: filters.curators || [], courses: filters.courses || [], group_ids: filters.groups || [], sort: sort.value, order: order.value,
    page: page.value, page_size: pageSize.value }
}
function exportCriteria(body: CuratorWorkQuery): string {
  return JSON.stringify([body.academic_year, body.search, body.date_from, body.date_to,
    body.event_types, body.levels, body.department_ids, body.curator_ids, body.courses, body.group_ids, body.sort, body.order])
}
async function downloadExcel() {
  if (exporting.value || loading.value || !total.value || !active || !auth.canViewCuratorWork) return
  const body = queryBody(), criteria = exportCriteria(body), generation = ++exportGeneration
  const userId = auth.userId, profileId = auth.profileId
  const unchanged = () => generation === exportGeneration && active && auth.canViewCuratorWork &&
    auth.userId === userId && auth.profileId === profileId && exportCriteria(queryBody()) === criteria
  exporting.value = true; error.value = ''
  try {
    const result = await exportInstituteCuratorWork(body)
    if (unchanged()) triggerBase64Download(result)
  } catch (cause) { if (unchanged()) error.value = cause instanceof Error ? cause.message : 'Не удалось сформировать Excel.' }
  finally { if (generation === exportGeneration) exporting.value = false }
}
async function load() {
  cancelPending()
  const token = ++request
  if (!active || !auth.canViewCuratorWork) { rows.value = []; total.value = 0; loading.value = false; return }
  if (filters.from && filters.to && filters.from > filters.to) { error.value = 'Дата начала должна быть не позже даты окончания.'; rows.value = []; total.value = 0; loading.value = false; return }
  if ([filters.departments, filters.curators, filters.courses, filters.groups, filters.types, filters.levels].some(value => value !== null && !value.length)) { rows.value = []; total.value = 0; loading.value = false; return }
  loading.value = true; error.value = ''
  try {
    const result = await queryInstituteCuratorWork(queryBody())
    if (token !== request || !active || !auth.canViewCuratorWork) return
    rows.value = result.items; total.value = result.total; facets.value = result.facets; academicYears.value = result.academic_years
  } catch (cause) { if (token === request && active) { rows.value = []; total.value = 0; error.value = cause instanceof Error ? cause.message : 'Не удалось загрузить кураторскую работу.' } }
  finally { if (token === request && active) loading.value = false }
}
watch(() => filters.search, scheduleSearch, { flush: 'sync' })
watch([() => JSON.stringify([filters.academicYear, filters.from, filters.to, filters.departments, filters.curators, filters.courses, filters.groups, filters.types, filters.levels]), sort, order, pageSize], () => { resetPage(); scheduleImmediate() }, { flush: 'sync' })
watch(page, () => { if (!resettingPage) scheduleImmediate() }, { flush: 'sync' })
watch(() => auth.canViewCuratorWork, () => { cancelPending(); request++; if (active) void load() }, { flush: 'sync' })
onMounted(() => void load())
onActivated(() => { active = true; if (activatedOnce) void load(); activatedOnce = true })
onDeactivated(() => { active = false; request++; exportGeneration++; exporting.value = false; cancelPending() })
onBeforeUnmount(() => { active = false; request++; exportGeneration++; exporting.value = false; cancelPending() })
</script>
<template>
  <div class="page">
    <PageHeader title="Кураторская работа" description="Участие учебных групп института в мероприятиях." />
    <p v-if="!auth.canViewCuratorWork" class="panel">Нет доступа к сводной кураторской работе института.</p>
    <template v-else>
      <section class="panel curator-toolbar">
        <div class="curator-year"><span>Учебный год</span><SelectMenu v-model="filters.academicYear" :options="academicYears.map((year) => ({ value: year, label: year }))" aria-label="Учебный год" /></div>
        <button type="button" class="btn btn-secondary" :disabled="loading || exporting || !total" @click="downloadExcel">{{ exporting ? 'Формирование…' : 'Скачать Excel' }}</button>
      </section>
      <section class="panel curator-filters">
        <label>Название мероприятия<input v-model="filters.search" class="input" type="search" maxlength="200" placeholder="Поиск по названию" /></label>
        <label>Дата с<DatePicker v-model="filters.from" aria-label="Дата начала диапазона" /></label>
        <label>Дата по включительно<DatePicker v-model="filters.to" aria-label="Дата окончания диапазона включительно" /></label>
        <CheckboxFilter :model-value="filters.types" :options="options.types" aria-label="Тип" all-label="Все типы" @update:model-value="updateFilter('types', $event)" />
        <CheckboxFilter :model-value="filters.levels" :options="options.levels" aria-label="Уровень" all-label="Все уровни" @update:model-value="updateFilter('levels', $event)" />
        <CheckboxFilter :model-value="filters.departments" :options="options.departments" aria-label="Кафедры" all-label="Все кафедры" @update:model-value="updateFilter('departments', $event)" />
        <CheckboxFilter :model-value="filters.curators" :options="options.curators" aria-label="Кураторы" all-label="Все кураторы" @update:model-value="updateFilter('curators', $event)" />
        <CheckboxFilter :model-value="filters.courses" :options="options.courses" aria-label="Курсы" all-label="Все курсы" @update:model-value="updateFilter('courses', $event)" />
        <CheckboxFilter :model-value="filters.groups" :options="options.groups" aria-label="Учебные группы" all-label="Все группы" @update:model-value="updateFilter('groups', $event)" />
      </section>
      <ErrorBanner v-if="error" :message="error" @retry="load" />
      <section class="panel">
        <DataTable :columns="columns" :rows="rows" row-key="id" :loading="loading" :sort-key="sort" :sort-dir="order" :page="page" :page-size="pageSize" :total="total" :page-size-options="[25, 50, 100]" empty-message="По выбранным фильтрам мероприятий нет." @sort="onSort" @update:page="page = $event" @update:page-size="pageSize = $event">
          <template #cell-title="{ row }"><RouterLink :to="row.event_url" class="table-link">{{ row.title }}</RouterLink></template>
          <template #cell-group="{ row }"><a :href="row.group_url" class="table-link">{{ row.group_title }}</a></template>
          <template #cell-curator="{ row }"><a v-if="row.curator_url" :href="row.curator_url" class="table-link">{{ row.curator_name }}</a><span v-else>{{ row.curator_name }}</span></template>
          <template #cell-department="{ row }"><a v-if="row.department_url" :href="row.department_url" class="table-link" :title="row.department_name">{{ row.department_short_name || row.department_name }}</a><span v-else>{{ row.department_short_name || row.department_name || '—' }}</span></template>
        </DataTable>
      </section>
    </template>
  </div>
</template>
<style scoped>
.curator-toolbar { display: flex; align-items: end; gap: 12px; flex-wrap: wrap; }
.curator-toolbar label, .curator-year { display: grid; gap: 5px; color: var(--muted); font-size: .875rem; }
.curator-year { min-width: 200px; }
.curator-filters { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
.curator-filters label { display: grid; gap: 5px; color: var(--muted); font-size: .875rem; }
@media (max-width: 900px) { .curator-filters { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 600px) { .curator-filters { grid-template-columns: minmax(0, 1fr); } }
</style>
