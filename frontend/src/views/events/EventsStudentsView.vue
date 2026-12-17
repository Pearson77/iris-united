<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { exportReport, getStudentsReport, type StudentRow } from '@/api/events'
import { HttpError } from '@/api/errors'
import { useQuerySync } from '@/composables/useQuerySync'
import { useToast } from '@/composables/useToast'
import { triggerBase64Download } from '@/utils/downloads'
import PageHeader from '@/components/ui/PageHeader.vue'
import FilterBar from '@/components/ui/FilterBar.vue'
import SelectMenu from '@/components/ui/SelectMenu.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import { academicYearOptions, currentAcademicYear, plural } from './eventFormat'
import './events.css'

const toast = useToast()

const year = ref(currentAcademicYear())
const search = ref('')
useQuerySync({ year, q: search })

const rows = ref<StudentRow[]>([])
const unresolvedRows = ref(0)
const loading = ref(false)
const error = ref('')
const exporting = ref(false)

const columns: Column<StudentRow>[] = [
  { key: 'full_name', label: 'ФИО', mobile: 'primary' },
  { key: 'study_group_title', label: 'Группа', width: '160px' },
  { key: 'events_count', label: 'Мероприятий', align: 'right', width: '130px' },
  { key: 'events', label: 'Какие', mobile: 'block' },
]

// Фильтр по имени и группе — на клиенте: список уникальных студентов института
// это сотни строк, а не десятки тысяч, и лишний запрос на каждую букву здесь
// ничего не улучшит.
const filtered = computed(() => {
  const needle = search.value.trim().toLowerCase()
  if (!needle) return rows.value
  return rows.value.filter(
    (row) =>
      row.full_name.toLowerCase().includes(needle) ||
      row.study_group_title.toLowerCase().includes(needle),
  )
})

async function load() {
  loading.value = true
  error.value = ''
  try {
    const response = await getStudentsReport(year.value)
    rows.value = response.items
    unresolvedRows.value = response.unresolved_rows
  } catch (err) {
    error.value = err instanceof HttpError ? err.message : 'Не удалось загрузить список студентов'
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch(year, load)

async function download() {
  exporting.value = true
  try {
    triggerBase64Download(await exportReport('students', year.value))
  } catch (err) {
    toast.error(err instanceof HttpError ? err.message : 'Не удалось сформировать выгрузку')
  } finally {
    exporting.value = false
  }
}

function titles(row: StudentRow): string {
  return row.events.map((item) => item.title).join(' · ')
}
</script>

<template>
  <div class="page">
    <PageHeader
      title="Уникальные студенты"
      :description="`Каждый студент считается один раз по профилю, а не по строке списка. Всего: ${rows.length}.`"
    >
      <template #actions>
        <label class="field year-field">
          <span class="field-label sr-only">Учебный год</span>
          <SelectMenu v-model="year" :options="academicYearOptions()" aria-label="Учебный год" />
        </label>
        <button class="btn btn-primary" :disabled="exporting" @click="download">Выгрузить XLSX</button>
      </template>
    </PageHeader>

    <ErrorBanner v-if="error" :message="error" @retry="load" />

    <div v-if="unresolvedRows" class="ev-notice ev-notice-warning notice-gap">
      <span>
        <strong>
          {{ unresolvedRows }}
          {{ plural(unresolvedRows, 'строка списков не сопоставлена', 'строки списков не сопоставлены', 'строк списков не сопоставлены') }}
          с профилями.</strong>
        Они не попадают в этот список — разобрать их можно в карточках мероприятий.
      </span>
    </div>

    <FilterBar v-model:search="search" search-placeholder="ФИО или группа..." />

    <DataTable
      :columns="columns"
      :rows="filtered"
      row-key="profile_id"
      :loading="loading"
      empty-message="За выбранный год участников нет"
    >
      <template #cell-events="{ row }">
        <span class="titles" :title="titles(row)">{{ titles(row) }}</span>
      </template>
    </DataTable>
  </div>
</template>

<style scoped>
.year-field {
  min-width: 140px;
}

.notice-gap {
  margin: 14px 0;
}

.titles {
  color: var(--muted);
  font-size: 12.5px;
  overflow: hidden;
  text-overflow: ellipsis;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
}
</style>
