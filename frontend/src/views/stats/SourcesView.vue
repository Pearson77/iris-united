<template>
  <section class="stack">
    <header class="section-head">
      <h2>Источники</h2>
      <div v-if="sources.syncEnabled" class="button-row">
        <button class="btn btn-primary" @click="syncLevel">{{ syncButtonLabel }}</button>
      </div>
    </header>

    <p v-if="!sources.syncEnabled" class="archive-notice">
      Приёмная кампания завершена. Источники и история сохранены, обновление статистики с сайта ПК отключено.
    </p>

    <TabNav v-model="eduLevelTab" :tabs="LEVEL_TABS" />

    <p v-if="syncMessage" class="subtle">{{ syncMessage }}</p>
    <ErrorBanner v-if="sources.error">{{ sources.error }}</ErrorBanner>

    <DataTable
      :columns="columns"
      :rows="levelItems"
      row-key="id"
      :loading="sources.loading"
      :row-class="(row) => (row.competition_id === 'ERROR' ? 'stale' : undefined)"
      :empty-message="eduLevel === 5 ? 'Источники магистратуры ещё не загружены' : 'Источники ещё не загружены'"
    >
      <template #cell-competition_id="{ row }">
        <span v-if="row.competition_id === 'ERROR'" class="badge-fail">ERROR</span>
        <span v-else>{{ row.competition_id || '—' }}</span>
      </template>
      <template #cell-enabled="{ row }">
        <span :class="row.enabled ? 'badge-pass' : 'badge-inactive'">
          {{ row.enabled ? 'Включен' : 'Отключен' }}
        </span>
      </template>
      <template #cell-actions="{ row }">
        <button class="btn btn-secondary btn-sm" @click.stop="testFetch(row.id)">Проверить</button>
      </template>
    </DataTable>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useSourcesStore } from '../../stores/sources'
import ErrorBanner from '../../components/ErrorBanner.vue'
import DataTable, { type Column } from '../../components/ui/DataTable.vue'
import TabNav from '../../components/ui/TabNav.vue'

type EduLevel = 2 | 5

const sources = useSourcesStore()
const syncMessage = ref<string | null>(null)
// Уровень образования вкладки: бакалавриат (2) или магистратура (5). Источник
// без edu_level считается бакалаврским — как и везде в сервисе.
const eduLevel = ref<EduLevel>(2)

// Вкладки — общий TabNav приложения, как в карточках подразделения, направления
// и группы. Раньше здесь была своя разметка `.segment-tabs`, из-за чего раздел
// приёмной кампании переключался не так, как остальные страницы.
// TabNav работает со строковыми ключами, а уровень образования — число, поэтому
// между ними стоит эта прослойка.
const LEVEL_TABS = [
  { key: '2', label: 'Бакалавриат' },
  { key: '5', label: 'Магистратура' },
]
const eduLevelTab = computed({
  get: () => String(eduLevel.value),
  set: (value: string) => selectLevel(Number(value) as EduLevel),
})

type SourceRow = (typeof sources.items)[number]

const columns = computed<Column<SourceRow>[]>(() => {
  const base: Column<SourceRow>[] = [
    { key: 'name', label: 'Название', mobile: 'primary' },
    { key: 'slug', label: 'Slug', mobile: 'hidden' },
    { key: 'source_type', label: 'Тип' },
    { key: 'competition_id', label: 'Конкурс' },
    { key: 'enabled', label: 'Статус' },
    { key: 'sort_order', label: 'Порядок', align: 'center' },
  ]
  // Колонка действий не нужна, когда синхронизация выключена: кампания
  // завершена, и проверять источники нечем.
  if (sources.syncEnabled) base.push({ key: 'actions', label: 'Действия', align: 'right' })
  return base
})

const levelItems = computed(() =>
  sources.items.filter((item) => (item.edu_level ?? 2) === eduLevel.value),
)
const levelLabel = computed(() => (eduLevel.value === 5 ? 'магистратуры' : 'бакалавриата'))
const syncButtonLabel = computed(() =>
  eduLevel.value === 5 ? 'Синхронизировать магистратуру' : 'Синхронизировать',
)

function selectLevel(next: EduLevel) {
  if (eduLevel.value === next) return
  eduLevel.value = next
  syncMessage.value = null
}

async function syncLevel() {
  syncMessage.value = `Запускаем синхронизацию источников ${levelLabel.value}...`
  try {
    const data = await sources.syncAll(eduLevel.value)
    syncMessage.value = data.queued
      ? `Синхронизация источников ${levelLabel.value} поставлена в очередь`
      : 'Синхронизация запущена'
  } catch {
    syncMessage.value = 'Синхронизация завершилась ошибкой'
  }
}

async function testFetch(id: string) {
  syncMessage.value = `Проверяем ${id}...`
  try {
    const data = await sources.testFetch(id)
    if (data.error) {
      syncMessage.value = `Проверка завершилась ошибкой: ${data.error}`
      return
    }
    syncMessage.value = `Проверка: ${data.entrant_count ?? 0} абитуриентов, статус ${data.http_status ?? 'неизвестен'}`
  } catch {
    syncMessage.value = `Проверка завершилась ошибкой для ${id}`
  }
}

onMounted(async () => {
  await Promise.all([sources.loadSources(), sources.loadSyncStatus()])
})
</script>

<style scoped>
.subtle {
  color: var(--muted);
  font-size: 0.9rem;
}

.archive-notice {
  margin: 0;
  padding: 12px 14px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--accent-ghost);
  color: var(--text);
}
</style>
