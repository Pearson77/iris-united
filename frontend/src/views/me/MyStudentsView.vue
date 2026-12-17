<script setup lang="ts">
import { computed } from 'vue'
import { useAuthStore } from '@/stores/auth'
import { queryCuratorStudents } from '@/api/curator'
import { useCuratorQuery } from '@/composables/useCuratorQuery'
import type { Profile } from '@/api/profiles'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import PageHeader from '@/components/ui/PageHeader.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import CuratorFilters from '@/components/profile/CuratorFilters.vue'
const auth = useAuthStore()
const { scope, filters, rows, total, page, pageSize, sort, order, options, capabilities, loading, error, load, updateFilter, onSort } = useCuratorQuery(queryCuratorStudents, 'full_name', false, () => auth.canViewCuratedStudents)
const formatter = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 })
function number(value: number | null | undefined, percent = false) { return typeof value === 'number' && Number.isFinite(value) ? `${formatter.format(value)}${percent ? ' %' : ''}` : 'Нет данных' }
const columns: Column<Profile>[] = [
  { key: 'full_name', label: 'ФИО', sortable: true, mobile: 'primary' },
  { key: 'group', label: 'Группа', sortable: true, format: row => row.study_group?.title || '—' },
  { key: 'attendance_percent', label: 'Посещаемость', sortable: true, format: row => number(row.academic_statistics?.metrics?.attendance_percent, true) },
  { key: 'average_brs', label: 'Средний БРС', sortable: true, format: row => number(row.academic_statistics?.metrics?.average_brs) },
  { key: 'initiative_points', label: 'Бонусы за инициативность', sortable: true },
]
const academicNote = computed(() => {
  const dates = [...new Set(rows.value.map(row => row.academic_statistics?.metrics?.report_date).filter((date): date is string => /^\d{4}-\d{2}-\d{2}$/.test(date || '')))].sort()
  const display = (date: string) => date.split('-').reverse().join('.')
  return dates.length === 1 ? `Посещаемость и БРС на ${display(dates[0]!)}.` : dates.length > 1 ? 'Даты данных посещаемости и БРС указаны рядом с посещаемостью.' : 'Данные посещаемости и БРС пока не загружены.'
})
const mixedDates = computed(() => new Set(rows.value.map(row => row.academic_statistics?.metrics?.report_date).filter(Boolean)).size > 1)
</script>
<template>
  <div class="page">
    <PageHeader :title="scope === 'all' ? (capabilities.students_scope_label || 'Доступные студенты') : 'Мои студенты'" :description="scope === 'all' ? 'Студенты в доступной вам области.' : 'Студенты ваших курируемых групп.'">
      <template #actions>
        <RouterLink v-if="scope === 'all'" to="/curator/students" class="btn btn-secondary">Мои студенты</RouterLink>
        <RouterLink v-else-if="(capabilities.can_view_all_students || capabilities.can_view_scoped_students)" to="/curator/students?scope=all" class="btn btn-secondary">{{ capabilities.students_scope_label || 'Все студенты' }}</RouterLink>
      </template>
    </PageHeader>
    <CuratorFilters :options="options" :search="filters.search" :programs="filters.programs" :courses="filters.courses" :groups="filters.groups" search-label="Поиск по ФИО" @update:search="filters.search = $event" @filter="updateFilter" />
    <ErrorBanner v-if="error" :message="error" @retry="load" />
    <section class="panel">
      <p class="table-note">{{ academicNote }} Бонусы за инициативность — за всё время.</p>
      <DataTable :columns="columns" :rows="rows" :row-key="row => `${row.id}:${row.study_group?.id ?? ''}`" :loading="loading" :sort-key="sort" :sort-dir="order" :page="page" :page-size="pageSize" :total="total" :page-size-options="[10, 25, 50]" empty-message="По выбранным фильтрам студентов нет." @sort="onSort" @update:page="page = $event" @update:page-size="pageSize = $event">
        <template #cell-full_name="{ row }"><RouterLink :to="`/structure/students/${row.id}`" class="table-link">{{ row.full_name }}</RouterLink></template>
        <template #cell-group="{ row }"><RouterLink v-if="row.study_group?.id" :to="`/structure/groups/${row.study_group.id}`" class="table-link">{{ row.study_group.title }}</RouterLink><span v-else>—</span></template>
        <template #cell-attendance_percent="{ row }">{{ number(row.academic_statistics?.metrics?.attendance_percent, true) }}<small v-if="mixedDates && row.academic_statistics?.metrics?.report_date" class="academic-date">На {{ row.academic_statistics.metrics.report_date.split('-').reverse().join('.') }}</small></template>
        <template #cell-initiative_points="{ row }"><RouterLink v-if="auth.canViewStudents" :to="`/structure/students/${row.id}?tab=initiative`" class="table-link">{{ number(row.academic_statistics?.initiative_points) }}</RouterLink><span v-else>{{ number(row.academic_statistics?.initiative_points) }}</span></template>
      </DataTable>
    </section>
  </div>
</template>
<style scoped>.academic-date { display: block; margin-top: 3px; color: var(--text-muted); }</style>
