<template>
  <section class="stack">
    <header class="section-head">
      <h2>Сравнение с прошлым годом</h2>
      <div class="button-row">
        <label class="field toolbar-field">
          <span class="field-label">Дата сравнения</span>
          <DatePicker v-model="date" aria-label="Дата сравнения" />
        </label>
        <button class="btn btn-secondary" :disabled="exporting" @click="createExport('xlsx')">XLSX</button>
        <button class="btn btn-secondary" :disabled="exporting" @click="createExport('png')">
          {{ exporting ? 'Готовим…' : 'PNG' }}
        </button>
      </div>
    </header>

    <TabNav v-model="scopeTab" :tabs="SCOPE_TABS" />

    <p v-if="snapshotInfo" class="compare-caption">
      {{ formatDate(snapshotInfo.snapshot_date) }} против того же дня прошлых лет
    </p>

    <LoadingSpinner v-if="stats.loading">Загружаем сравнение...</LoadingSpinner>
    <ErrorBanner v-else-if="stats.error" :message="stats.error" @retry="reload" />
    <EmptyState v-else-if="!directions.length">Пока нет данных для сравнения.</EmptyState>
    <div v-else class="table-panel">
      <!-- Матрица «показатель × год» карточками не читается — на телефоне она
           остаётся таблицей и прокручивается вбок (.table-scroll-x в style.css). -->
      <table class="data-table compare-table table-scroll-x">
        <thead>
          <tr>
            <th class="sticky-col" rowspan="2">Направление</th>
            <th
              v-for="(metric, index) in metrics"
              :key="metric"
              :colspan="baselineYears.length + 1"
              class="group-col"
              :class="{ 'group-start': index > 0 }"
            >
              {{ formatMetricLabel(metric, scope) }}
            </th>
          </tr>
          <tr>
            <template v-for="metric in metrics" :key="`${metric}-years`">
              <th class="value-col group-start">Значение</th>
              <th v-for="year in baselineYears" :key="`${metric}-${year}`" class="year-col">
                с {{ year }}
              </th>
            </template>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in directions" :key="row.direction_source_id">
            <td class="sticky-col">{{ row.direction_name }}</td>
            <template v-for="metric in metrics" :key="metric">
              <td class="value-col group-start">
                {{ formatValue(currentFor(row.direction_source_id, metric)) }}
              </td>
              <td v-for="year in baselineYears" :key="`${metric}-${year}`" class="metric-col">
                <span class="metric-delta" :class="deltaClass(deltaFor(row.direction_source_id, metric, year))">
                  {{ formatDelta(deltaFor(row.direction_source_id, metric, year)) }}
                </span>
              </td>
            </template>
          </tr>
        </tbody>
        <tfoot v-if="total">
          <tr class="total-row">
            <td class="sticky-col">{{ total.direction_name }}</td>
            <template v-for="metric in metrics" :key="metric">
              <td class="value-col group-start">{{ formatValue(totalCurrentFor(metric)) }}</td>
              <td v-for="year in baselineYears" :key="`${metric}-${year}`" class="metric-col">
                <span class="metric-delta" :class="deltaClass(totalDeltaFor(metric, year))">
                  {{ formatDelta(totalDeltaFor(metric, year)) }}
                </span>
              </td>
            </template>
          </tr>
        </tfoot>
      </table>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useStatsStore } from '../../stores/stats'
import { useAutoRefresh } from '../../composables/useAutoRefresh'
import { getComparison, getPaidComparison, type ComparisonDirection, type ComparisonResult } from '../../api/stats'
import { createComparisonExport, createPaidComparisonExport } from '../../api/exports'
import LoadingSpinner from '../../components/LoadingSpinner.vue'
import ErrorBanner from '../../components/ErrorBanner.vue'
import EmptyState from '../../components/EmptyState.vue'
import TabNav from '../../components/ui/TabNav.vue'
import DatePicker from '../../components/ui/DatePicker.vue'
import { deltaClass, formatDate, formatDelta, formatMetricLabel, formatValue } from '../../utils/formatters'
import { triggerBase64Download } from '../../utils/downloads'

type Scope = 'budget' | 'paid'

const stats = useStatsStore()
const route = useRoute()
const date = ref('')
const scope = ref<Scope>(route.query.scope === 'paid' ? 'paid' : 'budget')
// Бюджет сравниваем с 2025/2024/2023, платку — только с 2025/2024 (baseline платки
// есть лишь с 2025 года; эталон изобр. 4 показывает две годовые колонки).
const baselineYears = computed(() => (scope.value === 'paid' ? [2025, 2024] : [2025, 2024, 2023]))
const exporting = ref(false)
let requestVersion = 0
const comparisonsByYear = ref<Record<number, ComparisonResult>>({})

const primaryComparison = computed(() => comparisonsByYear.value[baselineYears.value[0]] ?? null)
const metrics = computed(() => primaryComparison.value?.metrics ?? [])
const directions = computed(() => primaryComparison.value?.directions ?? [])
const total = computed(() => primaryComparison.value?.total ?? null)
const snapshotInfo = computed(() => primaryComparison.value?.snapshot ?? null)

function comparisonForYear(year: number): ComparisonResult | null {
  return comparisonsByYear.value[year] ?? null
}

function directionForYear(sourceId: string, year: number): ComparisonDirection | null {
  return comparisonForYear(year)?.directions.find((item) => item.direction_source_id === sourceId) ?? null
}

function deltaFor(sourceId: string, metric: string, year: number): number | null {
  return directionForYear(sourceId, year)?.values[metric]?.delta ?? null
}

function totalDeltaFor(metric: string, year: number): number | null {
  return comparisonForYear(year)?.total?.values[metric]?.delta ?? null
}

// Текущее значение метрики не зависит от базового года — берём его из первого сравнения.
function currentFor(sourceId: string, metric: string): number | null {
  return directionForYear(sourceId, baselineYears.value[0])?.values[metric]?.current ?? null
}

function totalCurrentFor(metric: string): number | null {
  return comparisonForYear(baselineYears.value[0])?.total?.values[metric]?.current ?? null
}

async function reload(silent = false) {
  if (silent && stats.loading) return
  const version = ++requestVersion
  const nextScope = scope.value
  const nextDate = date.value || undefined
  const years = [...baselineYears.value]
  if (!silent) {
    stats.loading = true
    stats.error = null
  }
  try {
    const fetchComparison = nextScope === 'paid' ? getPaidComparison : getComparison
    const results = await Promise.all(years.map((year) => fetchComparison(nextDate, year)))
    if (version !== requestVersion) return
    comparisonsByYear.value = Object.fromEntries(results.map((result, index) => [years[index], result]))
    stats.comparison = results[0] ?? null
    stats.error = null
  } catch (error) {
    if (version === requestVersion && !silent) {
      stats.error = error instanceof Error ? error.message : 'Не удалось загрузить сравнение'
    }
  } finally {
    if (version === requestVersion && !silent) stats.loading = false
  }
}

function selectScope(next: Scope) {
  if (scope.value === next) return
  scope.value = next
  comparisonsByYear.value = {}
  reload()
}

// Вкладки — общий TabNav приложения вместо собственной разметки `.segment-tabs`.
const SCOPE_TABS = [
  { key: 'budget', label: 'Бюджет' },
  { key: 'paid', label: 'Платное' },
]
const scopeTab = computed({
  get: () => scope.value as string,
  set: (value: string) => selectScope(value as Scope),
})

// Мгновенная выгрузка: файл формируется на бэкенде и сразу скачивается.
async function createExport(format: 'xlsx' | 'png') {
  if (exporting.value) return
  exporting.value = true
  stats.error = null
  try {
    const exportFn = scope.value === 'paid' ? createPaidComparisonExport : createComparisonExport
    triggerBase64Download(await exportFn(format, date.value || undefined))
  } catch (error) {
    stats.error = error instanceof Error ? error.message : 'Не удалось сформировать файл'
  } finally {
    exporting.value = false
  }
}

watch(date, () => reload())
onMounted(reload)
useAutoRefresh(() => reload(true), { intervalMs: 30_000 })
</script>

<style scoped>
.compare-caption {
  color: var(--muted);
  margin: 0;
}

/* Плотная таблица-сетка, как в бумажном отчёте: границы у каждой ячейки. */
.compare-table {
  border-collapse: collapse;
  border: 1px solid var(--border-strong);
}

.compare-table th,
.compare-table td {
  border: 1px solid var(--border);
  padding: 6px 10px;
  text-transform: none;
  letter-spacing: 0;
}

/* Заголовок группы метрики над двумя подколонками годов. */
.compare-table thead th.group-col {
  text-align: center;
  vertical-align: middle;
  background: var(--surface-strong);
  color: var(--heading);
  font-size: 0.82rem;
  font-weight: 700;
  white-space: normal;
  min-width: 148px;
}

/* Подпись колонки текущего значения. */
.compare-table thead th.value-col {
  text-align: center;
  vertical-align: middle;
  background: var(--surface-strong);
  color: var(--heading);
  font-size: 0.76rem;
  font-weight: 700;
  min-width: 64px;
}

/* Само текущее значение метрики. */
.compare-table .value-col {
  text-align: center;
  vertical-align: middle;
  white-space: nowrap;
  min-width: 64px;
  font-weight: 700;
  color: var(--heading);
  font-variant-numeric: tabular-nums;
}

/* Подписи годов под каждой метрикой. */
.compare-table thead th.year-col {
  text-align: center;
  vertical-align: middle;
  background: var(--surface-strong);
  color: var(--muted);
  font-size: 0.76rem;
  font-weight: 600;
  min-width: 62px;
}

/* Держим первую колонку (направление) на месте при горизонтальной прокрутке. */
.compare-table th.sticky-col,
.compare-table td.sticky-col {
  position: sticky;
  left: 0;
  text-align: left;
  vertical-align: middle;
  background: var(--surface);
  white-space: normal;
  min-width: 240px;
  z-index: 2;
}

/* Верхний левый угол должен перекрывать и шапку, и первый столбец. */
.compare-table thead th.sticky-col {
  background: var(--surface-strong);
  color: var(--heading);
  text-align: center;
  font-weight: 700;
  z-index: 3;
}

.compare-table tbody tr:hover td.sticky-col {
  background: var(--accent-ghost);
}

/* Более заметный разделитель между группами метрик. */
.compare-table th.group-start,
.compare-table td.group-start {
  border-left: 2px solid var(--border-strong);
}

.compare-table .metric-col {
  text-align: center;
  vertical-align: middle;
  white-space: nowrap;
  min-width: 62px;
}

.metric-delta {
  font-size: 0.88rem;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.compare-table tfoot .total-row td {
  background: var(--surface-strong);
  font-weight: 700;
  border-top: 2px solid var(--border-strong);
}

.compare-table tfoot .total-row td.sticky-col {
  background: var(--surface-strong);
}
</style>
