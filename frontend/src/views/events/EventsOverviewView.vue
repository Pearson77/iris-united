<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import {
  exportReport,
  getBreakdown,
  getOverview,
  getSubdivisionStats,
  type Overview,
  type SubdivisionStat,
} from '@/api/events'
import { HttpError } from '@/api/errors'
import { useQuerySync } from '@/composables/useQuerySync'
import { useToast } from '@/composables/useToast'
import { triggerBase64Download } from '@/utils/downloads'
import PageHeader from '@/components/ui/PageHeader.vue'
import SelectMenu from '@/components/ui/SelectMenu.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import { academicYearOptions, currentAcademicYear, formatRatio, plural } from './eventFormat'

const toast = useToast()

const year = ref(currentAcademicYear())
useQuerySync({ year })

const overview = ref<Overview | null>(null)
const subdivisions = ref<SubdivisionStat[]>([])
const totalParticipations = computed(() => subdivisions.value.reduce((sum, row) => sum + row.participations, 0))
const levels = ref<{ code: string; title: string; events_total: number; unique_students: number }[]>([])
const loading = ref(false)
const error = ref('')
const exporting = ref('')

const columns: Column<SubdivisionStat>[] = [
  { key: 'subdivision_name', label: 'Кафедра', mobile: 'primary' },
  { key: 'events_total', label: 'Мероприятий', align: 'right', width: '120px' },
  { key: 'events_held', label: 'Проведено', align: 'right', width: '110px' },
  { key: 'closed', label: 'Закрыто', width: '130px' },
  { key: 'participations', label: 'Участий', align: 'right', width: '100px', mobile: 'hidden' },
  { key: 'unique_students', label: 'Уникальных', align: 'right', width: '120px' },
  { key: 'plan_ratio', label: 'Факт/план', align: 'right', width: '110px' },
]

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [head, stats, byLevel] = await Promise.all([
      getOverview(year.value),
      getSubdivisionStats(year.value),
      getBreakdown('level', year.value),
    ])
    overview.value = head
    subdivisions.value = stats.items
    levels.value = byLevel.items
  } catch (err) {
    error.value = err instanceof HttpError ? err.message : 'Не удалось загрузить сводку'
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch(year, load)

async function download(report: 'participation' | 'students' | 'subdivisions' | 'events') {
  exporting.value = report
  try {
    triggerBase64Download(await exportReport(report, year.value))
  } catch (err) {
    toast.error(err instanceof HttpError ? err.message : 'Не удалось сформировать выгрузку')
  } finally {
    exporting.value = ''
  }
}

/** Доля закрытых — цвет плашки, а не только цифра: экран читают по диагонали. */
function closedTone(row: SubdivisionStat): string {
  if (row.closed_ratio >= 0.8) return 'badge-pass'
  if (row.closed_ratio >= 0.5) return 'badge-scheduled'
  return 'badge-fail'
}

const unresolvedHint = computed(() =>
  overview.value?.unresolved_rows
    ? `${overview.value.unresolved_rows} ${plural(overview.value.unresolved_rows, 'строка списков не сопоставлена', 'строки списков не сопоставлены', 'строк списков не сопоставлены')} с профилями. В число уникальных студентов входят только сопоставленные участники.`
    : '',
)
</script>

<template>
  <div class="page">
    <PageHeader
      title="Сводка института"
      description="Мероприятия, участники и полнота документов за учебный год."
    >
      <template #actions>
        <label class="field year-field">
          <span class="field-label sr-only">Учебный год</span>
          <SelectMenu v-model="year" :options="academicYearOptions()" aria-label="Учебный год" />
        </label>
        <button class="btn btn-secondary" :disabled="exporting === 'events'" @click="download('events')">
          Выгрузить мероприятия
        </button>
        <button
          class="btn btn-secondary"
          :disabled="exporting === 'subdivisions'"
          @click="download('subdivisions')"
        >
          Выгрузить по кафедрам
        </button>
        <button
          class="btn btn-primary"
          :disabled="exporting === 'participation'"
          @click="download('participation')"
        >
          Выгрузить участие
        </button>
      </template>
    </PageHeader>

    <ErrorBanner v-if="error" :message="error" @retry="load" />

    <section v-if="overview" class="kpis">
      <div class="kpi">
        <div class="kpi-value">{{ overview.events_planned }}</div>
        <div class="kpi-label">мероприятий в плане</div>
      </div>
      <div class="kpi">
        <div class="kpi-value">{{ overview.events_held }}</div>
        <div class="kpi-label">проведено</div>
      </div>
      <div class="kpi">
        <div class="kpi-value success">{{ overview.events_closed }}</div>
        <div class="kpi-label">закрыто документами</div>
      </div>
      <div class="kpi">
        <div class="kpi-value accent">{{ totalParticipations }}</div>
        <div class="kpi-label">всего участий студентов</div>
        <div class="kpi-hint">Участие в разных мероприятиях учитывается отдельно.</div>
      </div>
      <div class="kpi">
        <div class="kpi-value accent">{{ overview.unique_students }}</div>
        <div class="kpi-label">уникальных студентов</div>
        <div v-if="unresolvedHint" class="kpi-hint">{{ unresolvedHint }}</div>
      </div>
    </section>

    <section v-if="overview" class="queues">
      <RouterLink
        v-if="overview.overdue_documents"
        class="queue queue-danger"
        :to="{ name: 'events-monitoring', query: { year } }"
      >
        <strong>{{ overview.overdue_documents }}</strong> мероприятий проведены давно и не оформлены
      </RouterLink>
      <RouterLink
        v-if="overview.overdue_plan"
        class="queue queue-warning"
        :to="{ name: 'events-monitoring', query: { year } }"
      >
        <strong>{{ overview.overdue_plan }}</strong> плановых мероприятий не проведены в срок
      </RouterLink>
      <RouterLink
        v-if="overview.awaiting_signature"
        class="queue queue-accent"
        :to="{ name: 'events-monitoring', query: { year } }"
      >
        <strong>{{ overview.awaiting_signature }}</strong>
        {{ plural(overview.awaiting_signature, 'распоряжение ждёт', 'распоряжения ждут', 'распоряжений ждут') }} подписания
      </RouterLink>
      <RouterLink
        v-if="overview.review_pending"
        class="queue queue-accent"
        :to="{ name: 'events', query: { year, review: 'pending', status: 'all' } }"
      >
        <strong>{{ overview.review_pending }}</strong> ждут приёмки
      </RouterLink>
    </section>

    <section v-if="levels.length" class="levels">
      <h2>По уровню</h2>
      <div class="level-row">
        <div v-for="level in levels" :key="level.code" class="level">
          <div class="level-value">{{ level.events_total }}</div>
          <div class="level-label">{{ level.title }}</div>
          <div class="level-hint">{{ level.unique_students }} студентов</div>
        </div>
      </div>
    </section>

    <h2 class="table-title">По кафедрам</h2>
    <DataTable
      :columns="columns"
      :rows="subdivisions"
      row-key="subdivision_name"
      :loading="loading"
      empty-message="За выбранный год мероприятий нет"
    >
      <template #cell-closed="{ row }">
        <span :class="closedTone(row)">{{ row.events_closed }} / {{ row.events_total }}</span>
      </template>
      <template #cell-plan_ratio="{ row }">
        <span :title="row.plan_ratio === null ? 'Целевая численность не указана' : ''">
          {{ formatRatio(row.plan_ratio) }}
        </span>
      </template>
    </DataTable>
  </div>
</template>

<style scoped>
.year-field {
  min-width: 140px;
}

.kpis {
  display: grid;
  gap: 12px;
  grid-template-columns: repeat(auto-fit, minmax(min(190px, 100%), 1fr));
  margin-top: 16px;
}

.kpi {
  background: var(--card-bg);
  border: 1px solid var(--card-border);
  border-radius: var(--radius-lg);
  padding: 14px 16px;
  min-width: 0;
}

.kpi-value {
  font-size: 26px;
  font-weight: 700;
  color: var(--heading);
  line-height: 1.15;
}

.kpi-value.success {
  color: var(--success);
}

.kpi-value.accent {
  color: var(--accent-text);
}

.kpi-label {
  font-size: 12px;
  color: var(--muted);
  margin-top: 3px;
}

.kpi-hint {
  font-size: 11.5px;
  color: var(--warning);
  margin-top: 6px;
}

.queues {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 14px;
}

.queue {
  display: block;
  padding: 11px 14px;
  border-radius: var(--radius-md);
  border-left: 3px solid var(--accent);
  background: var(--accent-ghost);
  color: var(--text);
  text-decoration: none;
  font-size: 13.5px;
}

.queue:hover {
  border-color: var(--accent-strong);
}

.queue-danger {
  border-left-color: var(--danger);
  background: var(--danger-soft);
}

.queue-warning {
  border-left-color: var(--warning);
  background: var(--warning-soft);
}

.levels {
  margin-top: 22px;
}

.levels h2,
.table-title {
  font-size: 16px;
  margin: 0 0 12px;
}

.table-title {
  margin-top: 26px;
}

.level-row {
  display: grid;
  gap: 12px;
  grid-template-columns: repeat(auto-fit, minmax(min(150px, 100%), 1fr));
}

.level {
  background: var(--card-bg);
  border: 1px solid var(--card-border);
  border-radius: var(--radius-lg);
  padding: 12px 14px;
  min-width: 0;
}

.level-value {
  font-size: 20px;
  font-weight: 650;
  color: var(--heading);
}

.level-label {
  font-size: 12.5px;
  color: var(--text);
}

.level-hint {
  font-size: 11.5px;
  color: var(--muted);
  margin-top: 2px;
}
</style>
