<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import {
  cancelAward,
  getProactiveMeta,
  getStudentCard,
  type PointTransaction,
  type ProactiveMeta,
  type StudentCard,
} from '@/api/proactive'
import { HttpError } from '@/api/errors'
import { useToast } from '@/composables/useToast'
import { useConfirm } from '@/composables/useConfirm'
import PageHeader from '@/components/ui/PageHeader.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import {
  ACHIEVEMENT_BADGES,
  RESERVATION_BADGES,
  formatDateTime,
  semesterLabel,
  signedPoints,
} from './proactiveFormat'
import '../requests/requests.css'
import './proactive.css'

// Баллы одного студента за семестр — для преподавателей и проверяющих.
defineProps<{ embedded?: boolean }>()
const route = useRoute()
const toast = useToast()
const { confirm } = useConfirm()

const meta = ref<ProactiveMeta | null>(null)
const card = ref<StudentCard | null>(null)
const loading = ref(true)
const error = ref('')
const semester = ref(typeof route.query.semester === 'string' ? route.query.semester : '')

const semesterOptions = computed<SelectOption<string>[]>(() => [
  { value: '', label: 'Текущий семестр' },
  ...(meta.value?.semesters ?? []).map((item) => ({ value: String(item.id), label: semesterLabel(item) })),
])

async function load() {
  loading.value = true
  error.value = ''
  try {
    if (!meta.value) meta.value = await getProactiveMeta()
    card.value = await getStudentCard(String(route.params.id), semester.value ? Number(semester.value) : null)
  } catch (err) {
    error.value = err instanceof HttpError ? err.message : 'Не удалось загрузить баллы студента'
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch(semester, load)
watch(() => route.params.id, (id, old) => { if (id && id !== old) void load() })

const pageTitle = computed(() => card.value?.full_name || 'Баллы студента')
const canCancel = computed(() => Boolean(meta.value?.can_award_manually && card.value?.semester.status === 'active'))

const historyColumns: Column<PointTransaction>[] = [
  { key: 'title', label: 'За что', mobile: 'primary' },
  { key: 'source_title', label: 'Откуда', width: '130px' },
  { key: 'created_at', label: 'Когда', width: '150px' },
  { key: 'points', label: 'Баллы', width: '90px', align: 'right' },
]

async function cancel(row: PointTransaction) {
  const ok = await confirm({
    title: 'Отменить начисление?',
    message: `«${row.title}», ${signedPoints(row.points)} б. Студент не получит уведомления.`,
    confirmLabel: 'Отменить начисление',
  })
  if (!ok) return
  try {
    await cancelAward(row.id)
    toast.success('Начисление отменено')
    await load()
  } catch (err) {
    toast.error(err instanceof HttpError ? err.message : 'Не удалось отменить')
  }
}
</script>

<template>
  <div class="page">
    <PageHeader v-if="!embedded" :title="pageTitle" :description="card?.study_group_title || undefined" />

    <ErrorBanner v-if="error" :message="error" @retry="load" />
    <div v-if="loading && !card" class="rq-card rq-muted">Загружаем…</div>

    <template v-else-if="card">
      <div class="pa-toolbar">
        <label class="field">
          <span class="field-label sr-only">Семестр</span>
          <SelectMenu v-model="semester" :options="semesterOptions" aria-label="Семестр" />
        </label>
      </div>

      <p v-if="embedded">Всего начислено за всё время: <strong>{{ card.all_time_earned ?? card.balance.earned }}</strong> бонусов за инициативность. Ниже — начисления выбранного семестра.</p>
      <div class="pa-metrics">
        <div class="pa-metric pa-metric-accent">
          <span>Заработано</span>
          <strong>{{ card.balance.earned }}</strong>
        </div>
        <div class="pa-metric pa-metric-text">
          <span>Категория</span>
          <strong>{{ card.level?.title ?? '—' }}</strong>
        </div>
        <div class="pa-metric">
          <span>Доступно</span>
          <strong>{{ card.balance.available }}</strong>
          <small v-if="card.balance.held">в резерве {{ card.balance.held }}</small>
        </div>
        <div class="pa-metric">
          <span>Потрачено</span>
          <strong>{{ card.balance.spent }}</strong>
        </div>
      </div>

      <section class="pa-stack">
        <h2 class="rq-card-title">Начисления</h2>
        <DataTable :columns="historyColumns" :rows="card.transactions" row-key="id" empty-message="Начислений нет">
          <template #cell-title="{ row }">
            <RouterLink v-if="row.source_url" :to="row.source_url" class="pa-title rq-link">{{ row.title }}</RouterLink>
            <div v-else class="pa-title">{{ row.title }}</div>
            <div v-if="row.comment || row.actor_name" class="pa-muted pa-small">
              {{ [row.comment, row.actor_name].filter(Boolean).join(' · ') }}
            </div>
            <button
              v-if="canCancel && row.source === 'manual'"
              type="button"
              class="btn btn-secondary btn-sm"
              style="margin-top: 6px"
              @click.stop="cancel(row)"
            >Отменить</button>
          </template>
          <template #cell-created_at="{ row }">
            <span class="pa-muted">{{ formatDateTime(row.created_at) }}</span>
          </template>
          <template #cell-points="{ row }">
            <span class="pa-points" :class="row.points > 0 ? 'pa-points-plus' : 'pa-points-minus'">
              {{ signedPoints(row.points) }}
            </span>
          </template>
        </DataTable>
      </section>

      <section v-if="card.achievements.length" class="pa-stack">
        <h2 class="rq-card-title">Достижения</h2>
        <ul class="pa-files">
          <li v-for="item in card.achievements" :key="item.id">
            <RouterLink :to="{ name: 'proactive-achievement-detail', params: { id: item.id } }" class="rq-link">
              {{ item.title }}
            </RouterLink>
            <span :class="ACHIEVEMENT_BADGES[item.status]">{{ item.status_title }}</span>
          </li>
        </ul>
      </section>

      <section v-if="card.reservations.length" class="pa-stack">
        <h2 class="rq-card-title">Обмен на призы</h2>
        <ul class="pa-files">
          <li v-for="item in card.reservations" :key="item.id">
            <RouterLink :to="{ name: 'request-detail', params: { id: item.request_id } }" class="rq-link">
              {{ item.prize_title }}<template v-if="item.quantity > 1"> × {{ item.quantity }}</template>
            </RouterLink>
            <span class="pa-muted pa-small">{{ item.points }} б.</span>
            <span :class="RESERVATION_BADGES[item.state]">{{ item.state_title }}</span>
          </li>
        </ul>
      </section>
    </template>
  </div>
</template>
