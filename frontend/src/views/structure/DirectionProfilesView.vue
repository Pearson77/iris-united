<script setup lang="ts">
import { isDepartmentType } from "@/api/subdivisions"
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useStructureStore } from '@/stores/structure'
import { useCan } from '@/composables/useCan'
import { exportDirections, type Direction } from '@/api/directions'
import { useToast } from '@/composables/useToast'
import { triggerBase64Download } from '@/utils/downloads'
import FilterResultsBar from '@/components/ui/FilterResultsBar.vue'
import type { DirectionProfile } from '@/api/directionProfiles'
import PageHeader from '@/components/ui/PageHeader.vue'
import FilterBar from '@/components/ui/FilterBar.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
import CheckboxFilter, { type FilterOption } from '@/components/ui/CheckboxFilter.vue'
import { activeFilterCount, applyFacets, facetOptions, listParam, type Facets } from '@/utils/tableFilters'
import { subdivisionShortLabel } from '@/utils/subdivisionLabel'
import { useQuerySync } from '@/composables/useQuerySync'

interface ProfileRow {
  id: string
  name: string
  direction_code: string
  subdivision_name: string
  group_prefix: string
  direction: Direction | null
  profile: DirectionProfile | null
}
const store = useStructureStore()
const can = useCan()
function subdivisionLabel(id: number | null | undefined): string {
  const unit = id == null ? undefined : store.subdivisions.find((s) => s.id === id)
  return unit ? subdivisionShortLabel(unit) : ''
}
const search = ref('')
const code = ref('')
const sub = ref('')
const prefix = ref('')
const toast = useToast()
const exporting = ref(false)
useQuerySync({ q: search, code, sub, prefix })
const codeFilter = listParam(code, 'string')
const subFilter = listParam(sub, 'number')
const prefixFilter = listParam(prefix, 'string')
const error = ref('')
const loading = computed(() =>
  (store.directionProfilesLoading && !store.hasLoadedDirectionProfiles)
  || (store.directionsLoading && !store.hasLoadedDirections),
)
const columns: Column<ProfileRow>[] = [
  { key: 'name', label: 'Название профиля', mobile: 'primary' },
  { key: 'direction_code', label: 'Направление' },
  { key: 'subdivision_name', label: 'Кафедра', mobile: 'block' },
  { key: 'group_prefix', label: 'Префикс групп' },
  { key: 'groups', label: 'Группы', align: 'right' },
]
const allRows = computed<ProfileRow[]>(() => {
  const matched = new Set<number>()
  const result: ProfileRow[] = store.directions.map((direction) => {
    if (direction.profile_id != null) matched.add(direction.profile_id)
    return {
      id: `direction-${direction.id}`,
      name: direction.profile_name,
      direction_code: direction.code,
      subdivision_name: store.subdivisions.find((s) => s.id === direction.subdivision_id)?.short_name?.trim()
        || direction.subdivision_name || '—',
      group_prefix: direction.group_prefix || '—',
      direction,
      profile: store.directionProfiles.find((p) => p.id === direction.profile_id) || null,
    }
  })
  // Профиль может использоваться группой, но пока не быть закреплён за кафедрой.
  for (const profile of store.directionProfiles) {
    if (matched.has(profile.id)) continue
    result.push({
      id: `profile-${profile.id}`, name: profile.name, direction_code: profile.direction_code,
      subdivision_name: '—', group_prefix: '—', direction: null, profile,
    })
  }
  return result
})
const searched = computed(() => {
  const q = search.value.trim().toLocaleLowerCase('ru')
  return q ? allRows.value.filter((row) =>
    `${row.name} ${row.direction_code} ${row.subdivision_name} ${row.group_prefix}`.toLocaleLowerCase('ru').includes(q)) : allRows.value
})
// Фильтры столбцов в духе Excel: значения из строк, прошедших остальные
// фильтры, с числом строк. 0 у кафедры — профиль ещё не закреплён.
const facets = computed<Facets<ProfileRow>>(() => ({
  code: { selected: codeFilter.value, values: (row) => [row.direction_code], label: (c: string) => c || 'Без шифра' },
  sub: {
    selected: subFilter.value,
    values: (row) => [row.direction?.subdivision_id ?? 0],
    label: (id: number) => id === 0 ? 'Не закреплён' : subdivisionLabel(id) || `#${id}`,
  },
  prefix: {
    selected: prefixFilter.value,
    values: (row) => [row.group_prefix === '—' ? '' : row.group_prefix],
    label: (p: string) => p || 'Без префикса',
  },
}))
const rows = computed(() => applyFacets(searched.value, facets.value))
const codeOptions = computed<FilterOption<string>[]>(() => facetOptions(searched.value, facets.value, 'code'))
const subOptions = computed<FilterOption<number>[]>(() => facetOptions(searched.value, facets.value, 'sub'))
const prefixOptions = computed<FilterOption<string>[]>(() => facetOptions(searched.value, facets.value, 'prefix'))
const filterCount = computed(() => activeFilterCount(codeFilter.value, subFilter.value, prefixFilter.value))
const exportIds = computed(() => rows.value.flatMap((row) => row.direction ? [row.direction.id] : []))
async function downloadList() {
  if (exporting.value) return
  exporting.value = true
  try { triggerBase64Download(await exportDirections(exportIds.value)) }
  catch (e) { toast.error(e instanceof Error ? e.message : 'Не удалось выгрузить профили') }
  finally { exporting.value = false }
}
function resetFilters() { search.value = ''; code.value = ''; sub.value = ''; prefix.value = '' }
async function load(force = false) {
  error.value = ''
  try {
    await Promise.all([
      store.ensureDirectionProfilesLoaded(force),
      store.ensureDirectionsLoaded(force),
      store.ensureSubdivisionsLoaded(force),
    ])
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Не удалось загрузить профили'
  }
}
const departments = computed(() => store.subdivisions.filter((s) => isDepartmentType(s.type)))
const departmentOptions = computed<SelectOption<number | null>[]>(() =>
  departments.value.map((s) => ({ value: s.id, label: s.name })),
)
const profileOptions = computed<SelectOption<number | null>[]>(() => [
  { value: null, label: '— выберите профиль —' },
  ...store.directionProfiles.map((p) => ({ value: p.id, label: `${p.direction_code} · ${p.name}` })),
])
const isModalOpen = ref(false)
const editingId = ref<number | null>(null)
const submitting = ref(false)
const formError = ref('')
const form = reactive({ name: '', code: '', profile_id: null as number | null, group_prefix: '', subdivision_id: null as number | null, slug: '' })
const isEditing = computed(() => editingId.value !== null)
watch(() => form.profile_id, (id) => {
  const profile = store.directionProfiles.find((p) => p.id === id)
  if (profile) {
    form.name = profile.name
    form.code = profile.direction_code
  }
})
function openEdit(item: Direction) {
  editingId.value = item.id
  form.name = item.profile_name
  form.code = item.code
  form.profile_id = item.profile_id
  form.group_prefix = item.group_prefix
  form.subdivision_id = item.subdivision_id
  form.slug = item.slug
  formError.value = ''
  isModalOpen.value = true
}
async function submit() {
  if (form.profile_id == null || form.subdivision_id == null) {
    formError.value = 'Укажите профиль и кафедру'
    return
  }
  submitting.value = true
  formError.value = ''
  try {
    await store.saveDirection(editingId.value, {
      name: form.name.trim(), code: form.code.trim(), profile_id: form.profile_id,
      group_prefix: form.group_prefix.trim(), subdivision_id: form.subdivision_id,
      ...(form.slug.trim() ? { slug: form.slug.trim() } : {}),
    })
    isModalOpen.value = false
  } catch (e) {
    formError.value = e instanceof Error ? e.message : 'Не удалось сохранить профиль'
  } finally {
    submitting.value = false
  }
}
onMounted(() => load())
</script>

<template>
  <div class="page">
    <PageHeader title="Профили" description="Профили, закреплённые за кафедрами, и префиксы их групп.">
      <template #actions>
        <button class="btn btn-secondary" type="button" :disabled="exporting || loading || !exportIds.length" @click="downloadList">
          {{ exporting ? 'Готовим файл…' : 'Экспорт' }}
        </button>
      </template>
    </PageHeader>
    <FilterBar :search="search" search-placeholder="Название, шифр, кафедра или префикс…" :active-count="filterCount" @update:search="(v) => (search = v)">
      <CheckboxFilter v-model="codeFilter" class="field filter-field" :options="codeOptions"
        aria-label="Шифры направлений" all-label="Все шифры" hide-label />
      <CheckboxFilter v-model="subFilter" class="field filter-field" :options="subOptions"
        aria-label="Кафедры" all-label="Все кафедры" hide-label />
      <CheckboxFilter v-model="prefixFilter" class="field filter-field" :options="prefixOptions"
        aria-label="Префиксы групп" all-label="Все префиксы" hide-label />
    </FilterBar>
    <FilterResultsBar v-if="search || filterCount" :count="rows.length" @reset="resetFilters" />
    <ErrorBanner v-if="error" :message="error" @retry="() => load(true)" />
    <DataTable :columns="columns" :rows="rows" :loading="loading" empty-message="Профили не найдены" row-key="id">
      <template #cell-name="{ row }">{{ row.name }}</template>
      <template #cell-direction_code="{ row }"><span class="nowrap">{{ row.direction_code || '—' }}</span></template>
      <template #cell-subdivision_name="{ row }">{{ row.subdivision_name }}</template>
      <template #cell-group_prefix="{ row }">{{ row.group_prefix }}</template>
      <template #cell-groups="{ row }">
        <RouterLink :to="{ path: '/structure/groups', query: row.direction
          ? { code: row.direction.code, ...(row.profile ? { profile: String(row.profile.id) } : {}) }
          : { profile: String(row.profile?.id) } }" class="table-link nowrap">Группы →</RouterLink>
      </template>
      <template v-if="can.canManageStructure()" #actions="{ row }">
        <div class="row-actions">
          <button v-if="row.direction" class="icon-btn icon-btn-sm" type="button" title="Редактировать" @click.stop="openEdit(row.direction)">
            <Icon name="edit" :size="15" />
          </button>
        </div>
      </template>
    </DataTable>
    <Teleport to="body">
      <div v-if="isModalOpen" class="modal-overlay" @click.self="isModalOpen = false">
        <section class="modal-panel" role="dialog" aria-modal="true">
          <div class="section-header">
            <h3 class="modal-title">{{ isEditing ? 'Редактирование профиля кафедры' : 'Закрепить профиль за кафедрой' }}</h3>
            <button class="btn btn-ghost" type="button" @click="isModalOpen = false">Закрыть</button>
          </div>
          <ErrorBanner v-if="formError" :message="formError" @retry="submit" />
          <div class="field-grid">
            <label class="field">
              <span class="field-label">Направленность (профиль)</span>
              <SelectMenu v-model="form.profile_id" :options="profileOptions" aria-label="Профиль" placeholder="— выберите профиль —" />
            </label>
            <label class="field"><span class="field-label">Шифр направления</span><input class="input" :value="form.code" readonly /></label>
            <label class="field"><span class="field-label">Префикс групп (4 символа)</span><input v-model="form.group_prefix" class="input" maxlength="4" autocomplete="off" placeholder="ЭФБО" /></label>
            <label class="field">
              <span class="field-label">Кафедра</span>
              <SelectMenu v-model="form.subdivision_id" :options="departmentOptions" aria-label="Кафедра" placeholder="— выберите кафедру —" />
            </label>
            <label class="field"><span class="field-label">Слаг (необязательно)</span><input v-model="form.slug" class="input" autocomplete="off" placeholder="генерируется автоматически" /></label>
          </div>
          <div class="action-row" style="margin-top: 18px">
            <button class="btn btn-primary" type="button" :disabled="submitting" @click="submit">
              {{ submitting ? 'Сохранение…' : isEditing ? 'Сохранить' : 'Создать' }}
            </button>
            <button class="btn btn-secondary" type="button" @click="isModalOpen = false">Отмена</button>
          </div>
        </section>
      </div>
    </Teleport>
  </div>
</template>
