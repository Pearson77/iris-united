<script setup lang="ts">
import { onActivated, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { listAchievements, type AchievementList, type AchievementSummary } from '@/api/proactive'
import { HttpError } from '@/api/errors'
import PageHeader from '@/components/ui/PageHeader.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import { ACHIEVEMENT_BADGES, formatDate, formatDateTime } from './proactiveFormat'
import '../requests/requests.css'
import './proactive.css'

// Свои поданные достижения и решения по ним.
const router = useRouter()
const data = ref<AchievementList | null>(null)
const loading = ref(false)
const error = ref('')
const page = ref(1)
const PAGE_SIZE = 25

const columns: Column<AchievementSummary>[] = [
  { key: 'title', label: 'Достижение', mobile: 'primary' },
  { key: 'status', label: 'Статус', width: '140px' },
  { key: 'awarded_points', label: 'Баллы', width: '90px', align: 'right' },
  { key: 'created_at', label: 'Подано', width: '150px' },
]

async function load() {
  loading.value = true
  error.value = ''
  try {
    data.value = await listAchievements({ scope: 'mine', limit: PAGE_SIZE, offset: (page.value - 1) * PAGE_SIZE })
  } catch (err) {
    error.value = err instanceof HttpError ? err.message : 'Не удалось загрузить достижения'
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch(page, load)
let activatedOnce = false
onActivated(() => {
  if (!activatedOnce) {
    activatedOnce = true
    return
  }
  void load()
})

function open(row: AchievementSummary) {
  router.push({ name: 'proactive-achievement-detail', params: { id: row.id } })
}
</script>

<template>
  <div class="page">
    <PageHeader
      title="Мои достижения"
      description="Подтверждения участия в мероприятиях и активностях, за которые баллы не начислились сами: выезды, конкурсы, волонтёрство. Решение придёт в MAX или Telegram."
    >
      <template #actions>
        <RouterLink :to="{ name: 'proactive-achievement-create' }" class="btn btn-primary">
          <Icon name="plus" :size="16" /> Подать достижение
        </RouterLink>
      </template>
    </PageHeader>

    <ErrorBanner v-if="error" :message="error" @retry="load" />

    <DataTable
      :columns="columns"
      :rows="data?.items ?? []"
      row-key="id"
      :loading="loading"
      clickable
      empty-message="Вы ещё не подавали достижений"
      :page="page"
      :page-size="PAGE_SIZE"
      :total="data?.total ?? 0"
      @row-click="open"
      @update:page="(value: number) => (page = value)"
    >
      <template #cell-title="{ row }">
        <div class="pa-title">{{ row.title }}</div>
        <div class="pa-muted pa-small">
          {{ row.category_title || 'Другое' }}<template v-if="row.activity_date"> · {{ formatDate(row.activity_date) }}</template>
        </div>
      </template>
      <template #cell-status="{ row }">
        <span :class="ACHIEVEMENT_BADGES[row.status]">{{ row.status_title }}</span>
      </template>
      <template #cell-awarded_points="{ row }">
        <span class="pa-points">{{ row.awarded_points ?? '—' }}</span>
      </template>
      <template #cell-created_at="{ row }">
        <span class="pa-muted">{{ formatDateTime(row.created_at) }}</span>
      </template>
    </DataTable>
  </div>
</template>
