<template>
  <section class="stack">
    <header class="section-head">
      <h2>Детали направления</h2>
    </header>
    <LoadingSpinner v-if="stats.loading" />
    <ErrorBanner v-else-if="stats.error" :message="stats.error" @retry="reload" />
    <div v-if="stats.detail" class="panel">
      <p><strong>Источник:</strong> {{ stats.detail.source_id }}</p>
      <p v-if="stats.detail.latest"><strong>Последний итог:</strong> {{ stats.detail.latest.total_applications }}</p>
      <ul>
        <li v-for="item in stats.detail.items" :key="item.snapshot_date + item.captured_at">
          {{ item.snapshot_date }}: {{ item.total_applications }} всего,
          {{ item.consent_priority_1_count + item.consent_priority_2_count }} согласий П1+П2,
          {{ item.target_applications }} заявлений на целевое
        </li>
      </ul>
    </div>
  </section>
</template>

<script setup lang="ts">
import { watch } from 'vue'
import { useRoute } from 'vue-router'
import { useAutoRefresh } from '../../composables/useAutoRefresh'
import { getDirectionDetail } from '../../api/stats'
import { useStatsStore } from '../../stores/stats'
import LoadingSpinner from '../../components/LoadingSpinner.vue'
import ErrorBanner from '../../components/ErrorBanner.vue'

const route = useRoute()
const stats = useStatsStore()

let requestVersion = 0

async function reload(silent = false) {
  if (silent && stats.loading) return
  const version = ++requestVersion
  const sourceId = String(route.params.id ?? '')
  if (!silent) {
    stats.loading = true
    stats.error = null
  }
  try {
    const detail = await getDirectionDetail(sourceId)
    if (version !== requestVersion) return
    stats.detail = detail
    stats.error = null
  } catch (error) {
    if (version === requestVersion && !silent) {
      stats.error = error instanceof Error ? error.message : 'Не удалось загрузить детали направления'
    }
  } finally {
    if (version === requestVersion && !silent) stats.loading = false
  }
}

watch(() => route.params.id, () => reload(), { immediate: true })
useAutoRefresh(() => reload(true), { intervalMs: 30_000 })
</script>
