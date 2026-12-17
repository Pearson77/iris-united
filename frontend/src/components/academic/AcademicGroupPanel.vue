<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useAuthStore } from '@/stores/auth'
import { useToast } from '@/composables/useToast'
import { exportGroupAcademicReport, type AcademicGroupStatistics } from '@/api/academicStatistics'
import { academicCloudUrl, academicValue } from '@/utils/academicStatistics'
import { formatDate } from '@/utils/datetime'
import { triggerBase64Download } from '@/utils/downloads'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import AcademicMethodology from './AcademicMethodology.vue'

const props = defineProps<{
  groupId: number
  data: AcademicGroupStatistics | null
  loading: boolean
  error: string
}>()
defineEmits<{ retry: [] }>()
const auth = useAuthStore()
const toast = useToast()
const downloading = ref(false)
const folder = computed(() => academicCloudUrl(props.data?.report_folder_url)
  || academicCloudUrl(props.data?.cloud_folder_url))
const rows = computed(() => (props.data?.items ?? []).map(item => ({
  ...item,
  attendance_percent: item.metrics?.attendance_percent,
  attendance_points: item.metrics?.attendance_points,
  average_brs: item.metrics?.average_brs,
  report_date: item.metrics?.report_date,
})))
type Row = (typeof rows.value)[number]
type SortKey = 'full_name' | 'attendance_percent' | 'attendance_points' | 'average_brs' | 'initiative_points' | 'report_date'
const sortKey = ref<SortKey>('attendance_percent')
const sortDir = ref<'asc' | 'desc'>('asc')
const nameOrder = new Intl.Collator('ru', { sensitivity: 'base', numeric: true })

function onSort(key: string) {
  if (!columns.some(column => column.key === key)) return
  if (sortKey.value === key) sortDir.value = sortDir.value === 'asc' ? 'desc' : 'asc'
  else {
    sortKey.value = key as SortKey
    sortDir.value = 'asc'
  }
}

watch(() => props.groupId, () => {
  sortKey.value = 'attendance_percent'
  sortDir.value = 'asc'
})

const sortedRows = computed(() => [...rows.value].sort((a, b) => {
  const left = a[sortKey.value]
  const right = b[sortKey.value]
  const missing = (value: unknown) => value == null || value === ''
    || (typeof value === 'number' && !Number.isFinite(value))
  // Missing data stays last in both directions; zero is a valid result.
  if (missing(left) !== missing(right)) return missing(left) ? 1 : -1
  let result = 0
  if (!missing(left) && !missing(right)) {
    result = typeof left === 'number' && typeof right === 'number'
      ? left - right
      : nameOrder.compare(String(left), String(right))
  }
  return (sortDir.value === 'asc' ? result : -result)
    || nameOrder.compare(a.full_name, b.full_name)
    || a.profile_id - b.profile_id
}))

const columns: Column<Row>[] = [
  { key: 'full_name', label: 'ФИО', sortable: true, mobile: 'primary' },
  { key: 'attendance_percent', label: 'Посещаемость', sortable: true, format: row => academicValue(row.attendance_percent, true) },
  { key: 'attendance_points', label: 'Баллы за посещение', sortable: true, format: row => academicValue(row.attendance_points) },
  { key: 'average_brs', label: 'Средний БРС', sortable: true, format: row => academicValue(row.average_brs) },
  { key: 'initiative_points', label: 'Бонусы за инициативность за всё время', sortable: true, format: row => academicValue(row.initiative_points) },
  { key: 'report_date', label: 'Данные на', sortable: true, format: row => row.report_date ? formatDate(row.report_date) : 'Нет данных' },
]

async function download() {
  if (downloading.value) return
  const groupId = props.groupId
  downloading.value = true
  try {
    triggerBase64Download(await exportGroupAcademicReport(groupId))
  } catch (e) {
    toast.error(e instanceof Error ? e.message : 'Не удалось скачать успеваемость')
  } finally {
    downloading.value = false
  }
}
</script>

<template>
  <section class="panel">
    <ErrorBanner v-if="error" :message="error" @retry="$emit('retry')" />
    <p v-if="loading" class="table-note" role="status">Загрузка успеваемости…</p>
    <template v-else-if="data">
      <div class="academic-actions">
        <button v-if="data.report" class="btn btn-secondary" type="button" :disabled="downloading" @click="download">
          {{ downloading ? 'Готовим файл…' : 'Скачать успеваемость' }}
        </button>
        <a v-if="folder" :href="folder" class="table-link" target="_blank" rel="noopener noreferrer">Открыть папку с отчётами</a>
      </div>
      <p v-if="data.report" class="table-note">Данные на {{ formatDate(data.report.report_date) }} · {{ data.report.source_name }}</p>
      <p v-else class="table-note">Отчёт об успеваемости пока не загружен. При наличии файла его можно открыть в папке группы.</p>
      <DataTable :columns="columns" :rows="sortedRows" :sort-key="sortKey" :sort-dir="sortDir" @sort="onSort" row-key="profile_id" empty-message="В группе нет студентов">
        <template #cell-full_name="{ row }">
          <RouterLink v-if="auth.canViewStudents" :to="`/structure/students/${row.profile_id}`" class="table-link">{{ row.full_name }}</RouterLink>
          <span v-else>{{ row.full_name }}</span>
        </template>
        <template #cell-initiative_points="{ row }"><RouterLink v-if="auth.canViewStudents" :to="`/structure/students/${row.profile_id}?tab=initiative`" class="table-link">{{ academicValue(row.initiative_points) }}</RouterLink><span v-else>{{ academicValue(row.initiative_points) }}</span></template>
      </DataTable>
      <AcademicMethodology :methodology="data.methodology" />
    </template>
  </section>
</template>

<style scoped>
.academic-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 12px; margin-bottom: 12px; }
</style>
