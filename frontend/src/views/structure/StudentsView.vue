<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { fetchProfiles, FUNDING_NOT_SET, type Profile, type ProfileFilters, type ProfileSort } from '@/api/profiles'
import { useStructureStore } from '@/stores/structure'
import { useQuerySync } from '@/composables/useQuerySync'
import { useCan } from '@/composables/useCan'
import { useAutoRefresh } from '@/composables/useAutoRefresh'
import { fundingTypeLabel } from '@/utils/fundingType'
import { courseLabel, educationLevelLabel, EDUCATION_LEVEL_ORDER } from '@/utils/course'
import { activeFilterCount, listParam } from '@/utils/tableFilters'
import { subdivisionShortLabel } from '@/utils/subdivisionLabel'
import { personInitials } from '@/utils/personName'
import { lastLoginLabel } from '@/utils/accountActivity'
import PageHeader from '@/components/ui/PageHeader.vue'
import FilterBar from '@/components/ui/FilterBar.vue'
import FilterResultsBar from '@/components/ui/FilterResultsBar.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import CheckboxFilter, { type FilterOption } from '@/components/ui/CheckboxFilter.vue'
import ProfileExportModal from '@/components/profile/ProfileExportModal.vue'

// Общий перечень обучающихся института. Строка ведёт в профиль. Поиск по ФИО +
// фильтры с флажками: кафедра, уровень, курс, направление, группа, вид затрат.
const router = useRouter()
const structure = useStructureStore()
const can = useCan()

// Только текущая страница: остальные строки живут в базе и приезжают по запросу.
const rows = ref<Profile[]>([])
const total = ref(0)
const loading = ref(true)
const error = ref('')
const exportOpen = ref(false)

const search = ref('')
const subdivision = ref('')
const direction = ref('')
const group = ref('')
const funding = ref('')
const level = ref('')
const course = ref('')
const sort = ref('full_name')
const dir = ref('asc')
const page = ref('1')
const size = ref('25')
const PAGE_SIZE_OPTIONS = [10, 25, 50]

useQuerySync({ q: search, sub: subdivision, level, course, direction, group, funding, sort, dir, page, size })
const subdivisionFilter = listParam(subdivision, 'number')
const levelFilter = listParam(level, 'string')
const courseFilter = listParam(course, 'number')
const directionFilter = listParam(direction, 'number')
const groupFilter = listParam(group, 'number')
const fundingFilter = listParam(funding, 'string')

const pageSize = computed(() => {
  const n = Number(size.value)
  return PAGE_SIZE_OPTIONS.includes(n) ? n : 25
})

// Смена фильтра возвращает на первую страницу: со страницы 5 после ввода поиска
// пользователь иначе попадал на пустой экран.
watch([search, subdivision, level, course, direction, group, funding], () => {
  page.value = '1'
})

const groupById = computed(() => new Map(structure.studyGroups.map((g) => [g.id, g])))

function directionIdOf(p: Profile): number | null {
  if (!p.study_group_id) return null
  return groupById.value.get(p.study_group_id)?.direction_id ?? p.study_group?.direction_id ?? null
}
function groupTitle(p: Profile): string {
  return p.current_study_groups?.length ? p.current_study_groups.map(g => g.title).join(', ') : p.study_group?.title || (p.study_group_id ? groupById.value.get(p.study_group_id)?.title || '—' : '—')
}
function directionCode(p: Profile): string {
  const code = p.study_group_id ? groupById.value.get(p.study_group_id)?.direction_code : null
  if (code) return code
  const id = directionIdOf(p)
  return id ? structure.directions.find((d) => d.id === id)?.code || '—' : '—'
}
function profileName(p: Profile): string {
  return p.study_group_id ? groupById.value.get(p.study_group_id)?.profile_name || '—' : '—'
}

// Варианты сужают друг друга слева направо (кафедра → уровень → курс →
// направление → группа), чтобы не предлагать заведомо пустых сочетаний. Уже
// отмеченное остаётся в списке, даже если выпало из сужения, — иначе с него
// нельзя было бы снять галочку.
function inList<T>(values: T[] | null, value: T | null | undefined): boolean {
  return values === null || (value != null && values.includes(value))
}
function withSelected<T extends string | number>(options: FilterOption<T>[], selected: T[] | null, label: (value: T) => string): FilterOption<T>[] {
  const missing = (selected ?? []).filter((value) => !options.some((o) => o.value === value))
  return [...options, ...missing.map((value) => ({ value, label: label(value) }))]
}
function byLabel<T extends string | number>(a: FilterOption<T>, b: FilterOption<T>): number {
  return a.label.localeCompare(b.label, 'ru', { numeric: true })
}

const subdivisionById = computed(() => new Map(structure.subdivisions.map((s) => [s.id, s])))
const subdivisionName = (id: number) => {
  const unit = subdivisionById.value.get(id)
  return unit ? subdivisionShortLabel(unit) : `Подразделение #${id}`
}
const levelName = (level: string) => educationLevelLabel(level) || 'Не указан'
const directionLabel = (id: number) => {
  const d = structure.directions.find((item) => item.id === id)
  return d ? `${d.code || '—'} · ${d.profile_name}` : `Направление #${id}`
}
const groupsInSubdivisions = computed(() => structure.studyGroups.filter((g) => inList(subdivisionFilter.value, g.subdivision_id)))
const groupsInLevels = computed(() => groupsInSubdivisions.value.filter((g) => inList(levelFilter.value, g.education_level)))
const groupsInCourses = computed(() => groupsInLevels.value.filter((g) => inList(courseFilter.value, g.course)))
const groupsInDirections = computed(() => groupsInCourses.value.filter((g) => inList(directionFilter.value, g.direction_id)))

const subdivisionFilterOptions = computed<FilterOption<number>[]>(() => withSelected(
  [...new Set(structure.studyGroups.map((g) => g.subdivision_id).filter((id): id is number => id != null))]
    .map((id) => ({ value: id, label: subdivisionName(id) })).sort(byLabel),
  subdivisionFilter.value, subdivisionName,
))
const levelFilterOptions = computed<FilterOption<string>[]>(() => {
  const present = new Set(groupsInSubdivisions.value.map((g) => g.education_level))
  return withSelected(
    [...EDUCATION_LEVEL_ORDER, ''].filter((l) => present.has(l)).map((l) => ({ value: l, label: levelName(l) })),
    levelFilter.value, levelName,
  )
})
const courseFilterOptions = computed<FilterOption<number>[]>(() => withSelected(
  [...new Set(groupsInLevels.value.map((g) => g.course).filter((c): c is number => c != null))]
    .sort((a, b) => a - b).map((c) => ({ value: c, label: courseLabel(c) })),
  courseFilter.value, courseLabel,
))
const directionFilterOptions = computed<FilterOption<number>[]>(() => withSelected(
  [...new Set(groupsInCourses.value.map((g) => g.direction_id))]
    .map((id) => ({ value: id, label: directionLabel(id) })).sort(byLabel),
  directionFilter.value, directionLabel,
))
const groupFilterOptions = computed<FilterOption<number>[]>(() => withSelected(
  groupsInDirections.value.map((g) => ({ value: g.id, label: g.title })).sort(byLabel),
  groupFilter.value, (id) => groupById.value.get(id)?.title || `Группа #${id}`,
))
const fundingFilterOptions: FilterOption<string>[] = [
  { value: 'budget', label: 'Бюджет' },
  { value: 'contract', label: 'По договору' },
  { value: FUNDING_NOT_SET, label: 'Не указан' },
]

// Уровня и курса среди условий сервера нет: они переводятся в список учебных
// групп, подходящих под все групповые фильтры сразу.
const groupIdsForQuery = computed<number[] | null>(() => {
  if (levelFilter.value === null && courseFilter.value === null) return groupFilter.value
  const ids = groupsInDirections.value.map((g) => g.id)
  return groupFilter.value === null ? ids : ids.filter((id) => groupFilter.value!.includes(id))
})

const filterCount = computed(() => activeFilterCount(
  subdivisionFilter.value, levelFilter.value, courseFilter.value, directionFilter.value, groupFilter.value, fundingFilter.value,
))
const hasActiveFilters = computed(() => Boolean(search.value.trim() || filterCount.value))
// Пустой список в любом фильтре — заведомо пустая выборка: запрос не нужен.
const nothingSelected = computed(() => [
  subdivisionFilter.value, directionFilter.value, groupIdsForQuery.value, fundingFilter.value,
].some((value) => value?.length === 0))
const pageNum = computed(() => Math.max(1, Number(page.value) || 1))

// Условия выборки. Ими же параметризуется выгрузка, поэтому «Экспорт» и таблица
// гарантированно отбирают одни и те же строки.
const queryFilters = computed<Omit<ProfileFilters, 'kind' | 'limit' | 'offset'>>(() => ({
  search: search.value.trim(),
  subdivision_id: subdivisionFilter.value ?? undefined,
  direction_id: directionFilter.value ?? undefined,
  study_group_id: groupIdsForQuery.value ?? undefined,
  funding_type: fundingFilter.value ?? undefined,
  sort: sort.value as ProfileSort,
  order: dir.value as 'asc' | 'desc',
}))

// «Последний вход» — служебная колонка: данные учётки бэкенд отдаёт только тем,
// кто вправе управлять людьми, у остальных она была бы пустой у всех строк.
const columns = computed<Column<Profile>[]>(() => {
  const base: Column<Profile>[] = [
    { key: 'full_name', label: 'ФИО', sortable: true, mobile: 'primary', width: '28%' },
    { key: 'group', label: 'Учебная группа', sortable: true },
    { key: 'direction', label: 'Направление', mobile: 'block' },
    { key: 'profile_name', label: 'Профиль', mobile: 'block' },
    { key: 'funding', label: 'Вид затрат', width: '140px' },
    { key: 'status', label: 'Статус', align: 'center' },
  ]
  if (can.canSeeAccountDetails() && rows.value.some((p) => p.account_visible)) {
    base.push({ key: 'last_login', label: 'Последний вход' })
  }
  return base
})

function onSort(key: string) {
  if (sort.value === key) dir.value = dir.value === 'asc' ? 'desc' : 'asc'
  else {
    sort.value = key
    dir.value = 'asc'
  }
  page.value = '1'
}

function openProfile(p: Profile) {
  router.push(`/structure/students/${p.id}`)
}

function resetFilters() {
  search.value = ''
  subdivision.value = ''
  level.value = ''
  course.value = ''
  direction.value = ''
  group.value = ''
  funding.value = ''
  page.value = '1'
}

// Гонка ответов: при быстром наборе в поиске ответы возвращаются не в том
// порядке, в каком ушли запросы, и более старый мог перезаписать более новый.
// Показываем только ответ на последний отправленный запрос.
let requestId = 0

async function load(silent = false) {
  if (!silent) {
    loading.value = true
    error.value = ''
  }
  const current = ++requestId
  const structureReady = Promise.all([
    structure.ensureSubdivisionsLoaded(),
    structure.ensureDirectionsLoaded(),
    structure.ensureStudyGroupsLoaded(),
  ])
  try {
    // Уровень и курс превращаются в список групп только по загруженному
    // справочнику групп: без него список вышел бы пустым, а не «ещё неизвестным».
    if (levelFilter.value !== null || courseFilter.value !== null) await structureReady
    if (current !== requestId) return
    if (nothingSelected.value) {
      rows.value = []
      total.value = 0
      void structureReady.catch(() => {})
      return
    }
    const [res] = await Promise.all([
      fetchProfiles({
        ...queryFilters.value,
        kind: 'student',
        limit: pageSize.value,
        offset: (pageNum.value - 1) * pageSize.value,
      }),
      structureReady,
    ])
    if (current !== requestId) return
    rows.value = res.items
    total.value = res.total
  } catch (e) {
    if (current !== requestId) return
    if (!silent) error.value = e instanceof Error ? e.message : 'Не удалось загрузить студентов'
  } finally {
    if (!silent && current === requestId) loading.value = false
  }
}

// Любое изменение отбора или страницы — новый запрос к серверу: страницу
// формирует база, а не браузер.
watch([queryFilters, page, pageSize], () => load())

onMounted(load)
useAutoRefresh(() => load(true), { intervalMs: 30_000 })
</script>

<template>
  <div class="page">
    <PageHeader title="Студенты" description="Обучающиеся института. Нажмите на строку, чтобы открыть профиль.">
      <template #actions>
        <button
          v-if="can.canExportProfiles()"
          class="btn btn-secondary"
          type="button"
          :disabled="loading || total === 0"
          @click="exportOpen = true"
        >
          Экспорт
        </button>
        <button
          v-if="can.canEditStudent()"
          class="btn btn-primary"
          type="button"
          @click="router.push('/structure/students/new')"
        >
          Создать студента
        </button>
      </template>
    </PageHeader>

    <ProfileExportModal
      :open="exportOpen"
      kind="students"
      :filters="queryFilters"
      :count="total"
      @close="exportOpen = false"
    />

    <FilterBar
      :search="search"
      search-placeholder="Поиск по ФИО…"
      :active-count="filterCount"
      @update:search="(v) => { search = v; page = '1' }"
    >
      <CheckboxFilter v-model="subdivisionFilter" class="field filter-field" :options="subdivisionFilterOptions"
        aria-label="Кафедры" all-label="Все кафедры" hide-label />
      <CheckboxFilter v-model="levelFilter" class="field filter-field" :options="levelFilterOptions"
        aria-label="Уровень образования" all-label="Все уровни" hide-label />
      <CheckboxFilter v-model="courseFilter" class="field filter-field" :options="courseFilterOptions"
        aria-label="Курсы" all-label="Все курсы" hide-label />
      <CheckboxFilter v-model="directionFilter" class="field filter-field" :options="directionFilterOptions"
        aria-label="Направления" all-label="Все направления" hide-label />
      <CheckboxFilter v-model="groupFilter" class="field filter-field" :options="groupFilterOptions"
        aria-label="Учебные группы" all-label="Все группы" hide-label />
      <CheckboxFilter v-model="fundingFilter" class="field filter-field" :options="fundingFilterOptions"
        aria-label="Вид затрат" all-label="Все виды затрат" hide-label />
    </FilterBar>

    <FilterResultsBar v-if="hasActiveFilters" :count="total" @reset="resetFilters" />

    <ErrorBanner v-if="error" :message="error" @retry="load" />

    <DataTable
      :columns="columns"
      :rows="rows"
      :loading="loading"
      :sort-key="sort"
      :sort-dir="(dir as 'asc' | 'desc')"
      :page="pageNum"
      :page-size="pageSize"
      :page-size-options="PAGE_SIZE_OPTIONS"
      :total="total"
      empty-message="Студенты не найдены"
      clickable
      @sort="onSort"
      @update:page="(p) => (page = String(p))"
      @update:page-size="(s) => { size = String(s); page = '1' }"
      @row-click="openProfile"
    >
      <template #cell-full_name="{ row }">
        <span class="student-list-person">
          <span class="student-list-avatar" aria-hidden="true">
            <img v-if="row.avatar_url" :src="row.avatar_url" alt="" />
            <span v-else>{{ personInitials(row) || '—' }}</span>
          </span>
          <RouterLink :to="`/structure/students/${row.id}`" class="table-link" @click.stop>
            {{ row.full_name }}
          </RouterLink>
        </span>
      </template>
      <template #cell-group="{ row }">{{ groupTitle(row) }}</template>
      <template #cell-direction="{ row }">{{ directionCode(row) }}</template>
      <template #cell-profile_name="{ row }">{{ profileName(row) }}</template>
      <template #cell-funding="{ row }"><span class="nowrap">{{ fundingTypeLabel(row.funding_type) }}</span></template>
      <template #cell-last_login="{ row }">
        <span class="table-note nowrap">{{ lastLoginLabel(row.last_login_at, row.has_account) }}</span>
      </template>
      <template #cell-status="{ row }">
        <span :class="row.is_active ? 'badge-pass' : 'badge-inactive'">
          {{ row.is_active ? 'Активен' : 'Отключён' }}
        </span>
      </template>
    </DataTable>
  </div>
</template>

<style scoped>
.student-list-person {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}
@media (min-width: 769px) {
  .student-list-person .table-link {
    white-space: nowrap;
  }
}
.student-list-avatar {
  display: grid;
  place-items: center;
  width: 32px;
  height: 32px;
  flex: 0 0 32px;
  overflow: hidden;
  border: 1px solid var(--border);
  border-radius: 50%;
  background: var(--accent-soft);
  color: var(--accent-text);
  font-size: 0.68rem;
  font-weight: 700;
}
.student-list-avatar img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
</style>
