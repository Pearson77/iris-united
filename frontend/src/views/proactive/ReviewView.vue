<script setup lang="ts">
import { computed, onActivated, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  awardPoints,
  getProactiveMeta,
  type ProactiveMeta,
  listAchievements,
  searchStudents,
  type AchievementList,
  type AchievementStatus,
  type AchievementSummary,
  type StudentCandidate,
} from '@/api/proactive'
import { HttpError } from '@/api/errors'
import { useToast } from '@/composables/useToast'
import { useQuerySync } from '@/composables/useQuerySync'
import PageHeader from '@/components/ui/PageHeader.vue'
import FilterBar from '@/components/ui/FilterBar.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import { ACHIEVEMENT_BADGES, formatDateTime, pointsText, signedPoints } from './proactiveFormat'
import '../requests/requests.css'
import './proactive.css'

// Рабочее место проверяющего: очередь поданных достижений и ручное начисление
// баллов (произвольное число — за то, что не укладывается в виды достижений).
const router = useRouter()
const toast = useToast()

const data = ref<AchievementList | null>(null)
const meta = ref<ProactiveMeta | null>(null)
const loading = ref(false)
const error = ref('')
const search = ref('')
const status = ref('pending')
const page = ref('1')
const PAGE_SIZE = 25
useQuerySync({ q: search, status, page })

const pageNum = computed(() => Math.max(1, Number(page.value) || 1))
watch([search, status], () => { page.value = '1' })

const STATUS_LABELS: Array<[AchievementStatus, string]> = [
  ['pending', 'На проверке'],
  ['approved', 'Засчитано'],
  ['rejected', 'Отклонено'],
  ['withdrawn', 'Отозвано'],
]
const statusOptions = computed<SelectOption<string>[]>(() => [
  { value: '', label: 'Все статусы' },
  ...STATUS_LABELS.map(([value, label]) => {
    const count = data.value?.status_counts[value]
    return { value, label: count ? `${label} · ${count}` : label }
  }),
])

const columns: Column<AchievementSummary>[] = [
  { key: 'title', label: 'Достижение', mobile: 'primary' },
  { key: 'full_name', label: 'Студент', width: '220px' },
  { key: 'status', label: 'Статус', width: '130px' },
  { key: 'created_at', label: 'Подано', width: '150px' },
]

async function load() {
  loading.value = true
  error.value = ''
  try {
    meta.value = await getProactiveMeta()
    data.value = await listAchievements({
      scope: 'all',
      status: status.value as AchievementStatus | '',
      search: search.value,
      limit: PAGE_SIZE,
      offset: (pageNum.value - 1) * PAGE_SIZE,
    })
  } catch (err) {
    error.value = err instanceof HttpError ? err.message : 'Не удалось загрузить достижения'
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch([search, status, page], load)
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

// --- Ручное начисление ---
const fullName = ref('')
const groupTitle = ref('')
const candidates = ref<StudentCandidate[]>([])
const searched = ref(false)
const searching = ref(false)
const chosen = ref<StudentCandidate | null>(null)
const awardValue = ref('')
const awardTitle = ref('')
const awardComment = ref('')
const awarding = ref(false)
const awardError = ref('')

async function findStudent() {
  awardError.value = ''
  chosen.value = null
  if (fullName.value.trim().length < 3) {
    awardError.value = 'Введите ФИО — хотя бы фамилию и имя'
    return
  }
  searching.value = true
  try {
    candidates.value = (await searchStudents(fullName.value.trim(), groupTitle.value.trim())).items
    searched.value = true
    if (candidates.value.length === 1) chosen.value = candidates.value[0]
  } catch (err) {
    awardError.value = err instanceof HttpError ? err.message : 'Не удалось найти студента'
  } finally {
    searching.value = false
  }
}

async function award() {
  awardError.value = ''
  const value = Number(awardValue.value)
  if (!chosen.value) awardError.value = 'Выберите студента'
  else if (!Number.isInteger(value) || value === 0) awardError.value = 'Баллы — целое число, не ноль (минус — снять)'
  else if (!awardTitle.value.trim()) awardError.value = 'Напишите, за что начисление — студент это увидит'
  if (awardError.value || !chosen.value) return
  awarding.value = true
  try {
    await awardPoints({
      profile_id: chosen.value.profile_id,
      points: value,
      title: awardTitle.value.trim(),
      comment: awardComment.value.trim(),
    })
    toast.success(`${chosen.value.full_name}: ${signedPoints(value)} б.`)
    awardValue.value = ''
    awardTitle.value = ''
    awardComment.value = ''
  } catch (err) {
    awardError.value = err instanceof HttpError ? err.message : 'Не удалось начислить баллы'
  } finally {
    awarding.value = false
  }
}
</script>

<template>
  <div class="page">
    <PageHeader
      title="Проверка достижений"
      description="Засчитайте подтверждённое участие стандартными баллами вида или своим числом, либо отклоните с причиной. Студент узнает о решении в MAX или Telegram."
    />

    <ErrorBanner v-if="error" :message="error" @retry="load" />

    <FilterBar v-model:search="search" search-placeholder="Достижение или ФИО..." :active-count="status ? 1 : 0">
      <label class="field">
        <span class="field-label sr-only">Статус</span>
        <SelectMenu v-model="status" :options="statusOptions" aria-label="Статус" />
      </label>
    </FilterBar>

    <DataTable
      :columns="columns"
      :rows="data?.items ?? []"
      row-key="id"
      :loading="loading"
      clickable
      :empty-message="status === 'pending' ? 'Очередь пуста — всё проверено' : 'Ничего не найдено'"
      :page="pageNum"
      :page-size="PAGE_SIZE"
      :total="data?.total ?? 0"
      @row-click="open"
      @update:page="(value: number) => (page = String(value))"
    >
      <template #cell-title="{ row }">
        <div class="pa-title">{{ row.title }}</div>
        <div class="pa-muted pa-small">
          {{ row.category_title || 'Другое' }}
          <template v-if="row.awarded_points != null"> · {{ pointsText(row.awarded_points) }}</template>
        </div>
      </template>
      <template #cell-full_name="{ row }">
        <div>{{ row.full_name }}</div>
        <div class="pa-muted pa-small">{{ row.study_group_title }}</div>
      </template>
      <template #cell-status="{ row }">
        <span :class="ACHIEVEMENT_BADGES[row.status]">{{ row.status_title }}</span>
      </template>
      <template #cell-created_at="{ row }">
        <span class="pa-muted">{{ formatDateTime(row.created_at) }}</span>
      </template>
    </DataTable>

    <section v-if="meta?.can_award_manually" class="rq-card pa-stack" style="margin-top: 20px">
      <h2 class="rq-card-title">Начислить баллы вручную</h2>
      <p class="rq-hint">
        Для активностей, которые не проходят через мероприятия и достижения. Отрицательное число снимает баллы —
        например, начисленные по ошибке.
      </p>
      <form class="pa-inline-form" @submit.prevent="findStudent">
        <label class="field">
          <span class="field-label">ФИО студента</span>
          <input v-model="fullName" class="input" type="text" maxlength="255" placeholder="Иванов Пётр Сергеевич" />
        </label>
        <label class="field">
          <span class="field-label">Группа</span>
          <input v-model="groupTitle" class="input" type="text" maxlength="255" placeholder="Необязательно" />
        </label>
        <button type="submit" class="btn btn-secondary" :disabled="searching">
          <Icon name="search" :size="16" /> Найти
        </button>
      </form>

      <p v-if="searched && !candidates.length" class="rq-hint">Студент не найден — проверьте написание ФИО.</p>
      <ul v-if="candidates.length > 1" class="pa-candidates" aria-label="Найденные студенты">
        <li v-for="candidate in candidates" :key="candidate.profile_id">
          <button
            type="button"
            class="btn btn-secondary"
            :class="{ 'pa-candidate-active': chosen?.profile_id === candidate.profile_id }"
            @click="chosen = candidate"
          >
            {{ candidate.full_name }} <span class="pa-muted">{{ candidate.study_group_title }}</span>
          </button>
        </li>
      </ul>

      <form v-if="chosen" class="pa-inline-form" @submit.prevent="award">
        <p class="pa-wide rq-text">
          <strong>{{ chosen.full_name }}</strong>
          <span v-if="chosen.study_group_title" class="pa-muted">, {{ chosen.study_group_title }}</span>
        </p>
        <label class="field">
          <span class="field-label">Баллы</span>
          <input v-model="awardValue" class="input" type="number" step="1" min="-1000" max="1000" inputmode="numeric" />
        </label>
        <label class="field">
          <span class="field-label">За что</span>
          <input v-model="awardTitle" class="input" type="text" maxlength="300" placeholder="Организация субботника" />
        </label>
        <label class="field pa-wide">
          <span class="field-label">Комментарий</span>
          <input v-model="awardComment" class="input" type="text" maxlength="4000" placeholder="Необязательно" />
        </label>
        <div class="pa-wide action-row">
          <button type="submit" class="btn btn-primary" :disabled="awarding">Начислить</button>
          <RouterLink :to="{ name: 'proactive-student', params: { id: chosen.profile_id } }" class="btn btn-secondary">
            Баллы студента
          </RouterLink>
        </div>
      </form>

      <div v-if="awardError" class="rq-notice rq-notice-danger" role="alert">
        <Icon name="alert" :size="16" /> <span>{{ awardError }}</span>
      </div>
    </section>
  </div>
</template>
