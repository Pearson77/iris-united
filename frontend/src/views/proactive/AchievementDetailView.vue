<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import {
  getAchievement,
  reviewAchievement,
  withdrawAchievement,
  type AchievementDetail,
} from '@/api/proactive'
import { HttpError } from '@/api/errors'
import { useToast } from '@/composables/useToast'
import { useConfirm } from '@/composables/useConfirm'
import PageHeader from '@/components/ui/PageHeader.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import { ACHIEVEMENT_BADGES, formatDate, formatDateTime, formatSize, pointsText } from './proactiveFormat'
import '../requests/requests.css'
import './proactive.css'

const route = useRoute()
const toast = useToast()
const { confirm } = useConfirm()

const item = ref<AchievementDetail | null>(null)
const loading = ref(true)
const error = ref('')

const points = ref('')
const comment = ref('')
const saving = ref(false)
const decisionError = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    item.value = await getAchievement(String(route.params.id))
    resetDecision()
  } catch (err) {
    error.value = err instanceof HttpError ? err.message : 'Не удалось загрузить достижение'
  } finally {
    loading.value = false
  }
}

function resetDecision() {
  const current = item.value
  points.value = String(current?.awarded_points ?? current?.suggested_points ?? '')
  comment.value = current?.review_comment ?? ''
  decisionError.value = ''
}

watch(() => route.params.id, (id) => { if (id) void load() }, { immediate: true })

const pageTitle = computed(() => item.value?.title ?? 'Достижение')

async function decide(decision: 'approve' | 'reject') {
  const current = item.value
  if (!current || saving.value) return
  decisionError.value = ''
  const value = Number(points.value)
  if (decision === 'approve' && (!String(points.value).trim() || !Number.isFinite(value) || value < 0)) {
    decisionError.value = 'Укажите, сколько баллов начислить'
    return
  }
  if (decision === 'reject' && !comment.value.trim()) {
    decisionError.value = 'Напишите, почему отклонено — студент увидит причину'
    return
  }
  saving.value = true
  try {
    item.value = await reviewAchievement(current.id, {
      decision,
      points: decision === 'approve' ? value : null,
      comment: comment.value.trim(),
    })
    resetDecision()
    toast.success(decision === 'approve' ? `Засчитано: ${pointsText(value)}` : 'Достижение отклонено')
  } catch (err) {
    decisionError.value = err instanceof HttpError ? err.message : 'Не удалось сохранить решение'
  } finally {
    saving.value = false
  }
}

async function withdraw() {
  const current = item.value
  if (!current) return
  const ok = await confirm({
    title: 'Отозвать достижение?',
    message: 'Проверять его не будут. Подать заново можно в любой момент.',
    confirmLabel: 'Отозвать',
  })
  if (!ok) return
  try {
    item.value = await withdrawAchievement(current.id)
    toast.success('Достижение отозвано')
  } catch (err) {
    toast.error(err instanceof HttpError ? err.message : 'Не удалось отозвать')
  }
}
</script>

<template>
  <div class="page">
    <PageHeader :title="pageTitle">
      <template v-if="item" #title-tag>
        <span :class="ACHIEVEMENT_BADGES[item.status]">{{ item.status_title }}</span>
      </template>
      <template v-if="item?.can_withdraw" #actions>
        <button type="button" class="btn btn-secondary" @click="withdraw">Отозвать</button>
      </template>
    </PageHeader>

    <ErrorBanner v-if="error" :message="error" @retry="load" />
    <div v-if="loading && !item" class="rq-card rq-muted">Загружаем…</div>

    <div v-else-if="item" class="rq-layout">
      <div class="rq-main">
        <section class="rq-card">
          <dl class="rq-facts">
            <dt>Студент</dt>
            <dd>{{ item.full_name }}<template v-if="item.study_group_title">, {{ item.study_group_title }}</template></dd>
            <dt>Вид</dt>
            <dd>{{ item.category_title || 'Другое' }}</dd>
            <template v-if="item.subtype_title">
              <dt>Тип достижения</dt>
              <dd>{{ item.subtype_title }}</dd>
            </template>
            <template v-if="item.can_review && item.scoring_mode === 'fixed'">
              <dt>Баллы</dt>
              <dd>{{ pointsText(item.calculated_points ?? 0) }}</dd>
            </template>
            <template v-if="item.scoring_mode === 'manual'">
              <dt>Оценка</dt>
              <dd>На усмотрение проверяющего</dd>
            </template>
            <template v-if="item.level_code">
              <dt>Уровень</dt>
              <dd>{{ item.level_title }}<template v-if="item.can_review"> ×{{ item.level_coefficient }}</template></dd>
              <dt>Вовлечённость</dt>
              <dd>{{ item.involvement_title }}<template v-if="item.can_review"> ×{{ item.involvement_coefficient }}</template></dd>
              <template v-if="item.can_review">
                <dt>Расчёт баллов</dt>
                <dd>{{ item.base_points }} × {{ item.level_coefficient }} × {{ item.involvement_coefficient }} = {{ item.calculated_points }}</dd>
              </template>
            </template>
            <dt>Дата</dt>
            <dd>{{ formatDate(item.activity_date) }}</dd>
            <dt>Подано</dt>
            <dd>{{ formatDateTime(item.created_at) }}</dd>
          </dl>
          <div v-if="item.description" class="rq-value-block">
            <span class="rq-field-label">Подробности</span>
            <div class="rq-text rq-text-long">{{ item.description }}</div>
          </div>
        </section>

        <section class="rq-card">
          <h2 class="rq-card-title">Подтверждение</h2>
          <ul class="pa-files">
            <li v-for="file in item.attachments" :key="file.id">
              <Icon :name="file.content_type === 'application/pdf' ? 'file' : 'image'" :size="16" />
              <a :href="file.url" target="_blank" rel="noopener" class="rq-link">{{ file.file_name }}</a>
              <span class="pa-muted pa-small">{{ formatSize(file.size_bytes) }}</span>
            </li>
          </ul>
        </section>
      </div>

      <div class="rq-side">
        <section class="rq-card pa-stack">
          <h2 class="rq-card-title">Решение</h2>
          <template v-if="item.status === 'approved'">
            <div class="pa-metric pa-metric-accent">
              <span>Начислено</span>
              <strong>{{ item.awarded_points }}</strong>
            </div>
          </template>
          <p v-else-if="item.status === 'pending'" class="rq-hint">Достижение ждёт проверки.</p>
          <p v-if="item.reviewer_name" class="rq-hint">
            {{ item.reviewer_name }}, {{ formatDateTime(item.reviewed_at) }}
          </p>
          <p v-if="item.review_comment" class="rq-text">{{ item.review_comment }}</p>
        </section>

        <form v-if="item.can_review && item.status !== 'withdrawn'" class="rq-card rq-decision" @submit.prevent>
          <h2 class="rq-card-title">{{ item.status === 'pending' ? 'Проверка' : 'Пересмотреть решение' }}</h2>
          <label class="field">
            <span class="field-label">Баллы</span>
            <input v-model="points" class="input rq-number" type="number" min="0" max="9999999999.99" step="0.01" inputmode="decimal" />
            <span v-if="item.suggested_points" class="rq-counter">По выбранным критериям — {{ pointsText(item.suggested_points) }}</span>
          </label>
          <label class="field">
            <span class="field-label">Комментарий студенту</span>
            <textarea v-model="comment" class="textarea rq-comment" rows="3" maxlength="4000" placeholder="Обязательно при отклонении" />
          </label>
          <div v-if="decisionError" class="rq-notice rq-notice-danger" role="alert">
            <Icon name="alert" :size="16" /> <span>{{ decisionError }}</span>
          </div>
          <div class="action-row">
            <button type="button" class="btn btn-primary" :disabled="saving" @click="decide('approve')">Засчитать</button>
            <button type="button" class="btn btn-secondary" :disabled="saving" @click="decide('reject')">Отклонить</button>
          </div>
          <p class="rq-hint">Студент получит сообщение с решением в MAX или Telegram.</p>
        </form>
      </div>
    </div>
  </div>
</template>
