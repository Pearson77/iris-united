<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  fetchProfileFilters,
  fetchProfiles,
  type Profile,
  type ProfileFilterFacets,
  type ProfileFilters,
  type ProfileSort,
} from '@/api/profiles'
import { useStructureStore } from '@/stores/structure'
import { useQuerySync } from '@/composables/useQuerySync'
import { useCan } from '@/composables/useCan'
import { useAutoRefresh } from '@/composables/useAutoRefresh'
import { roleLabel } from '@/utils/roleLabel'
import { personInitials } from '@/utils/personName'
import { lastLoginLabel } from '@/utils/accountActivity'
import PageHeader from '@/components/ui/PageHeader.vue'
import FilterBar from '@/components/ui/FilterBar.vue'
import FilterResultsBar from '@/components/ui/FilterResultsBar.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import CheckboxFilter, { type FilterOption } from '@/components/ui/CheckboxFilter.vue'
import { activeFilterCount, listParam } from '@/utils/tableFilters'
import { collapseToDepartments, subdivisionShortLabel } from '@/utils/subdivisionLabel'
import ProfileExportModal from '@/components/profile/ProfileExportModal.vue'

// Общий перечень сотрудников института (профили, без студентов). Строка ведёт в
// профиль. Поиск по ФИО + фильтры с флажками по подразделениям и ролям.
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
const role = ref('')
// По умолчанию — сортировка по роли от высшей к низшей (sort=position, dir=asc:
// сначала руководство — так же, как раньше сортировал клиент).
const sort = ref('position')
const dir = ref('asc')
const page = ref('1')
const size = ref('25')
const PAGE_SIZE_OPTIONS = [10, 25, 50]

useQuerySync({ q: search, sub: subdivision, role, sort, dir, page, size })
const subdivisionFilter = listParam(subdivision, 'number')
const roleFilter = listParam(role, 'string')

// Размер страницы из URL/селектора; неизвестные значения нормализуем к 25.
const pageSize = computed(() => {
  const n = Number(size.value)
  return PAGE_SIZE_OPTIONS.includes(n) ? n : 25
})

// Смена фильтра возвращает на первую страницу: со страницы 5 после ввода поиска
// пользователь иначе попадал на пустой экран.
watch([search, subdivision, role], () => {
  page.value = '1'
})

// Варианты фильтров приходят с сервера и считаются по всей области доступа.
// Раньше они собирались из загруженного списка людей — с серверной пагинацией
// так нельзя: на экране 25 человек, и фильтр «Все роли» сузился бы до их ролей.
const facets = ref<ProfileFilterFacets>({ roles: [], subdivision_ids: [] })

const roleOptions = computed(() => facets.value.roles)

// У кого охват ограничен своими подразделениями, в фильтре не должно быть чужих —
// выбор такого пункта давал бы гарантированно пустой список.
const filterableSubdivisions = computed(() => {
  if (can.canViewAllEmployees()) return structure.subdivisions
  const visible = new Set(facets.value.subdivision_ids)
  return structure.subdivisions.filter((s) => visible.has(s.id))
})

// Подразделения, подчинённые кафедре, в таблице показываются самой кафедрой —
// поэтому и в фильтре их нет, а выбор кафедры находит и их сотрудников.
const subdivisionById = computed(() => new Map(structure.subdivisions.map((s) => [s.id, s])))
const shownAs = (id: number) => collapseToDepartments([id], subdivisionById.value)[0]?.id ?? id
const subdivisionFilterOptions = computed<FilterOption<number>[]>(() =>
  filterableSubdivisions.value
    .filter((s) => shownAs(s.id) === s.id)
    .map((s) => ({ value: s.id, label: subdivisionShortLabel(s) }))
    .sort((a, b) => a.label.localeCompare(b.label, 'ru', { numeric: true })),
)
const roleFilterOptions = computed<FilterOption<string>[]>(() =>
  roleOptions.value.map((r) => ({ value: r.code, label: r.name })),
)

const filterCount = computed(() => activeFilterCount(subdivisionFilter.value, roleFilter.value))
const hasActiveFilters = computed(() => Boolean(search.value.trim() || filterCount.value))
// Снятые все флажки — пустая выборка; сервер такого фильтра не знает, поэтому
// запрос не отправляем и сразу показываем пустую таблицу.
const nothingSelected = computed(() => subdivisionFilter.value?.length === 0 || roleFilter.value?.length === 0)
const pageNum = computed(() => Math.max(1, Number(page.value) || 1))

// Условия выборки. Ими же параметризуется выгрузка, поэтому «Экспорт» и таблица
// гарантированно отбирают одни и те же строки.
const queryFilters = computed<Omit<ProfileFilters, 'kind' | 'limit' | 'offset'>>(() => ({
  search: search.value.trim(),
  subdivision_id: subdivisionFilter.value === null ? undefined : [...new Set([
    ...subdivisionFilter.value,
    ...structure.subdivisions.filter((s) => subdivisionFilter.value!.includes(shownAs(s.id))).map((s) => s.id),
  ])],
  role: roleFilter.value ?? undefined,
  sort: sort.value as ProfileSort,
  order: dir.value as 'asc' | 'desc',
}))

// Колонки «Логин» и «Последний вход» — служебные: бэкенд отдаёт данные учётки
// только тем, кто вправе управлять людьми, у остальных там всегда было бы «Нет».
const columns = computed<Column<Profile>[]>(() => {
  const base: Column<Profile>[] = [
    { key: 'full_name', label: 'ФИО', sortable: true, mobile: 'primary' },
    { key: 'position', label: 'Должность / роль', sortable: true },
    { key: 'subdivisions', label: 'Подразделения', mobile: 'block' },
  ]
  if (can.canSeeAccountDetails() && rows.value.some((p) => p.account_visible)) {
    base.push({ key: 'login', label: 'Логин', align: 'center' })
    base.push({ key: 'last_login', label: 'Последний вход' })
  }
  return base
})

// Заведующий и ниже видят только своё подразделение — говорим об этом прямо, иначе
// неполный список читается как потерянные данные.
const description = computed(() =>
  can.canViewAllEmployees()
    ? 'Справочник сотрудников института. Нажмите на строку, чтобы открыть профиль.'
    : 'Сотрудники ваших подразделений. Нажмите на строку, чтобы открыть профиль.',
)

const positionOf = (p: Profile) => roleLabel(p.highest_role, p.roles) || p.roles[0]?.name || '—'
// Подразделения в столбце: подчинённые кафедре (её лаборатории и т. п.)
// сворачиваются в саму кафедру, у остальных — сокращение, если оно задано.
const subdivisionsOf = (p: Profile) => {
  const known = new Map<number, { id: number; name: string; short_name?: string; type?: string; parent_id?: number | null }>(
    p.subdivisions.map((ref) => [ref.id, ref]),
  )
  for (const [id, sub] of subdivisionById.value) known.set(id, sub)
  return collapseToDepartments(p.subdivisions.map((ref) => ref.id), known)
    .map(subdivisionShortLabel)
    .join(', ') || '—'
}

function onSort(key: string) {
  if (sort.value === key) dir.value = dir.value === 'asc' ? 'desc' : 'asc'
  else {
    sort.value = key
    dir.value = 'asc'
  }
  page.value = '1'
}

function openProfile(p: Profile) {
  router.push(`/structure/employees/${p.id}`)
}

function resetFilters() {
  search.value = ''
  subdivisionFilter.value = null
  roleFilter.value = null
  page.value = '1'
}

// Гонка ответов: при быстром наборе в поиске ответы возвращаются не в том
// порядке, в каком ушли запросы, и более старый мог перезаписать более новый.
let requestId = 0

async function load(silent = false) {
  if (!silent) {
    loading.value = true
    error.value = ''
  }
  const current = ++requestId
  if (nothingSelected.value) {
    rows.value = []
    total.value = 0
    if (!silent) loading.value = false
    return
  }
  try {
    const [res] = await Promise.all([
      fetchProfiles({
        ...queryFilters.value,
        kind: 'staff',
        limit: pageSize.value,
        offset: (pageNum.value - 1) * pageSize.value,
      }),
      structure.ensureSubdivisionsLoaded(),
    ])
    if (current !== requestId) return
    rows.value = res.items
    total.value = res.total
  } catch (e) {
    if (current !== requestId) return
    if (!silent) error.value = e instanceof Error ? e.message : 'Не удалось загрузить сотрудников'
  } finally {
    if (!silent && current === requestId) loading.value = false
  }
}

// Варианты фильтров от отбора не зависят — запрашиваем один раз. Ошибку глушим:
// без справочника ролей список работает, просто фильтр по роли будет пуст.
async function loadFacets() {
  try {
    facets.value = await fetchProfileFilters('staff')
  } catch {
    facets.value = { roles: [], subdivision_ids: [] }
  }
}

// Любое изменение отбора или страницы — новый запрос к серверу.
watch([queryFilters, page, pageSize], () => load())

onMounted(() => {
  loadFacets()
  return load()
})
useAutoRefresh(() => load(true), { intervalMs: 30_000 })
</script>

<template>
  <div class="page">
    <PageHeader title="Сотрудники" :description="description">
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
          v-if="can.canEditEmployee()"
          class="btn btn-primary"
          type="button"
          @click="router.push('/structure/employees/new')"
        >
          Создать сотрудника
        </button>
      </template>
    </PageHeader>

    <ProfileExportModal
      :open="exportOpen"
      kind="employees"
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
      <CheckboxFilter
        v-model="subdivisionFilter"
        class="field filter-field"
        :options="subdivisionFilterOptions"
        aria-label="Подразделения"
        all-label="Все подразделения"
        hide-label
      />
      <CheckboxFilter
        v-model="roleFilter"
        class="field filter-field"
        :options="roleFilterOptions"
        aria-label="Роли"
        all-label="Все роли"
        hide-label
      />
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
      empty-message="Сотрудники не найдены"
      clickable
      @sort="onSort"
      @update:page="(p) => (page = String(p))"
      @update:page-size="(s) => { size = String(s); page = '1' }"
      @row-click="openProfile"
    >
      <template #cell-full_name="{ row }">
        <span class="employee-list-person">
          <span class="employee-list-avatar" aria-hidden="true">
            <img v-if="row.avatar_url" :src="row.avatar_url" alt="" />
            <span v-else>{{ personInitials(row) || '—' }}</span>
          </span>
          <RouterLink :to="`/structure/employees/${row.id}`" class="table-link" @click.stop>{{ row.full_name }}</RouterLink>
        </span>
      </template>
      <template #cell-position="{ row }">{{ positionOf(row) }}</template>
      <template #cell-subdivisions="{ row }">{{ subdivisionsOf(row) }}</template>
      <template #cell-login="{ row }">
        <span v-if="row.has_account" class="badge-pass">Есть</span>
        <span v-else class="badge-inactive">Нет</span>
      </template>
      <template #cell-last_login="{ row }">
        <span class="table-note nowrap">{{ lastLoginLabel(row.last_login_at, row.has_account) }}</span>
      </template>
    </DataTable>
  </div>
</template>

<style scoped>
.employee-list-person {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}
.employee-list-avatar {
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
.employee-list-avatar img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
</style>
