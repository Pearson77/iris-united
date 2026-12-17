<template>
  <section class="stack">
    <header class="section-head">
      <h2>История обновлений сайта</h2>
    </header>
    <p class="muted">
      Каждая запись — зафиксированное worker'ом обновление статистики на сайте ПК ИРИП.
      PNG-отчёт формируется в момент обновления и доступен для просмотра и скачивания.
    </p>
    <ErrorBanner v-if="store.error" :message="store.error" @retry="reload" />

    <DataTable
      :columns="columns"
      :rows="paged"
      row-key="id"
      :loading="store.loading"
      :page="page"
      :page-size="pageSize"
      :page-size-options="PAGE_SIZE_OPTIONS"
      :total="store.items.length"
      empty-message="Обновления сайта пока не зафиксированы — worker создаст первую запись после ближайшей синхронизации"
      @update:page="(p) => (page = p)"
      @update:page-size="(s) => { pageSize = s; page = 1 }"
    >
      <template #cell-source_updated_at="{ row }">
        {{ formatDateTime(row.source_updated_at || row.detected_at) }}
      </template>
      <template #cell-detected_at="{ row }">{{ formatDateTime(row.detected_at) }}</template>
      <template #cell-changed_sources="{ row }">
        <span v-if="row.changed_sources.length" :title="changedSourcesTitle(row)">
          {{ changedSourcesLabel(row) }}
        </span>
        <span v-else>—</span>
      </template>
      <template #cell-max_notification="{ row }">
        <span v-if="row.max_notification?.sent" class="badge badge-success">Отправлено</span>
        <span v-else class="badge">Не отправлено</span>
      </template>
      <template #cell-png="{ row }">
        <div class="button-row">
          <button class="btn btn-secondary btn-sm" :disabled="busyId === row.id" @click.stop="togglePreview(row.id)">
            {{ previewId === row.id ? 'Скрыть' : 'Посмотреть' }}
          </button>
          <button class="btn btn-secondary btn-sm" :disabled="busyId === row.id" @click.stop="download(row.id)">
            Скачать
          </button>
        </div>
      </template>
    </DataTable>

    <div v-if="previewId !== null" class="panel preview-panel">
      <header class="section-head">
        <h3>PNG на момент обновления</h3>
        <button class="btn btn-secondary" @click="previewId = null">Закрыть</button>
      </header>
      <p v-if="previewError" class="error-text">{{ previewError }}</p>
      <img v-else-if="previewSrc" :src="previewSrc" alt="Отчёт на момент обновления" class="preview-image" />
      <LoadingSpinner v-else>Загружаем PNG...</LoadingSpinner>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useSiteUpdatesStore } from '../../stores/siteUpdates'
import { useAutoRefresh } from '../../composables/useAutoRefresh'
import { listSiteUpdates } from '../../api/siteUpdates'
import LoadingSpinner from '../../components/LoadingSpinner.vue'
import ErrorBanner from '../../components/ErrorBanner.vue'
import DataTable, { type Column } from '../../components/ui/DataTable.vue'
import { formatDateTime } from '../../utils/formatters'
import type { SiteUpdateRecord } from '../../api/siteUpdates'

const store = useSiteUpdatesStore()

const columns: Column<SiteUpdateRecord>[] = [
  { key: 'source_updated_at', label: 'Обновление на сайте', mobile: 'primary' },
  { key: 'detected_at', label: "Зафиксировано worker'ом" },
  { key: 'changed_sources', label: 'Изменившиеся направления', mobile: 'block' },
  { key: 'max_notification', label: 'Отправка в MAX' },
  { key: 'png', label: 'PNG', align: 'right' },
]

// Пагинация здесь клиентская: `/api/priem/site-updates` отдаёт историю целиком и
// limit/offset не принимает. Серверную пагинацию в этой итерации делали только
// для справочника людей, где счёт идёт на тысячи строк; здесь она свелась бы к
// правке ещё одного сервиса ради списка, который растёт по записи в сутки.
// Если история станет заметно длиннее — переносить отбор в SQL нужно тут.
const PAGE_SIZE_OPTIONS = [10, 25, 50]
const page = ref(1)
const pageSize = ref(25)
const paged = computed(() =>
  store.items.slice((page.value - 1) * pageSize.value, page.value * pageSize.value),
)
const previewId = ref<number | null>(null)
const previewSrc = ref<string | null>(null)
const previewError = ref<string | null>(null)
const busyId = ref<number | null>(null)

function changedSourcesLabel(item: SiteUpdateRecord): string {
  const names = item.changed_sources.map((source) => source.name)
  if (names.length <= 2) return names.join(', ')
  return `${names.slice(0, 2).join(', ')} и ещё ${names.length - 2}`
}

function changedSourcesTitle(item: SiteUpdateRecord): string {
  return item.changed_sources.map((source) => source.name).join('\n')
}

async function togglePreview(updateId: number) {
  if (previewId.value === updateId) {
    previewId.value = null
    previewSrc.value = null
    return
  }
  previewId.value = updateId
  previewSrc.value = null
  previewError.value = null
  busyId.value = updateId
  try {
    const payload = await store.fetchPng(updateId)
    previewSrc.value = `data:image/png;base64,${payload.content_base64}`
  } catch (error) {
    previewError.value = error instanceof Error ? error.message : 'Не удалось загрузить PNG'
  } finally {
    busyId.value = null
  }
}

async function download(updateId: number) {
  busyId.value = updateId
  try {
    await store.downloadPng(updateId)
  } catch (error) {
    store.error = error instanceof Error ? error.message : 'Не удалось скачать PNG'
  } finally {
    busyId.value = null
  }
}

let requestVersion = 0

async function reload(silent = false) {
  if (silent && store.loading) return
  const version = ++requestVersion
  if (!silent) {
    store.loading = true
    store.error = null
  }
  try {
    const items = await listSiteUpdates()
    if (version !== requestVersion) return
    store.items = items
    store.error = null
  } catch (error) {
    if (version === requestVersion && !silent) {
      store.error = error instanceof Error ? error.message : 'Не удалось загрузить историю обновлений'
    }
  } finally {
    if (version === requestVersion && !silent) store.loading = false
  }
}

onMounted(reload)
useAutoRefresh(() => reload(true), { intervalMs: 30_000 })
</script>

<style scoped>
.muted {
  color: var(--muted);
  margin: 0;
}

.badge {
  display: inline-block;
  padding: 2px 10px;
  border-radius: 999px;
  font-size: 0.78rem;
  font-weight: 600;
  background: var(--surface-muted);
  color: var(--muted);
}

.badge-success {
  background: var(--success-soft);
  color: var(--success);
}

.preview-panel {
  overflow: auto;
}

.preview-image {
  max-width: 100%;
  border-radius: 8px;
  display: block;
}

.error-text {
  color: var(--danger);
}
</style>
