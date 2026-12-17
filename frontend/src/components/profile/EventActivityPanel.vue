<script setup lang="ts">
import { computed, onActivated, onBeforeUnmount, onDeactivated, ref, watch } from 'vue'
import { fetchEventActivity, type EventActivityRow } from '@/api/eventActivity'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'

const props = defineProps<{ scope: 'group' | 'curator'; subjectId: number; heading?: boolean }>()
const rows = ref<EventActivityRow[]>([])
const loading = ref(false)
const error = ref('')
const sortKey = ref('date')
const sortDir = ref<'asc' | 'desc'>('desc')
let request = 0
let active = true
const collator = new Intl.Collator('ru', { numeric: true, sensitivity: 'base' })
const columns = computed<Column<EventActivityRow>[]>(() => [
  { key: 'date', label: 'Дата', sortable: true, format: row => displayDate(row.date) },
  { key: 'title', label: 'Название мероприятия', sortable: true, mobile: 'primary' },
  { key: 'event_type', label: 'Тип', sortable: true },
  { key: 'level_title', label: 'Уровень', sortable: true },
  ...(props.scope === 'curator' ? [{ key: 'group_title', label: 'Группа', sortable: true }] : []),
  { key: 'participant_count', label: 'Участников / всего в группе', sortable: true, format: row => `${row.participant_count} / ${row.group_total}` },
  { key: 'confirmation_count', label: 'Подтверждение · 6.2.6', sortable: true },
])
function reportLink(value: string) {
  try { const url = new URL(value); return url.protocol === 'https:' && url.hostname === 'cloud.mirea.ru' && !url.username && !url.password ? url.href : '' } catch { return '' }
}
function displayDate(value: string) {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value || '')
  return match ? `${match[3]}.${match[2]}.${match[1]}` : '—'
}
function onSort(key: string) {
  if (!columns.value.some(column => column.key === key)) return
  if (sortKey.value === key) sortDir.value = sortDir.value === 'asc' ? 'desc' : 'asc'
  else { sortKey.value = key; sortDir.value = 'asc' }
}
const sortedRows = computed(() => [...rows.value].sort((a, b) => {
  const left = a[sortKey.value as keyof EventActivityRow], right = b[sortKey.value as keyof EventActivityRow]
  const missing = (value: unknown) => value === null || value === undefined || value === ''
  if (missing(left) !== missing(right)) return missing(left) ? 1 : -1
  let result = typeof left === 'number' && typeof right === 'number' ? left - right : collator.compare(String(left ?? ''), String(right ?? ''))
  if (!result && sortKey.value === 'participant_count') result = a.group_total - b.group_total
  return (sortDir.value === 'asc' ? result : -result) || collator.compare(a.title, b.title) || a.event_id - b.event_id || a.group_id - b.group_id
}))
async function load() {
  if (!active) return
  const token = ++request, scope = props.scope, id = props.subjectId
  loading.value = true; error.value = ''; rows.value = []
  try {
    const result = await fetchEventActivity(scope, id)
    if (token === request && scope === props.scope && id === props.subjectId) rows.value = result.items
  } catch (cause) {
    if (token === request) error.value = cause instanceof Error ? cause.message : 'Не удалось загрузить мероприятия.'
  } finally { if (token === request) loading.value = false }
}
watch(() => [props.scope, props.subjectId], () => {
  request++
  rows.value = []; error.value = ''; loading.value = false
  sortKey.value = 'date'; sortDir.value = 'desc'
  if (active) void load()
}, { immediate: true })
onDeactivated(() => { active = false; request++; loading.value = false })
onActivated(() => {
  if (active) return
  active = true
  void load()
})
onBeforeUnmount(() => { request++ })
</script>

<template>
  <section class="panel">
    <header v-if="heading !== false" class="activity-heading">
      <h2>{{ scope === 'curator' ? 'Кураторская работа' : 'Мероприятия группы' }}</h2>
      <p class="table-note">Участие студентов и служебные записки по пункту 6.2.6.</p>
    </header>
    <ErrorBanner v-if="error" :message="error" @retry="load" />
    <DataTable :columns="columns" :rows="sortedRows" :loading="loading" :sort-key="sortKey" :sort-dir="sortDir"
      :row-key="row => `${row.event_id}:${row.group_id}`" empty-message="Мероприятий с участниками из этих групп пока нет." @sort="onSort">
      <template #cell-title="{ row }"><RouterLink :to="`/events/${row.event_id}?from_group=${row.group_id}`" class="table-link">{{ row.title }}</RouterLink></template>
      <template #cell-group_title="{ row }"><RouterLink :to="`/structure/groups/${row.group_id}`" class="table-link">{{ row.group_title }}</RouterLink></template>
      <template #cell-confirmation_count="{ row }">
        <div v-if="row.confirmations?.length" class="confirmation-list">
          <template v-for="report in row.confirmations" :key="`${report.curator_id}:${report.url}`">
            <a v-if="reportLink(report.url)" :href="reportLink(report.url)" target="_blank" rel="noopener noreferrer" class="table-link"
              :title="report.filename">Скачать СЗ<span v-if="scope === 'group' && row.confirmations.length > 1"> · {{ report.curator_name }}</span></a>
          </template>
        </div>
        <span v-else class="table-note">Пока не сформирована</span>
      </template>
    </DataTable>
  </section>
</template>

<style scoped>
.activity-heading { margin-bottom: 16px; }
.activity-heading h2 { margin: 0 0 8px; }
.confirmation-list { display: flex; flex-direction: column; gap: 8px; min-width: 130px; }
.table-link { white-space: normal; overflow-wrap: anywhere; }
.panel :deep(th), .panel :deep(td) { white-space: normal; vertical-align: top; }
.panel :deep(td:nth-child(2)) { min-width: 210px; }
@media (max-width: 760px) {
  .panel :deep(td:nth-child(2)) { min-width: 0; }
}
</style>
