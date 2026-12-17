<script setup lang="ts">
import { computed, onActivated, ref } from 'vue'
import TrendChart from '@/components/TrendChart.vue'
import PageHeader from '@/components/ui/PageHeader.vue'
import { useStatsStore } from '@/stores/stats'
import {
  aggregateByDate,
  sortSnapshotsByDate,
  type TrendPoint,
} from '@/utils/stats'

// Обзор приёмной кампании: краткая динамика заявлений. Переходы по разделам живут
// в сайдбаре (на телефоне — в ленте подменю), поэтому дублирующая карта разделов
// со страницы убрана.
const stats = useStatsStore()
const error = ref('')

// Финальные ряды отделены от рабочих диапазонов таблиц: другие экраны не могут
// случайно сдвинуть архивные графики к текущей дате.
const budgetPoints = computed(() =>
  aggregateByDate(sortSnapshotsByDate(stats.finalRange), 'total_applications'),
)
const paidPoints = computed(() =>
  aggregateByDate(sortSnapshotsByDate(stats.paidFinalRange), 'total_applications'),
)

function summaryOf(points: TrendPoint[]) {
  return points.length ? { value: points[points.length - 1].value, delta: null } : null
}
const budgetSummary = computed(() => summaryOf(budgetPoints.value))
const paidSummary = computed(() => summaryOf(paidPoints.value))

async function load() {
  error.value = ''
  try {
    await Promise.all([stats.loadFinalPeriod(), stats.loadPaidFinalPeriod()])
    if (stats.error) throw new Error(stats.error)
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Не удалось загрузить статистику'
  }
}

// Под <KeepAlive> onMounted не срабатывает при повторном заходе. Повторное чтение
// безопасно: архивный endpoint не обращается к сайту ПК и читает только БД.
onActivated(load)
</script>

<template>
  <div class="page stack">
    <PageHeader title="Приёмная кампания" description="Кампания завершена. Показана зафиксированная статистика с 12.07 по 12.08." />

    <div class="chart-grid">
      <TrendChart
        title="Заявления на бюджет"
        :subtitle="`12.07–12.08 · ${budgetPoints.length} точек`"
        :points="budgetPoints"
        :summary="budgetSummary"
      />
      <TrendChart
        title="Заявления на платное"
        :subtitle="`12.07–12.08 · ${paidPoints.length} точек`"
        :points="paidPoints"
        :summary="paidSummary"
      />
    </div>
    <p v-if="error" class="muted">{{ error }}</p>
  </div>
</template>

<style scoped>
.page { gap: 18px; }
.chart-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}
@media (max-width: 900px) {
  .chart-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}
@media (max-width: 760px) {
  .page { gap: 16px; }
}
</style>
