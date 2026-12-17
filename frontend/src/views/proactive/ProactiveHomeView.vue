<script setup lang="ts">
import { computed, onActivated, onMounted, ref, watch } from 'vue'
import { getMyPoints, getProactiveMeta, type MyPoints, type ProactiveMeta } from '@/api/proactive'
import { HttpError } from '@/api/errors'
import PageHeader from '@/components/ui/PageHeader.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import {
  RESERVATION_BADGES,
  formatDateTime,
  pointsText,
  semesterLabel,
  signedPoints,
} from './proactiveFormat'
import '../requests/requests.css'
import './proactive.css'

// Главная раздела. Студенту — его баллы за семестр: сколько заработано (это
// рейтинг и категория), сколько можно потратить и откуда что взялось. Тем, кто
// баллы не копит (преподаватели, проверяющие), — куда идти дальше.
const meta = ref<ProactiveMeta | null>(null)
const points = ref<MyPoints | null>(null)
const semesterId = ref('')
const loading = ref(true)
const error = ref('')

const semesterOptions = computed<SelectOption<string>[]>(() => [
  { value: '', label: 'Текущий семестр' },
  ...(meta.value?.semesters ?? []).map((item) => ({ value: String(item.id), label: semesterLabel(item) })),
])

async function load() {
  loading.value = true
  error.value = ''
  try {
    meta.value = await getProactiveMeta()
    points.value = meta.value.can_participate
      ? await getMyPoints(semesterId.value ? Number(semesterId.value) : null)
      : null
  } catch (err) {
    error.value = err instanceof HttpError ? err.message : 'Не удалось загрузить баллы'
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch(semesterId, load)
let activatedOnce = false
onActivated(() => {
  if (!activatedOnce) {
    activatedOnce = true
    return
  }
  void load()
})

const historyColumns: Column<MyPoints['transactions'][number]>[] = [
  { key: 'title', label: 'За что', mobile: 'primary' },
  { key: 'source_title', label: 'Откуда', width: '140px' },
  { key: 'created_at', label: 'Когда', width: '150px' },
  { key: 'points', label: 'Баллы', width: '90px', align: 'right' },
]

const reservationColumns: Column<MyPoints['reservations'][number]>[] = [
  { key: 'prize_title', label: 'Приз', mobile: 'primary' },
  { key: 'state', label: 'Баллы', width: '150px' },
  { key: 'points', label: 'Стоимость', width: '110px', align: 'right' },
]
</script>

<template>
  <div class="page">
    <PageHeader
      title="Инициативный студент"
      description="Баллы за участие в мероприятиях, опросах и других активностях института. Их можно потратить на призы из каталога."
    >
      <template v-if="meta?.can_participate" #actions>
        <RouterLink :to="{ name: 'proactive-achievement-create' }" class="btn btn-secondary">
          <Icon name="plus" :size="16" /> Подать достижение
        </RouterLink>
        <RouterLink :to="{ name: 'proactive-catalog' }" class="btn btn-primary">
          <Icon name="gift" :size="16" /> Обменять баллы
        </RouterLink>
      </template>
    </PageHeader>

    <ErrorBanner v-if="error" :message="error" @retry="load" />
    <div v-if="loading && !meta" class="rq-card rq-muted">Загружаем…</div>

    <template v-else-if="meta && !meta.can_participate">
      <div class="rq-card pa-stack">
        <p class="rq-hint">
          Баллы копят студенты. Вам доступны разделы для работы с ними:
        </p>
        <div class="action-row">
          <RouterLink v-if="meta.can_view_reports" :to="{ name: 'proactive-report' }" class="btn btn-secondary">
            <Icon name="chart" :size="16" /> Итоги семестра
          </RouterLink>
          <RouterLink v-if="meta.can_review" :to="{ name: 'proactive-review' }" class="btn btn-secondary">
            <Icon name="check-circle" :size="16" /> Проверка достижений
          </RouterLink>
          <RouterLink :to="{ name: 'proactive-rating' }" class="btn btn-secondary">
            <Icon name="trophy" :size="16" /> Рейтинг
          </RouterLink>
          <RouterLink v-if="meta.can_manage" :to="{ name: 'proactive-settings' }" class="btn btn-secondary">
            <Icon name="settings" :size="16" /> Настройки раздела
          </RouterLink>
        </div>
      </div>
    </template>

    <template v-else-if="meta">
      <div v-if="!meta.semesters.length" class="rq-card rq-muted">
        Семестр ещё не открыт — баллы начнут начисляться, когда администратор раздела его откроет.
      </div>

      <template v-else-if="points?.semester && points.balance">
        <div class="pa-toolbar">
          <label class="field">
            <span class="field-label sr-only">Семестр</span>
            <SelectMenu v-model="semesterId" :options="semesterOptions" aria-label="Семестр" />
          </label>
          <span v-if="points.semester.status === 'closed'" class="badge-inactive">Семестр закрыт — итоги зафиксированы</span>
        </div>

        <div class="pa-metrics">
          <div class="pa-metric pa-metric-accent">
            <span>Заработано за семестр</span>
            <strong>{{ points.balance.earned }}</strong>
            <small v-if="points.place">{{ points.place }}-е место в рейтинге</small>
          </div>
          <div class="pa-metric">
            <span>Можно потратить</span>
            <strong>{{ points.balance.available }}</strong>
            <small v-if="points.balance.held">ещё {{ pointsText(points.balance.held) }} в резерве</small>
          </div>
          <div class="pa-metric">
            <span>Потрачено на призы</span>
            <strong>{{ points.balance.spent }}</strong>
          </div>
          <div class="pa-metric pa-metric-text">
            <span>Категория активности</span>
            <strong>{{ points.level?.title ?? '—' }}</strong>
            <small v-if="!points.level">Пока не определяется</small>
          </div>
        </div>

        <p class="rq-hint">
          Траты на призы не уменьшают рейтинг. Пороги категорий отменены; новый алгоритм определения категорий пока не реализован.
          В новом семестре баллы начинаются с нуля.
        </p>

        <section class="pa-stack">
          <h2 class="rq-card-title">Откуда баллы</h2>
          <DataTable
            :columns="historyColumns"
            :rows="points.transactions"
            row-key="id"
            empty-message="Баллов за этот семестр пока нет. Участвуйте в мероприятиях и подавайте достижения."
          >
            <template #cell-title="{ row }">
              <div class="pa-title">{{ row.title }}</div>
              <div v-if="row.comment" class="pa-muted pa-small">{{ row.comment }}</div>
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

        <section v-if="points.reservations.length" class="pa-stack">
          <h2 class="rq-card-title">Обмен на призы</h2>
          <DataTable :columns="reservationColumns" :rows="points.reservations" row-key="id">
            <template #cell-prize_title="{ row }">
              <RouterLink :to="{ name: 'request-detail', params: { id: row.request_id } }" class="pa-title">
                {{ row.prize_title }}<template v-if="row.quantity > 1"> × {{ row.quantity }}</template>
              </RouterLink>
              <div class="pa-muted pa-small">Заявка № {{ row.request_id }}</div>
            </template>
            <template #cell-state="{ row }">
              <span :class="RESERVATION_BADGES[row.state]">{{ row.state_title }}</span>
            </template>
            <template #cell-points="{ row }">
              <span class="pa-points">{{ row.points }}</span>
            </template>
          </DataTable>
        </section>
      </template>
    </template>
  </div>
</template>
