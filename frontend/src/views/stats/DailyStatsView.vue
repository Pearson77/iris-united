<template>
  <section class="stack">
    <header class="section-head">
      <h2>{{ heading }}</h2>
      <div class="button-row">
        <label class="field toolbar-field">
          <span class="field-label">Дата среза</span>
          <DatePicker v-model="selectedDate" aria-label="Дата среза" />
        </label>
        <button class="btn btn-secondary" :disabled="exporting" @click="createExport('xlsx')">XLSX</button>
        <button class="btn btn-secondary" :disabled="exporting" @click="createExport('png')">
          {{ exporting ? 'Готовим…' : 'PNG' }}
        </button>
      </div>
    </header>

    <TabNav v-model="scopeTab" :tabs="SCOPE_TABS" />

    <LoadingSpinner v-if="stats.loading">Загружаем ежедневную статистику...</LoadingSpinner>
    <ErrorBanner v-else-if="stats.error" :message="stats.error" @retry="reload" />
    <!-- Только .table-panel: он уже даёт и фон, и рамку, и тень, а вместе с
         .panel они накладывались и рисовали двойную границу. Остальные таблицы
         приложения обёрнуты так же. -->
    <div v-else class="table-panel">
      <table v-if="dailyRows.length" class="data-table">
        <thead>
          <tr>
            <th>Направление</th>
            <th v-for="column in columns" :key="column.key">{{ column.label }}</th>
          </tr>
        </thead>
        <tbody>
          <!-- На телефоне строка — карточка направления: подписи показателей берутся
               из data-label («Адаптивная таблица» в style.css). -->
          <tr v-for="row in dailyRows" :key="row.direction_source_id">
            <td class="td-primary">{{ row.direction_name || row.direction_source_id }}</td>
            <td v-for="column in columns" :key="column.key" :data-label="column.label">
              <div class="metric-cell">
                <span>{{ row[column.key] }}</span>
                <small
                  v-if="row[column.delta] !== null"
                  :class="deltaClass(row[column.delta])"
                >{{ formatDelta(row[column.delta]) }}</small>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
      <EmptyState v-else>Нет данных для отображения на выбранную дату.</EmptyState>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useStatsStore } from '../../stores/stats'
import { useAutoRefresh } from '../../composables/useAutoRefresh'
import { getDailyRange, getPaidDailyRange } from '../../api/stats'
import { createDailyExport, createPaidDailyExport } from '../../api/exports'
import LoadingSpinner from '../../components/LoadingSpinner.vue'
import ErrorBanner from '../../components/ErrorBanner.vue'
import EmptyState from '../../components/EmptyState.vue'
import DatePicker from '../../components/ui/DatePicker.vue'
import TabNav from '../../components/ui/TabNav.vue'
import { deltaClass, formatDelta } from '../../utils/formatters'
import { buildDeltaRows, type DeltaRow } from '../../utils/stats'
import { triggerBase64Download } from '../../utils/downloads'

type Scope = 'budget' | 'paid'
type Column = { key: keyof DeltaRow; delta: keyof DeltaRow; label: string }

// Наборы колонок для бюджета и платки. Платка без целевых квот и с "договором"
// вместо "согласия" — отсюда более короткая таблица.
const BUDGET_COLUMNS: Column[] = [
  { key: 'total_applications', delta: 'delta_total', label: 'ВСЕГО с квотами и целевиками' },
  { key: 'plan', delta: 'delta_plan', label: 'Бюджетных мест' },
  { key: 'priority_1_count', delta: 'delta_p1', label: '1 приоритет' },
  { key: 'priority_2_count', delta: 'delta_p2', label: '2 приоритет' },
  { key: 'consent_priority_1_count', delta: 'delta_consent_p1', label: 'Согласие и 1 приоритет' },
  { key: 'consent_priority_2_count', delta: 'delta_consent_p2', label: 'Согласие и 2 приоритет' },
  { key: 'target_plan', delta: 'delta_target_plan', label: 'Целевых мест' },
  { key: 'target_applications', delta: 'delta_target_applications', label: 'Заявлений на целевое' },
]
const PAID_COLUMNS: Column[] = [
  { key: 'total_applications', delta: 'delta_total', label: 'ВСЕГО заявлений на платное' },
  { key: 'plan', delta: 'delta_plan', label: 'Платных мест' },
  { key: 'priority_1_count', delta: 'delta_p1', label: '1 приоритет' },
  { key: 'priority_2_count', delta: 'delta_p2', label: '2 приоритет' },
  { key: 'consent_priority_1_count', delta: 'delta_consent_p1', label: 'Договор и 1 приоритет' },
  { key: 'consent_priority_2_count', delta: 'delta_consent_p2', label: 'Договор и 2 приоритет' },
]

const stats = useStatsStore()
const route = useRoute()

function localDateString() {
  const now = new Date()
  const timezoneOffset = now.getTimezoneOffset() * 60_000
  return new Date(now.getTime() - timezoneOffset).toISOString().slice(0, 10)
}

// Платку предвыбираем как по ?scope=paid, так и по маршруту /stats/paid
// (meta.scope) — чтобы сохранить старые ссылки бота на страницу платного приёма.
function scopeFromRoute(): Scope {
  return route.meta.scope === 'paid' || route.query.scope === 'paid' ? 'paid' : 'budget'
}
// Уровень образования страницы: бакалавриат (2) или магистратура (5, meta.eduLevel).
const eduLevel = computed(() => Number(route.meta.eduLevel ?? 2) || 2)
const scope = ref<Scope>(scopeFromRoute())
const selectedDate = ref(localDateString())
let requestVersion = 0

const heading = computed(() => (eduLevel.value === 5 ? 'Магистратура' : 'Ежедневная статистика'))
const columns = computed(() => (scope.value === 'paid' ? PAID_COLUMNS : BUDGET_COLUMNS))
const activeRange = computed(() => (scope.value === 'paid' ? stats.paidRange : stats.range))
const dailyRows = computed(() => buildDeltaRows(activeRange.value, selectedDate.value))

async function reload(silent = false) {
  if (silent && stats.loading) return
  const version = ++requestVersion
  const nextScope = scope.value
  const nextDate = selectedDate.value || undefined
  const nextEduLevel = eduLevel.value
  if (!silent) {
    stats.loading = true
    stats.error = null
  }
  try {
    const response = nextScope === 'paid'
      ? await getPaidDailyRange(undefined, nextDate, nextEduLevel)
      : await getDailyRange(undefined, nextDate, nextEduLevel)
    if (version !== requestVersion) return
    if (nextScope === 'paid') stats.paidRange = response.items
    else stats.range = response.items
    stats.error = null
  } catch (error) {
    if (version === requestVersion && !silent) {
      stats.error = error instanceof Error ? error.message : 'Не удалось загрузить статистику'
    }
  } finally {
    if (version === requestVersion && !silent) stats.loading = false
  }
}

function selectScope(next: Scope) {
  if (scope.value === next) return
  scope.value = next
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

// Мгновенная выгрузка: файл формируется на бэкенде и сразу скачивается,
// без записи в какой-либо список выгрузок.
const exporting = ref(false)

async function createExport(format: 'xlsx' | 'png') {
  if (exporting.value) return
  exporting.value = true
  stats.error = null
  try {
    const exportFn = scope.value === 'paid' ? createPaidDailyExport : createDailyExport
    triggerBase64Download(await exportFn(format, selectedDate.value || undefined, eduLevel.value))
  } catch (error) {
    stats.error = error instanceof Error ? error.message : 'Не удалось сформировать файл'
  } finally {
    exporting.value = false
  }
}

// Бакалавриат и магистратура делят один компонент — при KeepAlive инстанс
// переиспользуется и onMounted не срабатывает повторно. Перезагружаем по смене
// маршрута (но только когда активен именно этот экран, а не при уходе с него).
const OWN_ROUTES = new Set(['admission-bachelor', 'admission-master'])
watch(selectedDate, () => reload())
watch(
  () => route.fullPath,
  () => {
    if (!OWN_ROUTES.has(route.name as string)) return
    scope.value = scopeFromRoute()
    reload()
  },
  { immediate: true },
)
useAutoRefresh(() => reload(true), { intervalMs: 30_000 })
</script>

<style scoped>
.metric-cell {
  display: inline-flex;
  align-items: baseline;
  gap: 8px;
  white-space: nowrap;
}

.metric-cell small {
  font-size: 0.78rem;
  font-weight: 700;
}
</style>
