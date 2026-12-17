<script setup lang="ts">
import { computed, onActivated, onBeforeUnmount, onMounted, ref } from 'vue'
import {
  getSearchStatus,
  runSearch,
  type SearchSource,
  type SearchStatus,
  type SourceId,
} from '@/api/science'
import { HttpError } from '@/api/errors'
import { useToast } from '@/composables/useToast'
import PageHeader from '@/components/ui/PageHeader.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import openalexLogo from '@/assets/science-sources/openalex.png'
import crossrefLogo from '@/assets/science-sources/crossref.ico'
import orcidLogo from '@/assets/science-sources/orcid.svg'
import cyberleninkaLogo from '@/assets/science-sources/cyberleninka.ico'
import {
  JOB_STATUS,
  JOB_TITLES,
  confidencePercent,
  formatDateTime,
  humaniseSyncDate,
  jobSummary,
} from './scienceFormat'
import '../requests/requests.css'
import './science.css'

// «Поиск статей» — перенос страницы «Источники и идентификаторы» портала:
// источники, запуск поиска по кнопке, «Обновить все» и недавние находки. Поиск выполняет воркер; страница следит за
// заданиями, пока они идут.
const toast = useToast()
const data = ref<SearchStatus | null>(null)
const error = ref('')
const searchOrder: SourceId[] = ['cyberleninka', 'orcid', 'crossref', 'openalex']
const sourceLogos: Record<SourceId, string> = {
  openalex: openalexLogo,
  crossref: crossrefLogo,
  orcid: orcidLogo,
  cyberleninka: cyberleninkaLogo,
}
const starting = ref<SourceId | 'all' | null>(null)
let timer: number | undefined

const running = computed(() => (data.value?.jobs ?? []).some((j) => j.status === 'queued' || j.status === 'running'))

async function load() {
  error.value = ''
  try {
    data.value = await getSearchStatus()
  } catch (err) {
    error.value = err instanceof HttpError ? err.message : 'Не удалось загрузить состояние поиска'
  }
  schedule()
}

function schedule() {
  window.clearTimeout(timer)
  if (running.value) timer = window.setTimeout(load, 3000)
}

onMounted(load)
onBeforeUnmount(() => window.clearTimeout(timer))
let activatedOnce = false
onActivated(() => {
  if (!activatedOnce) {
    activatedOnce = true
    return
  }
  void load()
})

const connected = computed(() => (data.value?.sources ?? []).filter((s) => s.status === 'connected' && !s.paid))

function canRun(src: SearchSource): boolean {
  if (src.paid) return false
  return src.status === 'connected'
}

function actionLabel(src: SearchSource): string {
  if (src.paid) return 'Нужен платный ключ'
  return 'Обновить'
}

async function start(source: SourceId) {
  starting.value = source
  try {
    await runSearch(source)
    toast.success(`Поиск запущен: ${data.value?.sources.find((s) => s.id === source)?.name ?? source}`)
    await load()
    return true
  } catch (err) {
    toast.error(err instanceof HttpError ? err.message : 'Не удалось запустить поиск')
    return false
  } finally {
    starting.value = null
  }
}

async function runAll() {
  const sources = (data.value?.sources ?? [])
    .filter(canRun)
    .sort((a, b) => searchOrder.indexOf(a.id) - searchOrder.indexOf(b.id))
  if (!sources.length) return
  starting.value = 'all'
  let failed = 0
  for (const src of sources) {
    try {
      await runSearch(src.id)
    } catch {
      failed += 1
    }
  }
  starting.value = null
  const ok = sources.length - failed
  if (failed) toast.error(`Запущено ${ok} из ${sources.length}`)
  else toast.success(`Поиск запущен · ${ok} ${ok === 1 ? 'источник' : 'источника'}`)
  await load()
}

const STATUS_PILL: Record<SearchSource['status'], { title: string; badge: string }> = {
  connected: { title: 'Подключён', badge: 'badge-pass' },
  'not-set': { title: 'Не указан', badge: 'badge-inactive' },
}
</script>

<template>
  <div class="page">
    <PageHeader
      title="Поиск статей"
      :description="data?.scope === 'unit'
        ? 'Поиск статей сотрудников ваших подразделений во внешних источниках. Найденное ждёт подтверждения в «Найденных статьях».'
        : 'Поиск статей сотрудников института во внешних источниках. Найденное ждёт подтверждения в «Найденных статьях».'"
    >
      <template #actions>
        <button type="button" class="btn btn-secondary" :disabled="starting !== null || !data?.sources.some(canRun)" @click="runAll">
          <Icon name="refresh" :size="16" /> {{ starting === 'all' ? 'Обновляем…' : 'Обновить все' }}
        </button>
      </template>
    </PageHeader>

    <ErrorBanner v-if="error" :message="error" @retry="load" />

    <div class="sc-metrics">
      <div class="sc-metric">
        <span>Подключено источников</span>
        <strong>{{ connected.length }} из {{ data?.sources.length ?? 0 }}</strong>
      </div>
      <div class="sc-metric"><span>Последняя синхронизация</span><strong>{{ humaniseSyncDate(data?.last_sync_at ?? null) }}</strong></div>
      <div class="sc-metric">
        <span>Сотрудников с ORCID</span>
        <strong>{{ data?.staff_with_orcid ?? 0 }}<template v-if="data?.staff_total"> из {{ data.staff_total }}</template></strong>
      </div>
    </div>

    <section class="rq-card" style="margin-bottom: 16px">
      <h2 class="rq-card-title">Внешние источники</h2>
      <p class="rq-hint">Автоматический поиск — ежедневно в 05:00 по Москве, для публикаций с 1 января 2026 года. Показываем совпадения с уверенностью от 75%.</p>
      <div class="sc-sources">
        <div v-for="src in data?.sources ?? []" :key="src.id" class="sc-source">
          <div class="sc-source-identity">
            <span class="sc-source-avatar" aria-hidden="true">
              <img :src="sourceLogos[src.id]" alt="" width="32" height="32" />
            </span>
            <div class="sc-source-copy">
              <div class="sc-source-name">{{ src.name }}</div>
              <div class="sc-muted sc-small">{{ src.description }}</div>
            </div>
          </div>
          <div><span :class="STATUS_PILL[src.status].badge">{{ STATUS_PILL[src.status].title }}</span></div>
          <div class="sc-small sc-mono">{{ src.identifier ?? '—' }}</div>
          <div class="sc-source-action">
            <button
              type="button"
              class="btn btn-secondary"
              :disabled="!canRun(src) || starting !== null"
              @click="start(src.id)"
            >{{ starting === src.id ? 'Запуск…' : actionLabel(src) }}</button>
          </div>
        </div>
      </div>
    </section>

    <section class="rq-card" style="margin-bottom: 16px">
      <h2 class="rq-card-title">Запуски поиска</h2>
      <p v-if="!data?.jobs.length" class="rq-hint">Поиск ещё не запускался.</p>
      <ul v-else class="sc-list">
        <li v-for="job in data.jobs" :key="job.id">
          <div class="sc-meta" style="margin-top: 0">
            <strong>{{ JOB_TITLES[job.kind] }}</strong>
            <span :class="JOB_STATUS[job.status].badge">{{ JOB_STATUS[job.status].title }}</span>
            <span class="sc-muted sc-small">{{ formatDateTime(job.finished_at || job.started_at || job.created_at) }}</span>
          </div>
          <div v-if="jobSummary(job)" class="sc-small" :class="{ 'rq-text-danger': job.status === 'failed' }">{{ jobSummary(job) }}</div>
        </li>
      </ul>
    </section>

    <section class="rq-card">
      <h2 class="rq-card-title">Недавние находки</h2>
      <p v-if="!data?.recent.length" class="rq-hint">Пока нет результатов поиска.</p>
      <ul v-else class="sc-list">
        <li v-for="item in data.recent" :key="item.id">
          <div class="sc-title">{{ item.title }}</div>
          <div class="sc-meta sc-muted sc-small">
            <span>{{ item.full_name }}</span>
            <span>{{ item.source_title }} · уверенность {{ confidencePercent(item.confidence_score) }}%</span>
            <span>{{ humaniseSyncDate(item.created_at) }}</span>
            <span v-if="item.status === 'CONFIRMED'" class="badge-pass">Подтверждено</span>
            <span v-else-if="item.status === 'REJECTED'" class="badge-fail">Отклонено</span>
            <span v-else class="badge-scheduled">Нужна проверка</span>
          </div>
        </li>
      </ul>
      <RouterLink :to="{ name: 'science-found' }" class="rq-link sc-found-link">
        <span>Перейти ко всем находкам</span>
        <Icon name="chevron-right" :size="14" />
      </RouterLink>
    </section>
  </div>
</template>
