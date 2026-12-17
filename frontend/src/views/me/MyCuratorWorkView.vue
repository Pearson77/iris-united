<script setup lang="ts">
import { computed } from 'vue'
import { queryCuratorWork } from '@/api/curator'
import { useCuratorQuery, currentCuratorAcademicYear } from '@/composables/useCuratorQuery'
import type { EventActivityRow } from '@/api/eventActivity'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import PageHeader from '@/components/ui/PageHeader.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import CuratorFilters from '@/components/profile/CuratorFilters.vue'
import SelectMenu from '@/components/ui/SelectMenu.vue'
const { filters, rows, total, page, pageSize, sort, order, options, loading, error, load, updateFilter, onSort } = useCuratorQuery(queryCuratorWork, 'date', true)
const years = computed(() => [...new Set([currentCuratorAcademicYear(), ...options.value.academic_years])].sort().reverse())
const columns: Column<EventActivityRow>[] = [
  { key: 'date', label: 'Дата', sortable: true, format: row => /^\d{4}-\d{2}-\d{2}$/.test(row.date) ? row.date.split('-').reverse().join('.') : '—' },
  { key: 'title', label: 'Название мероприятия', sortable: true, mobile: 'primary' },
  { key: 'event_type', label: 'Тип', sortable: true },
  { key: 'level_title', label: 'Уровень', sortable: true },
  { key: 'group_title', label: 'Группа', sortable: true },
  { key: 'participant_count', label: 'Участников / всего в группе', sortable: true, format: row => `${row.participant_count} / ${row.group_total}` },
  { key: 'confirmation_count', label: 'Подтверждение · 6.2.6', sortable: true },
]
function reportLink(value: string) { try { const url = new URL(value); return url.protocol === 'https:' && url.hostname === 'cloud.mirea.ru' && !url.username && !url.password ? url.href : '' } catch { return '' } }
</script>
<template>
  <div class="page">
    <PageHeader title="Кураторская работа" description="Мероприятия ваших курируемых групп и подтверждения кураторской работы." />
    <section class="panel"><div class="year"><span>Учебный год</span><SelectMenu v-model="filters.academicYear" :options="years.map((year) => ({ value: year, label: year }))" aria-label="Учебный год" /></div></section>
    <CuratorFilters :options="options" :search="filters.search" :programs="filters.programs" :courses="filters.courses" :groups="filters.groups" search-label="Поиск по названию мероприятия" @update:search="filters.search = $event" @filter="updateFilter" />
    <ErrorBanner v-if="error" :message="error" @retry="load" />
    <section class="panel"><DataTable :columns="columns" :rows="rows" :row-key="row => `${row.event_id}:${row.group_id}`" :loading="loading" :sort-key="sort" :sort-dir="order" :page="page" :page-size="pageSize" :total="total" :page-size-options="[25, 50, 100]" empty-message="По выбранным фильтрам мероприятий нет." @sort="onSort" @update:page="page = $event" @update:page-size="pageSize = $event">
      <template #cell-title="{ row }"><RouterLink :to="`/events/${row.event_id}?from_group=${row.group_id}`" class="table-link">{{ row.title }}</RouterLink></template>
      <template #cell-group_title="{ row }"><RouterLink :to="`/structure/groups/${row.group_id}`" class="table-link">{{ row.group_title }}</RouterLink></template>
      <template #cell-confirmation_count="{ row }"><div v-if="row.confirmations?.length" class="reports"><template v-for="report in row.confirmations" :key="`${report.curator_id}:${report.url}`"><a v-if="reportLink(report.url)" :href="reportLink(report.url)" target="_blank" rel="noopener noreferrer" class="table-link" :title="report.filename">Скачать СЗ</a></template></div><span v-else class="table-note">Пока не сформирована</span></template>
    </DataTable></section>
  </div>
</template>
<style scoped>.year { display: grid; max-width: 240px; gap: 6px; }.reports { display: grid; gap: 8px; }</style>
