<script setup lang="ts">
import { computed, onActivated, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  getScienceMeta,
  listAllPublications,
  listMyPublications,
  type Publication,
  type PublicationList,
  type ScienceMeta,
} from '@/api/science'
import { HttpError } from '@/api/errors'
import { useQuerySync } from '@/composables/useQuerySync'
import FilterBar from '@/components/ui/FilterBar.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'

// Статьи от новых к старым. Общий список фильтруется по трём типам и годам.
const props = defineProps<{
  mode: 'mine' | 'all'
  emptyMessage: string
}>()

const emit = defineEmits<{ (e: 'loaded', value: PublicationList): void }>()

const router = useRouter()
const PAGE_SIZE = 20

const meta = ref<ScienceMeta | null>(null)
const data = ref<PublicationList | null>(null)
const loading = ref(false)
const error = ref('')

const search = ref('')
const type = ref('')
const database = ref('')
const yearFrom = ref('')
const yearTo = ref('')
const page = ref('1')
useQuerySync({ q: search, type, from: yearFrom, to: yearTo, page, ...(props.mode === 'mine' ? { db: database } : {}) })

const allTypes: SelectOption<string>[] = [
  { value: '', label: 'Все типы' },
  { value: 'ARTICLE', label: 'Статья' },
  { value: 'ABSTRACT', label: 'Тезисы' },
  { value: 'OTHER', label: 'Другое' },
]
watch(type, value => {
  if (props.mode === 'all' && !allTypes.some(option => option.value === value)) type.value = ''
}, { immediate: true })

const pageNum = computed(() => Math.max(1, Number(page.value) || 1))
watch([search, type, database, yearFrom, yearTo], () => { page.value = '1' })

const typeOptions = computed<SelectOption<string>[]>(() => props.mode === 'all' ? allTypes : [
  { value: '', label: 'Все типы' },
  ...(meta.value?.publication_types ?? []).map((t) => ({ value: t.code, label: t.title })),
])
const dbOptions = computed<SelectOption<string>[]>(() => [
  { value: '', label: 'Все базы' },
  ...(meta.value?.indexing_databases ?? []).map((t) => ({ value: t.code, label: t.title })),
])
const activeFilters = computed(
  () =>
    (type.value ? 1 : 0) +
    (props.mode === 'mine' && database.value ? 1 : 0) +
    (yearFrom.value || yearTo.value ? 1 : 0),
)

const columns = computed<Column<Publication>[]>(() => [
  { key: 'title', label: 'Статья', mobile: 'primary' },
  ...(props.mode === 'all' ? [{ key: 'staff_authors', label: 'Сотрудники', width: '220px' } as Column<Publication>] : []),
  { key: 'year', label: 'Год', width: '80px', align: 'right' },
])

function year(value: string): number | undefined {
  return /^\d{4}$/.test(value.trim()) ? Number(value.trim()) : undefined
}

async function load() {
  loading.value = true
  error.value = ''
  const filters = {
    search: search.value,
    type: type.value,
    database: props.mode === 'mine' ? database.value : undefined,
    year_from: year(yearFrom.value),
    year_to: year(yearTo.value),
    page: pageNum.value,
    page_size: PAGE_SIZE,
  }
  try {
    data.value = props.mode === 'mine' ? await listMyPublications(filters) : await listAllPublications(filters)
    emit('loaded', data.value)
  } catch (err) {
    error.value = err instanceof HttpError ? err.message : 'Не удалось загрузить статьи'
  } finally {
    loading.value = false
  }
}

async function loadMeta() {
  if (props.mode === 'all') return
  try {
    meta.value = await getScienceMeta()
  } catch {
    // Фильтры без справочников просто останутся короче; список грузится отдельно.
  }
}

onMounted(() => {
  void loadMeta()
  void load()
})
watch([search, type, database, yearFrom, yearTo, page], load)
let activatedOnce = false
onActivated(() => {
  if (!activatedOnce) {
    activatedOnce = true
    return
  }
  void load()
})

function open(row: Publication) {
  router.push({ name: props.mode === 'all' ? 'science-all-publication' : 'science-publication', params: { id: row.id } })
}

const hasFilters = computed(() => Boolean(search.value) || activeFilters.value > 0)

function digits(event: Event): string {
  return (event.target as HTMLInputElement).value.replace(/\D/g, '').slice(0, 4)
}

defineExpose({ reload: load })
</script>

<template>
  <div class="sc-publications-list">
    <ErrorBanner v-if="error" :message="error" @retry="load" />

    <FilterBar v-model:search="search" search-placeholder="Название, автор, журнал или DOI..." :active-count="activeFilters">
        <label class="field">
          <span class="field-label sr-only">Тип</span>
          <SelectMenu v-model="type" :options="typeOptions" aria-label="Тип" />
        </label>
        <label v-if="mode === 'mine'" class="field">
          <span class="field-label sr-only">База</span>
          <SelectMenu v-model="database" :options="dbOptions" aria-label="База индексации" />
        </label>
        <label class="field">
          <span class="field-label sr-only">Год с</span>
          <input :value="yearFrom" class="input sc-year" inputmode="numeric" maxlength="4" placeholder="Год с" aria-label="Год с" @input="yearFrom = digits($event)" />
        </label>
        <label class="field">
          <span class="field-label sr-only">Год по</span>
          <input :value="yearTo" class="input sc-year" inputmode="numeric" maxlength="4" placeholder="Год по" aria-label="Год по" @input="yearTo = digits($event)" />
        </label>
    </FilterBar>

    <DataTable
      :columns="columns"
      :rows="data?.items ?? []"
      row-key="id"
      :loading="loading"
      clickable
      :empty-message="hasFilters ? 'Ничего не найдено — измените запрос или фильтры' : emptyMessage"
      :page="pageNum"
      :page-size="PAGE_SIZE"
      :total="data?.total ?? 0"
      @row-click="open"
      @update:page="(value: number) => (page = String(value))"
    >
      <template #cell-title="{ row }">
        <div class="sc-title">{{ row.title }}</div>
        <div v-if="row.authors" class="sc-muted sc-small sc-line">{{ row.authors }}</div>
        <div class="sc-meta sc-muted sc-small">
          <span v-if="row.journal">{{ row.journal }}</span>
          <span v-if="row.doi" class="sc-doi">{{ row.doi }}</span>
          <span>{{ row.publication_type_title }}</span>
        </div>
        <div v-if="row.indexing.length || row.needs_review" class="sc-pills">
          <span v-for="idx in row.indexing" :key="idx.code" class="sc-pill">{{ idx.title }}</span>
          <span v-if="row.needs_review" class="sc-warning"><Icon name="alert" :size="14" /> требует уточнения</span>
        </div>
      </template>
      <template #cell-staff_authors="{ row }">
        <div v-for="a in row.staff_authors" :key="a.profile_id" class="sc-small">{{ a.full_name }}</div>
      </template>
      <template #cell-year="{ row }">
        <span class="sc-muted">{{ row.year ?? '—' }}</span>
      </template>
    </DataTable>
  </div>
</template>
