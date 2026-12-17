<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import {
  changeRequestStatus,
  getRequest,
  withdrawRequest,
  type RequestDetail,
  type RequestStatus,
} from '@/api/requests'
import { HttpError } from '@/api/errors'
import { useConfirm } from '@/composables/useConfirm'
import { useToast } from '@/composables/useToast'
import PageHeader from '@/components/ui/PageHeader.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import PersonLink from '@/components/ui/PersonLink.vue'
import RequestStatusTag from './RequestStatusTag.vue'
import { formatDateTime, formatSize } from './requestFormat'
import './requests.css'

const route = useRoute()
const toast = useToast()
const { confirm } = useConfirm()

const request = ref<RequestDetail | null>(null)
const loading = ref(true)
const error = ref('')

const pageTitle = computed(() => (request.value ? `Заявка № ${request.value.id}` : 'Заявка'))

async function load() {
  const id = String(route.params.id ?? '')
  if (!id) return
  loading.value = true
  error.value = ''
  try {
    request.value = await getRequest(id)
    resetDecision()
  } catch (err) {
    error.value = err instanceof HttpError ? err.message : 'Не удалось загрузить заявку'
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch(() => route.params.id, (value, previous) => {
  if (value && value !== previous) void load()
})

// --- Решение рассматривающего ---------------------------------------------

const STATUS_OPTIONS: SelectOption<RequestStatus>[] = [
  { value: 'pending', label: 'В ожидании' },
  { value: 'in_progress', label: 'В работе' },
  { value: 'done', label: 'Выполнено' },
  { value: 'cancelled', label: 'Отменено' },
]

const nextStatus = ref<RequestStatus>('in_progress')
const resultUrl = ref('')
const comment = ref('')
const saving = ref(false)
const decisionError = ref('')

function resetDecision() {
  const current = request.value
  if (!current) return
  // Типичный следующий шаг: из ожидания — в работу, из работы — выполнено.
  nextStatus.value =
    current.status === 'pending' ? 'in_progress' : current.status === 'in_progress' ? 'done' : current.status
  resultUrl.value = current.result_url
  comment.value = ''
  decisionError.value = ''
}

const urlInvalid = computed(() => {
  const value = resultUrl.value.trim()
  return value !== '' && !/^https?:\/\/\S+$/i.test(value)
})

// У вида без ответа-ссылки (обмен баллов на приз) поля ссылки нет вовсе.
const hasResult = computed(() => Boolean(request.value?.result_label))
const isExchange = computed(() => request.value?.type === 'prize_exchange')

const decisionHint = computed(() => {
  if (request.value?.type === 'appeal') return 'При завершении или отмене обращения напишите ответ студенту.'
  if (isExchange.value) {
    switch (nextStatus.value) {
      case 'done':
        return 'Баллы спишутся, студент получит сообщение, что приз можно забрать.'
      case 'cancelled':
        return 'Зарезервированные баллы вернутся студенту. Напишите причину в комментарии.'
      case 'in_progress':
        return 'Баллы останутся в резерве, студент получит сообщение.'
      default:
        return 'Баллы останутся в резерве, студент получит сообщение.'
    }
  }
  switch (nextStatus.value) {
    case 'in_progress':
      return 'Автор получит сообщение, что заявку взяли в работу.'
    case 'done':
      return 'Автор получит сообщение с решением и ссылкой.'
    case 'cancelled':
      return 'Автор получит сообщение об отмене. Напишите причину в комментарии.'
    default:
      return 'Автор получит сообщение, что заявка снова в ожидании.'
  }
})

const unchanged = computed(() => {
  const current = request.value
  if (!current) return true
  return (
    nextStatus.value === current.status &&
    resultUrl.value.trim() === current.result_url &&
    !comment.value.trim()
  )
})

async function saveDecision() {
  const current = request.value
  if (!current || saving.value) return
  decisionError.value = ''
  if (urlInvalid.value) {
    decisionError.value = 'Ссылка должна начинаться с http:// или https://'
    return
  }
  if (hasResult.value && nextStatus.value === 'done' && !resultUrl.value.trim()) {
    const ok = await confirm({
      title: 'Закрыть без ссылки?',
      message: `Автор не получит «${current.result_label.toLowerCase()}». Закрыть заявку всё равно?`,
      confirmLabel: 'Закрыть без ссылки',
    })
    if (!ok) return
  }
  saving.value = true
  try {
    request.value = await changeRequestStatus(current.id, {
      status: nextStatus.value,
      result_url: resultUrl.value.trim(),
      comment: comment.value.trim(),
    })
    toast.success(`Статус: «${request.value.status_title}». Автор уведомлён.`)
    resetDecision()
  } catch (err) {
    decisionError.value = err instanceof HttpError ? err.message : 'Не удалось сохранить решение'
  } finally {
    saving.value = false
  }
}

// --- Отзыв автором ------------------------------------------------------------

const withdrawing = ref(false)

async function withdraw() {
  const current = request.value
  if (!current || withdrawing.value) return
  const ok = await confirm({
    title: 'Отозвать заявку?',
    message: `Заявка № ${current.id} будет отменена. Подать её заново можно будет новой заявкой.`,
    confirmLabel: 'Отозвать',
    danger: true,
  })
  if (!ok) return
  withdrawing.value = true
  try {
    request.value = await withdrawRequest(current.id)
    toast.success('Заявка отозвана')
  } catch (err) {
    toast.error(err instanceof HttpError ? err.message : 'Не удалось отозвать заявку')
  } finally {
    withdrawing.value = false
  }
}

// --- Фото ---------------------------------------------------------------------

const images = computed(() =>
  (request.value?.attachments ?? []).filter((item) => item.content_type.startsWith('image/')),
)
const viewer = ref<number | null>(null)
const viewed = computed(() => (viewer.value == null ? null : images.value[viewer.value] ?? null))
const viewerEl = ref<HTMLElement | null>(null)

// Фокус в просмотрщик, чтобы стрелки и Esc работали сразу после открытия.
watch(viewer, async (value) => {
  if (value == null) return
  await nextTick()
  viewerEl.value?.focus()
})

function step(delta: number) {
  if (viewer.value == null || !images.value.length) return
  viewer.value = (viewer.value + delta + images.value.length) % images.value.length
}

function onViewerKey(event: KeyboardEvent) {
  if (event.key === 'Escape') viewer.value = null
  if (event.key === 'ArrowRight') step(1)
  if (event.key === 'ArrowLeft') step(-1)
}
</script>

<template>
  <div class="page">
    <PageHeader :title="pageTitle">
      <template v-if="request" #title-tag>
        <RequestStatusTag :status="request.status" :title="request.status_title" />
      </template>
      <template v-if="request" #description>
        <p class="page-description table-note">
          {{ request.type_title }} · подана {{ formatDateTime(request.created_at) }}
        </p>
      </template>
      <template v-if="request?.can_withdraw" #actions>
        <button type="button" class="btn btn-secondary" :disabled="withdrawing" @click="withdraw">
          <Icon name="ban" :size="16" /> {{ withdrawing ? 'Отзываем…' : 'Отозвать' }}
        </button>
      </template>
    </PageHeader>

    <ErrorBanner v-if="error" :message="error" @retry="load" />
    <div v-if="loading && !request" class="rq-card rq-muted">Загружаем заявку…</div>

    <div v-if="request" class="rq-layout">
      <div class="rq-main">
        <!-- Итог — первым: ради него автор и открывает карточку. -->
        <div v-if="request.status === 'done'" class="rq-notice rq-notice-success">
          <Icon name="check" :size="16" />
          <div>
            <strong>Заявка выполнена.</strong>
            <template v-if="request.result_url">
              {{ request.result_label }}:
              <a :href="request.result_url" target="_blank" rel="noopener noreferrer" class="rq-link">
                {{ request.result_url }}
              </a>
            </template>
            <div v-if="request.resolution_comment" class="rq-notice-meta">{{ request.resolution_comment }}</div>
          </div>
        </div>
        <div v-else-if="request.status === 'cancelled'" class="rq-notice rq-notice-danger">
          <Icon name="ban" :size="16" />
          <div>
            <strong>Заявка отменена.</strong>
            <div v-if="request.resolution_comment" class="rq-notice-meta">{{ request.resolution_comment }}</div>
          </div>
        </div>

        <section class="rq-card">
          <span class="rq-field-label">{{ request.title_label }}</span>
          <h2 class="rq-subject">{{ request.title }}</h2>
          <div v-for="field in request.fields" :key="field.code" class="rq-value-block">
            <span class="rq-field-label">{{ field.title }}</span>
            <div class="rq-text" :class="{ 'rq-text-long': field.kind === 'textarea' }">
              {{ field.value || '—' }}
            </div>
          </div>
        </section>

        <section v-if="request.attachments.length" class="rq-card">
          <h2 class="rq-card-title">Фотографии · {{ request.attachments.length }}</h2>
          <ul class="rq-gallery">
            <li v-for="(item, index) in images" :key="item.id">
              <button type="button" class="rq-thumb" :aria-label="`Открыть ${item.file_name}`" @click="viewer = index">
                <img :src="item.url" :alt="item.file_name" loading="lazy" />
              </button>
              <a :href="`${item.url}?download=true`" class="rq-thumb-name" :title="`Скачать ${item.file_name}`">
                <Icon name="download" :size="13" />
                <span>{{ item.file_name }}</span>
                <span class="rq-muted">{{ formatSize(item.size_bytes) }}</span>
              </a>
            </li>
          </ul>
        </section>
      </div>

      <aside class="rq-side">
        <section class="rq-card">
          <h2 class="rq-card-title">Сведения</h2>
          <dl class="rq-facts">
            <dt>Автор</dt>
            <dd>
              <PersonLink
                :name="request.author_name"
                :profile-id="request.author_profile_id"
                :kind="request.author_kind === 'student' ? 'student' : 'employee'"
              />
            </dd>
            <dt>Вид</dt>
            <dd>{{ request.type_title }}</dd>
            <dt>Подана</dt>
            <dd>{{ formatDateTime(request.created_at) }}</dd>
            <template v-if="request.assignee_name">
              <dt>Рассматривает</dt>
              <dd>{{ request.assignee_name }}</dd>
            </template>
            <template v-if="request.resolved_at">
              <dt>Решение</dt>
              <dd>{{ formatDateTime(request.resolved_at) }}</dd>
            </template>
          </dl>
        </section>

        <form v-if="request.can_manage" class="rq-card rq-decision" @submit.prevent="saveDecision">
          <h2 class="rq-card-title">Решение</h2>
          <label class="field">
            <span class="field-label">Статус</span>
            <SelectMenu v-model="nextStatus" :options="STATUS_OPTIONS" aria-label="Статус" />
          </label>
          <label v-if="hasResult && (nextStatus === 'done' || request.result_url)" class="field">
            <span class="field-label">{{ request.result_label }}</span>
            <input
              v-model="resultUrl"
              class="input"
              type="url"
              inputmode="url"
              placeholder="https://www.mirea.ru/news/..."
              :aria-invalid="urlInvalid"
            />
          </label>
          <label class="field">
            <span class="field-label">Комментарий автору</span>
            <textarea v-model="comment" class="textarea rq-comment" rows="3" maxlength="4000"
              :required="request.type === 'appeal' && ['done', 'cancelled'].includes(nextStatus)"
              :placeholder="request.type === 'appeal' ? 'Ответ студенту' : 'Необязательно'" />
          </label>
          <p class="rq-hint">{{ decisionHint }}</p>
          <div v-if="decisionError" class="rq-notice rq-notice-danger" role="alert">
            <Icon name="alert" :size="16" /> <span>{{ decisionError }}</span>
          </div>
          <button type="submit" class="btn btn-primary" :disabled="saving || unchanged">
            {{ saving ? 'Сохраняем…' : 'Сохранить' }}
          </button>
        </form>

        <section class="rq-card">
          <h2 class="rq-card-title">История</h2>
          <ol class="rq-history">
            <li v-for="item in [...request.history].reverse()" :key="item.id">
              <div class="rq-history-head">
                <RequestStatusTag :status="item.to_status" :title="item.from_status ? item.to_status_title : 'Подана'" />
                <span class="rq-muted">{{ formatDateTime(item.created_at) }}</span>
              </div>
              <div v-if="item.actor_name" class="rq-history-actor">{{ item.actor_name }}</div>
              <div v-if="item.comment" class="rq-history-comment">{{ item.comment }}</div>
            </li>
          </ol>
        </section>
      </aside>
    </div>

    <div
      v-if="viewed"
      ref="viewerEl"
      class="rq-viewer"
      role="dialog"
      aria-modal="true"
      :aria-label="viewed.file_name"
      tabindex="-1"
      @click.self="viewer = null"
      @keydown="onViewerKey"
    >
      <button type="button" class="rq-viewer-close" aria-label="Закрыть" @click="viewer = null">
        <Icon name="x" :size="20" />
      </button>
      <button v-if="images.length > 1" type="button" class="rq-viewer-nav rq-viewer-prev" aria-label="Предыдущее фото" @click="step(-1)">
        <Icon name="arrow-left" :size="20" />
      </button>
      <img :src="viewed.url" :alt="viewed.file_name" />
      <button v-if="images.length > 1" type="button" class="rq-viewer-nav rq-viewer-next" aria-label="Следующее фото" @click="step(1)">
        <Icon name="arrow-right" :size="20" />
      </button>
    </div>
  </div>
</template>
