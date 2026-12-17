<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { exportDirections } from '@/api/directions'
import { useStructureStore } from '@/stores/structure'
import { useQuerySync } from '@/composables/useQuerySync'
import { useAutoRefresh } from '@/composables/useAutoRefresh'
import { useToast } from '@/composables/useToast'
import { triggerBase64Download } from '@/utils/downloads'
import PageHeader from '@/components/ui/PageHeader.vue'
import FilterBar from '@/components/ui/FilterBar.vue'
import FilterResultsBar from '@/components/ui/FilterResultsBar.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import CheckboxFilter, { type FilterOption } from '@/components/ui/CheckboxFilter.vue'
import { activeFilterCount, applyFacets, facetOptions, listParam, type Facets } from '@/utils/tableFilters'
import { subdivisionShortLabel } from '@/utils/subdivisionLabel'

interface DirectionRow {
  code: string
  name: string
  id: number
  ids: number[]
  prefixes: string[]
  subdivisionIds: number[]
}
const store = useStructureStore()
const router = useRouter()
const toast = useToast()
const error = ref('')
const loading = computed(() => store.directionsLoading && !store.hasLoadedDirections)
const search = ref('')
const sub = ref('')
const code = ref('')
const prefix = ref('')
const sort = ref('code')
const dir = ref('asc')
const page = ref('1')
const size = ref('25')
const PAGE_SIZE_OPTIONS = [10, 25, 50]
useQuerySync({ q: search, sub, code, prefix, sort, dir, page, size })
const subFilter = listParam(sub, 'number')
const codeFilter = listParam(code, 'string')
const prefixFilter = listParam(prefix, 'string')
const pageSize = computed(() => PAGE_SIZE_OPTIONS.includes(Number(size.value)) ? Number(size.value) : 25)
const pageNum = computed(() => Math.max(1, Number(page.value) || 1))
watch([search, sub, code, prefix], () => { page.value = '1' })
// API возвращает по записи на закреплённый профиль. Объединяем их по шифру.
const allRows = computed<DirectionRow[]>(() => {
  const grouped = new Map<string, DirectionRow>()
  for (const d of store.directions) {
    const key = d.code || d.name
    let row = grouped.get(key)
    if (!row) {
      row = { code: d.code, name: d.name, id: d.id, ids: [], prefixes: [], subdivisionIds: [] }
      grouped.set(key, row)
    }
    row.ids.push(d.id)
    const groupPrefix = d.group_prefix.trim()
    if (groupPrefix && !row.prefixes.includes(groupPrefix)) row.prefixes.push(groupPrefix)
    for (const id of d.subdivision_ids || [d.subdivision_id]) {
      if (id != null && !row.subdivisionIds.includes(id)) row.subdivisionIds.push(id)
    }
  }
  return [...grouped.values()]
})
const searched = computed(() => {
  const q = search.value.trim().toLocaleLowerCase('ru')
  return q ? allRows.value.filter((row) => `${row.code} ${row.name} ${row.prefixes.join(' ')}`.toLocaleLowerCase('ru').includes(q)) : allRows.value
})
// Фильтры столбцов в духе Excel: значения из строк, прошедших остальные
// фильтры, с числом строк. «—» — у направления нет префикса.
const subdivisionLabel = (id: number) => {
  const unit = store.subdivisions.find((s) => s.id === id)
  return unit ? subdivisionShortLabel(unit) : `#${id}`
}
const facets = computed<Facets<DirectionRow>>(() => ({
  sub: { selected: subFilter.value, values: (row) => row.subdivisionIds, label: subdivisionLabel },
  code: { selected: codeFilter.value, values: (row) => [row.code], label: (c: string) => c || 'Без шифра' },
  prefix: { selected: prefixFilter.value, values: (row) => row.prefixes.length ? row.prefixes : [''], label: (p: string) => p || 'Без префикса' },
}))
const subOptions = computed<FilterOption<number>[]>(() => facetOptions(searched.value, facets.value, 'sub'))
const codeOptions = computed<FilterOption<string>[]>(() => facetOptions(searched.value, facets.value, 'code'))
const prefixOptions = computed<FilterOption<string>[]>(() => facetOptions(searched.value, facets.value, 'prefix'))
const rows = computed<DirectionRow[]>(() => {
  const factor = dir.value === 'desc' ? -1 : 1
  return applyFacets(searched.value, facets.value)
    .sort((a, b) => (sort.value === 'name' ? a.name.localeCompare(b.name, 'ru') : a.code.localeCompare(b.code, 'ru', { numeric: true })) * factor)
})
const total = computed(() => rows.value.length)
const paged = computed(() => rows.value.slice((pageNum.value - 1) * pageSize.value, pageNum.value * pageSize.value))
const filterCount = computed(() => activeFilterCount(subFilter.value, codeFilter.value, prefixFilter.value))
const hasActiveFilters = computed(() => Boolean(search.value.trim() || filterCount.value))
const columns: Column<DirectionRow>[] = [
  { key: 'code', label: 'Шифр', sortable: true },
  { key: 'name', label: 'Название', sortable: true, mobile: 'primary' },
  { key: 'prefixes', label: 'Префиксы групп', mobile: 'block' },
  { key: 'profiles', label: 'Профили', align: 'right' },
]
const exporting = ref(false)
async function downloadList() {
  if (exporting.value) return
  exporting.value = true
  try {
    triggerBase64Download(await exportDirections(rows.value.flatMap((row) => row.ids), 'directions'))
  } catch (e) {
    toast.error(e instanceof Error ? e.message : 'Не удалось выгрузить список направлений')
  } finally {
    exporting.value = false
  }
}
function resetFilters() { search.value = ''; sub.value = ''; code.value = ''; prefix.value = '' }
function onSort(key: string) {
  if (sort.value === key) dir.value = dir.value === 'asc' ? 'desc' : 'asc'
  else { sort.value = key; dir.value = 'asc' }
  page.value = '1'
}
function openDirection(row: DirectionRow) { router.push(`/structure/directions/${row.id}`) }
async function load(force = false, silent = false) {
  if (!silent) error.value = ''
  try {
    await Promise.all([store.ensureDirectionsLoaded(force), store.ensureSubdivisionsLoaded(force)])
  } catch (e) {
    if (!silent) error.value = e instanceof Error ? e.message : 'Не удалось загрузить направления'
  }
}
onMounted(() => load())
useAutoRefresh(() => load(true, true), { intervalMs: 30_000 })
</script>

<template>
  <div class="page">
    <PageHeader title="Направления" description="Шифры направлений и префиксы учебных групп.">
      <template #actions>
        <button class="btn btn-secondary" type="button" :disabled="exporting || loading || total === 0" @click="downloadList">
          {{ exporting ? 'Готовим файл…' : 'Экспорт' }}
        </button>
      </template>
    </PageHeader>
    <FilterBar :search="search" search-placeholder="Шифр, название или префикс…" :active-count="filterCount" @update:search="(v) => (search = v)">
      <CheckboxFilter v-model="subFilter" class="field filter-field" :options="subOptions"
        aria-label="Кафедры" all-label="Все кафедры" hide-label />
      <CheckboxFilter v-model="codeFilter" class="field filter-field" :options="codeOptions"
        aria-label="Шифры" all-label="Все шифры" hide-label />
      <CheckboxFilter v-model="prefixFilter" class="field filter-field" :options="prefixOptions"
        aria-label="Префиксы групп" all-label="Все префиксы" hide-label />
    </FilterBar>
    <FilterResultsBar v-if="hasActiveFilters" :count="total" @reset="resetFilters" />
    <ErrorBanner v-if="error" :message="error" @retry="() => load(true)" />
    <DataTable :columns="columns" :rows="paged" :loading="loading" :sort-key="sort" :sort-dir="(dir as 'asc' | 'desc')"
      :page="pageNum" :page-size="pageSize" :page-size-options="PAGE_SIZE_OPTIONS" :total="total"
      empty-message="Направления не найдены" clickable @sort="onSort" @row-click="openDirection"
      @update:page="(p) => (page = String(p))" @update:page-size="(s) => { size = String(s); page = '1' }">
      <template #cell-code="{ row }"><span class="nowrap">{{ row.code || '—' }}</span></template>
      <template #cell-name="{ row }">
        <RouterLink :to="`/structure/directions/${row.id}`" class="table-link" @click.stop>{{ row.name }}</RouterLink>
      </template>
      <template #cell-prefixes="{ row }">{{ row.prefixes.join(', ') || '—' }}</template>
      <template #cell-profiles="{ row }">
        <RouterLink :to="{ path: '/structure/profiles', query: { code: row.code } }" class="table-link nowrap" @click.stop>Профили →</RouterLink>
      </template>
    </DataTable>
  </div>
</template>
