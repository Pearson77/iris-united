<script setup lang="ts">
import { computed, onActivated, onMounted, reactive, ref, watch } from 'vue'
import { exportStudyGroups, type StudyGroup } from '@/api/studyGroups'
import { useStructureStore } from '@/stores/structure'
import { useAuthStore } from '@/stores/auth'
import { useCan } from '@/composables/useCan'
import { useQuerySync } from '@/composables/useQuerySync'
import { useAutoRefresh } from '@/composables/useAutoRefresh'
import { useToast } from '@/composables/useToast'
import { triggerBase64Download } from '@/utils/downloads'
import PageHeader from '@/components/ui/PageHeader.vue'
import FilterBar from '@/components/ui/FilterBar.vue'
import FilterResultsBar from '@/components/ui/FilterResultsBar.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import { useRoute, useRouter } from 'vue-router'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
import CheckboxFilter, { type FilterOption } from '@/components/ui/CheckboxFilter.vue'
import { courseLabel, educationLevelFromTitle, educationLevelLabel, EDUCATION_LEVEL_ORDER } from '@/utils/course'
import { activeFilterCount, applyFacets, facetOptions, listParam, type Facets } from '@/utils/tableFilters'
import { subdivisionShortLabel } from '@/utils/subdivisionLabel'

const store = useStructureStore()
const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const can = useCan()
const toast = useToast()

const error = ref('')
const loading = computed(() => store.studyGroupsLoading && !store.hasLoadedStudyGroups)

const search = ref('')
const sub = ref('')
// Фильтр направлений — по шифру: у одного шифра бывает несколько направлений
// (по профилям), а в меню нужен только код. `direction` (id направлений)
// остаётся ради старых ссылок и переводится в шифры, как только загружены
// направления.
const code = ref('')
const direction = ref('')
const profile = ref('')
const level = ref('')
const course = ref('')
const sort = ref('title')
const dir = ref('asc')
const page = ref('1')
const size = ref('25')
const PAGE_SIZE_OPTIONS = [10, 25, 50]
useQuerySync({ q: search, sub, code, direction, profile, level, course, sort, dir, page, size })
const subFilter = listParam(sub, 'number')
const codeFilter = listParam(code, 'string')
const legacyDirectionIds = listParam(direction, 'number')
const profileFilter = listParam(profile, 'number')
const levelFilter = listParam(level, 'string')
const courseFilter = listParam(course, 'number')

// Размер страницы из URL/селектора; неизвестные значения нормализуем к 25.
const pageSize = computed(() => {
  const n = Number(size.value)
  return PAGE_SIZE_OPTIONS.includes(n) ? n : 25
})
const pageNum = computed(() => Math.max(1, Number(page.value) || 1))

// Смена любого фильтра возвращает на первую страницу: иначе пользователь со
// страницы 5 после ввода поиска попадает на пустой экран.
watch([search, sub, code, profile, level, course], () => {
  page.value = '1'
})

watch([legacyDirectionIds, () => store.directions], ([ids]) => {
  if (ids === null || !store.directions.length) return
  const codes = [...new Set(store.directions.filter((d) => ids.includes(d.id)).map((d) => d.code))]
  // Неизвестные id (направление удалили) не сужают таблицу до пустой.
  if (codes.length) code.value = codes.join(',')
  direction.value = ''
}, { immediate: true })

// При возврате из кеша KeepAlive перечитываем direction из URL, чтобы
// фильтр по направлению применялся при переходе со страницы направлений.
onActivated(() => {
  code.value = typeof route.query.code === 'string' ? route.query.code : ''
  direction.value = typeof route.query.direction === 'string' ? route.query.direction : ''
})

const curatorName = (g: StudyGroup) => g.curators[0]?.full_name || '—'
const curatorOf = (g: StudyGroup) => g.curators[0] ?? null
const groupCourseLabel = (g: StudyGroup) => courseLabel(g.course)
const groupLevelLabel = (g: StudyGroup) => educationLevelLabel(g.education_level) || '—'
// Короткий код кафедры, если задан; иначе полное название группы-кафедры.
const subdivisionShort = (g: StudyGroup) =>
  store.subdivisions.find((s) => s.id === g.subdivision_id)?.short_name || g.subdivision_name || '—'

// Значение группы для активного ключа сортировки (все — строковые). Пустые
// значения приводим к '', чтобы не мешался «—» из отображаемых заглушек.
function sortValue(g: StudyGroup): string {
  switch (sort.value) {
    case 'direction_code':
      return g.direction_code || ''
    case 'profile_name':
      return g.profile_name || ''
    case 'subdivision_name':
      return store.subdivisions.find((s) => s.id === g.subdivision_id)?.short_name || g.subdivision_name || ''
    case 'curator':
      return g.curators[0]?.full_name || ''
    case 'education':
      return educationLevelLabel(g.education_level)
    case 'course':
      // Сортировка по курсу: числовой префикс, чтобы «2 курс» шёл после «10 курс» корректно.
      return g.course != null ? String(g.course).padStart(3, '0') : ''
    case 'title':
    default:
      return g.title
  }
}

// --- Фильтры столбцов в духе автофильтра Excel ------------------------------
// Варианты каждого фильтра — значения, встречающиеся в группах, которые
// прошли поиск и остальные фильтры, с числом таких групп. Пустое значение
// (нет профиля, кафедры, курса) — отдельный вариант, его можно отметить.
const EMPTY = 0
const subdivisionLabel = (id: number) => {
  if (id === EMPTY) return 'Не указана'
  const unit = store.subdivisions.find((s) => s.id === id)
  return unit ? subdivisionShortLabel(unit) : store.studyGroups.find((g) => g.subdivision_id === id)?.subdivision_name || `#${id}`
}
const profileLabel = (id: number) => id === EMPTY ? 'Не указан'
  : store.directionProfiles.find((p) => p.id === id)?.name || store.studyGroups.find((g) => g.profile_id === id)?.profile_name || `Профиль #${id}`

const searched = computed(() => {
  const q = search.value.trim().toLocaleLowerCase('ru')
  if (!q) return store.studyGroups
  return store.studyGroups.filter((g) =>
    `${g.title} ${g.direction_code || ''} ${g.direction_name || ''} ${g.profile_name || ''}`.toLocaleLowerCase('ru').includes(q))
})
const facets = computed<Facets<StudyGroup>>(() => ({
  sub: { selected: subFilter.value, values: (g) => [g.subdivision_id ?? EMPTY], label: subdivisionLabel },
  level: {
    selected: levelFilter.value,
    values: (g) => [g.education_level || ''],
    label: (l: string) => educationLevelLabel(l) || 'Не указан',
    order: (a: string, b: string) => [...EDUCATION_LEVEL_ORDER, ''].indexOf(a) - [...EDUCATION_LEVEL_ORDER, ''].indexOf(b),
  },
  course: {
    selected: courseFilter.value,
    values: (g) => [g.course ?? EMPTY],
    label: (c: number) => c === EMPTY ? 'Не указан' : courseLabel(c),
    order: (a: number, b: number) => (a || 99) - (b || 99),
  },
  code: { selected: codeFilter.value, values: (g) => [g.direction_code || ''], label: (c: string) => c || 'Без шифра' },
  profile: { selected: profileFilter.value, values: (g) => [g.profile_id ?? EMPTY], label: profileLabel },
}))
const options = <V extends string | number>(key: string) => computed<FilterOption<V>[]>(() => facetOptions<StudyGroup, V>(searched.value, facets.value, key))
const subFilterOptions = options<number>('sub')
const levelFilterOptions = options<string>('level')
const courseFilterOptions = options<number>('course')
const codeFilterOptions = options<string>('code')
const profileFilterOptions = options<number>('profile')

const rows = computed(() => {
  const factor = dir.value === 'desc' ? -1 : 1
  return applyFacets(searched.value, facets.value)
    .sort((a, b) => sortValue(a).localeCompare(sortValue(b), 'ru', { numeric: true }) * factor)
})
const total = computed(() => rows.value.length)
const paged = computed(() => {
  const start = (pageNum.value - 1) * pageSize.value
  return rows.value.slice(start, start + pageSize.value)
})

const filterCount = computed(() => activeFilterCount(
  subFilter.value, levelFilter.value, courseFilter.value, codeFilter.value, profileFilter.value,
))
const hasActiveFilters = computed(() => Boolean(search.value.trim() || filterCount.value))

// --- Выгрузка перечня ---------------------------------------------------------------------
// В файл идут все строки после фильтров и в текущей сортировке, а не только
// текущая страница: сервер получает их id по порядку и сам собирает XLSX.
const exporting = ref(false)

async function downloadList() {
  if (exporting.value) return
  exporting.value = true
  try {
    triggerBase64Download(await exportStudyGroups(rows.value.map((r) => r.id)))
  } catch (e) {
    toast.error(e instanceof Error ? e.message : 'Не удалось выгрузить список групп')
  } finally {
    exporting.value = false
  }
}

function resetFilters() {
  search.value = ''
  sub.value = ''
  code.value = ''
  direction.value = ''
  profile.value = ''
  level.value = ''
  course.value = ''
}

const columns: Column<StudyGroup>[] = [
  { key: 'title', label: 'Группа', sortable: true, mobile: 'primary' },
  { key: 'education', label: 'Образование', sortable: true },
  { key: 'course', label: 'Курс', sortable: true },
  { key: 'direction_code', label: 'Шифр направления', sortable: true, mobile: 'block' },
  { key: 'profile_name', label: 'Профиль', sortable: true, mobile: 'block' },
  { key: 'subdivision_name', label: 'Кафедра', sortable: true, mobile: 'hidden' },
  { key: 'curator', label: 'Куратор', sortable: true },
]

function onSort(key: string) {
  if (sort.value === key) dir.value = dir.value === 'asc' ? 'desc' : 'asc'
  else {
    sort.value = key
    dir.value = 'asc'
  }
  page.value = '1'
}

function openGroup(g: StudyGroup) {
  router.push(`/structure/groups/${g.id}`)
}

const formDirectionOptions = computed<SelectOption<number | null>[]>(() =>
  store.directions.map((d) => ({ value: d.id, label: `${d.code} · ${d.name} · ${d.profile_name}` })),
)
const curatorOptions = computed<SelectOption<number | null>[]>(() => [
  { value: null, label: '— не назначен —' },
  ...store.curators.map((c) => ({ value: c.id, label: c.full_name || `#${c.id}` })),
])
// Куратор-студент выбирается из держателей роли `student_curator`: назначить им
// кого попало нельзя — без роли доступа к группе всё равно не будет.
const studentCuratorOptions = computed<SelectOption<number | null>[]>(() => [
  { value: null, label: '— не назначен —' },
  ...store.studentCurators.map((c) => ({ value: c.id, label: c.full_name || `#${c.id}` })),
])

async function load(force = false, silent = false) {
  if (!silent) error.value = ''
  try {
    await Promise.all([
      store.ensureStudyGroupsLoaded(force),
      store.ensureDirectionsLoaded(force),
      store.ensureDirectionProfilesLoaded(force),
      store.ensureSubdivisionsLoaded(force),
      store.ensureCuratorsLoaded(force),
      store.ensureStudentCuratorsLoaded(force),
    ])
  } catch (e) {
    if (!silent) error.value = e instanceof Error ? e.message : 'Не удалось загрузить учебные группы'
  }
}

// --- Редактирование (только для админов). Концепция: 1 группа = 1 куратор. ---
const isModalOpen = ref(false)
const editingId = ref<number | null>(null)
const submitting = ref(false)
const formError = ref('')
const form = reactive({
  title: '',
  direction_id: null as number | null,
  profile_id: null as number | null,
  curator_id: null as number | null,
  student_curator_id: null as number | null,
  slug: '',
  course: null as number | null,
  education_level: '' as string,
})
const isEditing = computed(() => editingId.value !== null)
const formProfileOptions = computed<SelectOption<number | null>[]>(() => {
  const code = store.directions.find((d) => d.id === form.direction_id)?.code
  return [
    { value: null, label: '— не выбран —' },
    ...store.directionProfiles.filter((p) => p.direction_code === code).map((p) => ({ value: p.id, label: p.name })),
  ]
})
watch(() => form.direction_id, () => {
  if (!formProfileOptions.value.some((p) => p.value === form.profile_id)) {
    form.profile_id = store.directions.find((d) => d.id === form.direction_id)?.profile_id ?? null
  }
})

const courseFormOptions: SelectOption<number | null>[] = [
  { value: null, label: '— не указан —' },
  ...[1, 2, 3, 4, 5, 6].map((n) => ({ value: n, label: `${n} курс` })),
]
const levelFormOptions: SelectOption<string>[] = [
  { value: '', label: '— не указан —' },
  { value: 'bachelor', label: 'Бакалавриат' },
  { value: 'master', label: 'Магистратура' },
  { value: 'specialist', label: 'Специалитет' },
  { value: 'postgraduate', label: 'Аспирантура' },
]

function openCreate() {
  editingId.value = null
  form.title = ''
  form.direction_id = store.directions[0]?.id ?? null
  form.profile_id = null
  form.curator_id = null
  form.student_curator_id = null
  form.slug = ''
  form.course = null
  form.education_level = ''
  formError.value = ''
  isModalOpen.value = true
}
function openEdit(group: StudyGroup) {
  editingId.value = group.id
  form.title = group.title
  form.direction_id = group.direction_id
  form.profile_id = group.profile_id
  form.curator_id = group.curators[0]?.id ?? null
  form.student_curator_id = group.student_curators[0]?.id ?? null
  form.slug = group.slug
  form.course = group.course
  form.education_level = group.education_level
  formError.value = ''
  isModalOpen.value = true
}

// Уровень образования выводим из 3-го символа названия (Б/М/С), если не задан вручную.
function onTitleInput() {
  if (!form.education_level) form.education_level = educationLevelFromTitle(form.title)
}
function closeModal() {
  isModalOpen.value = false
}
async function submit() {
  if (!form.title.trim() || form.direction_id == null) {
    formError.value = 'Укажите название и направление'
    return
  }
  submitting.value = true
  formError.value = ''
  try {
    await store.saveStudyGroup(editingId.value, {
      title: form.title.trim(),
      direction_id: form.direction_id,
      profile_id: form.profile_id,
      curator_ids: form.curator_id != null ? [form.curator_id] : [],
      student_curator_ids: form.student_curator_id != null ? [form.student_curator_id] : [],
      course: form.course,
      education_level: form.education_level,
      ...(form.slug.trim() ? { slug: form.slug.trim() } : {}),
    })
    closeModal()
  } catch (e) {
    formError.value = e instanceof Error ? e.message : 'Не удалось сохранить группу'
  } finally {
    submitting.value = false
  }
}

onMounted(() => load())
useAutoRefresh(() => load(true, true), { intervalMs: 30_000 })
</script>

<template>
  <div class="page">
    <PageHeader title="Учебные группы" description="Академические группы института.">
      <template #actions>
        <button
          class="btn btn-secondary"
          type="button"
          :disabled="exporting || loading || total === 0"
          :title="hasActiveFilters ? 'Выгрузить отфильтрованный список' : 'Выгрузить весь список'"
          @click="downloadList"
        >
          {{ exporting ? 'Готовим файл…' : 'Экспорт' }}
        </button>
        <button
          v-if="can.canManageStructure()"
          class="btn btn-primary"
          type="button"
          :disabled="!store.directions.length"
          @click="openCreate"
        >
          Создать группу
        </button>
      </template>
    </PageHeader>

    <FilterBar :search="search" search-placeholder="Поиск по названию…" :active-count="filterCount" @update:search="(v) => (search = v)">
      <CheckboxFilter v-model="subFilter" class="field filter-field" :options="subFilterOptions"
        aria-label="Кафедры" all-label="Все кафедры" hide-label />
      <CheckboxFilter v-model="levelFilter" class="field filter-field" :options="levelFilterOptions"
        aria-label="Уровень образования" all-label="Все уровни" hide-label />
      <CheckboxFilter v-model="courseFilter" class="field filter-field" :options="courseFilterOptions"
        aria-label="Курсы" all-label="Все курсы" hide-label />
      <CheckboxFilter v-model="codeFilter" class="field filter-field" :options="codeFilterOptions"
        aria-label="Направления" all-label="Все направления" hide-label />
      <CheckboxFilter v-model="profileFilter" class="field filter-field" :options="profileFilterOptions"
        aria-label="Профили" all-label="Все профили" hide-label hide-counts />
    </FilterBar>

    <FilterResultsBar v-if="hasActiveFilters" :count="total" @reset="resetFilters" />

    <ErrorBanner v-if="error" :message="error" @retry="() => load(true)" />

    <DataTable
      :columns="columns"
      :rows="paged"
      :loading="loading"
      :sort-key="sort"
      :sort-dir="(dir as 'asc' | 'desc')"
      :page="pageNum"
      :page-size="pageSize"
      :page-size-options="PAGE_SIZE_OPTIONS"
      :total="total"
      empty-message="Учебные группы не найдены"
      clickable
      @sort="onSort"
      @row-click="openGroup"
      @update:page="(p) => (page = String(p))"
      @update:page-size="(s) => { size = String(s); page = '1' }"
    >
      <template #cell-title="{ row }">
        <RouterLink :to="`/structure/groups/${row.id}`" class="table-link" @click.stop>
          <strong class="nowrap">{{ row.title }}</strong>
        </RouterLink>
      </template>
      <template #cell-education="{ row }">{{ groupLevelLabel(row) }}</template>
      <template #cell-course="{ row }"><span class="nowrap">{{ groupCourseLabel(row) }}</span></template>
      <template #cell-direction_code="{ row }">{{ row.direction_code || '—' }}</template>
      <template #cell-profile_name="{ row }">{{ row.profile_name || '—' }}</template>
      <template #cell-subdivision_name="{ row }">{{ subdivisionShort(row) }}</template>
      <template #cell-curator="{ row }">
        <RouterLink
          v-if="curatorOf(row) && auth.canViewEmployees"
          :to="`/structure/employees/${curatorOf(row)!.id}`"
          class="table-link"
          @click.stop
        >{{ curatorOf(row)!.full_name }}</RouterLink>
        <template v-else>{{ curatorName(row) }}</template>
      </template>
      <template v-if="can.canManageStructure()" #actions="{ row }">
        <div class="row-actions">
          <button class="icon-btn icon-btn-sm" type="button" title="Редактировать" @click.stop="openEdit(row)">
            <Icon name="edit" :size="15" />
          </button>
        </div>
      </template>
    </DataTable>

    <Teleport to="body">
      <div v-if="isModalOpen" class="modal-overlay" @click.self="closeModal">
        <section class="modal-panel" role="dialog" aria-modal="true">
          <div class="section-header">
            <h3 class="modal-title">{{ isEditing ? 'Редактирование группы' : 'Новая учебная группа' }}</h3>
            <button class="btn btn-ghost" type="button" @click="closeModal">Закрыть</button>
          </div>
          <ErrorBanner v-if="formError" :message="formError" @retry="submit" />
          <div class="field-grid">
            <label class="field">
              <span class="field-label">Название группы</span>
              <input class="input" v-model="form.title" autocomplete="off" placeholder="ЭФБО-01-24" @input="onTitleInput" />
            </label>
            <label class="field">
              <span class="field-label">Направление</span>
              <SelectMenu v-model="form.direction_id" :options="formDirectionOptions" aria-label="Направление" placeholder="— выберите направление —" />
            </label>
            <label class="field">
              <span class="field-label">Направленность (профиль)</span>
              <SelectMenu v-model="form.profile_id" :options="formProfileOptions" aria-label="Профиль" placeholder="— выберите профиль —" />
            </label>
            <label class="field">
              <span class="field-label">Курс</span>
              <SelectMenu v-model="form.course" :options="courseFormOptions" aria-label="Курс" />
            </label>
            <label class="field">
              <span class="field-label">Уровень образования</span>
              <SelectMenu v-model="form.education_level" :options="levelFormOptions" aria-label="Уровень образования" />
            </label>
            <label class="field">
              <span class="field-label">Куратор</span>
              <SelectMenu v-model="form.curator_id" :options="curatorOptions" aria-label="Куратор" />
            </label>
            <label class="field">
              <span class="field-label">Куратор-студент</span>
              <SelectMenu
                v-model="form.student_curator_id"
                :options="studentCuratorOptions"
                aria-label="Куратор-студент"
              />
            </label>
            <label class="field">
              <span class="field-label">Слаг (необязательно)</span>
              <input class="input" v-model="form.slug" autocomplete="off" placeholder="генерируется автоматически" />
            </label>
          </div>
          <div class="action-row" style="margin-top: 18px">
            <button class="btn btn-primary" type="button" :disabled="submitting" @click="submit">
              {{ submitting ? 'Сохранение…' : isEditing ? 'Сохранить' : 'Создать' }}
            </button>
            <button class="btn btn-secondary" type="button" @click="closeModal">Отмена</button>
          </div>
        </section>
      </div>
    </Teleport>
  </div>
</template>




