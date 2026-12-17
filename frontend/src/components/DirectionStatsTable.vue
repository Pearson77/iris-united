<template>
  <section class="stack">
    <h2>Статистика по направлениям</h2>
    <DataTable
      :columns="columns"
      :rows="items"
      :row-key="rowKey"
      empty-message="Пока нет снимков"
    />
  </section>
</template>

<script setup lang="ts">
import DataTable, { type Column } from './ui/DataTable.vue'
import type { DailySnapshot } from '../api/stats'

defineProps<{
  items: DailySnapshot[]
}>()

// Общая таблица приложения вместо собственной разметки: отсюда сортировка,
// состояния загрузки и пустоты, адаптив и оформление приходят вместе со всеми
// остальными таблицами, а не поддерживаются отдельно.
const columns: Column<DailySnapshot>[] = [
  { key: 'direction_source_id', label: 'Направление', mobile: 'primary' },
  { key: 'snapshot_date', label: 'Дата' },
  { key: 'total_applications', label: 'ВСЕГО', align: 'right' },
  { key: 'plan', label: 'Бюджетных мест', align: 'right', format: (row) => String(row.plan ?? 0) },
  { key: 'priority_1_count', label: 'П1', align: 'right' },
  { key: 'priority_2_count', label: 'П2', align: 'right' },
  { key: 'consent_priority_1_count', label: 'Согласие П1', align: 'right' },
  { key: 'consent_priority_2_count', label: 'Согласие П2', align: 'right' },
  {
    key: 'target_plan',
    label: 'Целевых мест',
    align: 'right',
    format: (row) => String(row.target_plan ?? 0),
  },
  { key: 'target_applications', label: 'Заявлений на целевое', align: 'right' },
]

// У снимка нет собственного идентификатора: строка уникальна парой
// «направление + дата среза».
const rowKey = (row: DailySnapshot) => `${row.direction_source_id}:${row.snapshot_date}`
</script>
