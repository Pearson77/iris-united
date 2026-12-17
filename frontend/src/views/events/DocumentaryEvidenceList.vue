<script setup lang="ts">
import { computed } from 'vue'
import type { EventDocument } from '@/api/events'
import Icon from '@/components/Icon.vue'

const props = defineProps<{ documents: EventDocument[]; canManage?: boolean; canConfirm?: boolean; participantCount?: number; busy?: boolean }>()
const emit = defineEmits<{ retry: [documentId: number]; confirmReport: [documentId: number] }>()
const documents = computed(() => props.documents.filter(document => document.kind === 'other' ||
  (['queued','processing','error'].includes(document.documentary_evidence?.status ?? '') && document.documentary_evidence)))
function canConfirmDocument(document: EventDocument) {
  return props.canConfirm && document.kind === 'other' && document.file_id && document.reporting_evidence?.status !== 'confirmed' &&
    document.recognition_status !== 'pending' &&
    (document.content_type?.split(';')[0]?.trim().toLowerCase() === 'application/pdf' || /\.pdf$/i.test(document.file_name)) &&
    !['queued','processing'].includes(document.documentary_evidence?.status ?? '')
}
function statusTitle(document: EventDocument) {
  return ({ queued:'В очереди распознавания ИИ', processing:'ИИ обрабатывает документ', error:'Не удалось распознать документ',
    confirmed:'Данные сохранены', needs_review:'Требуется проверка' } as Record<string,string>)[document.documentary_evidence?.status ?? ''] ?? 'Требуется проверка'
}
const roleTitles: Record<string, string> = {
  participation_report: 'Отчёт об участии',
  participant_results: 'Итоговый список участников или победителей',
  user_reported_actual_roster: 'Фактический отчёт об участии',
  conference_abstract: 'Тезисы конференции',
  order: 'Распорядительный документ',
  order_appendix: 'Приложение к распорядительному документу',
  program: 'Программа мероприятия',
  invitation: 'Приглашение',
  unknown: 'Документ, требующий проверки',
}
function documentRoles(document: EventDocument) {
  return [...new Set((document.documentary_evidence?.roles ?? []).map(role => roleTitles[role] ?? 'Документ'))].join(' · ') || 'Документ'
}
function sourcePages(pages: number[]) {
  const values = [...new Set(pages.filter(page => Number.isSafeInteger(page) && page > 0))].sort((a, b) => a - b)
  const ranges: string[] = []
  for (let index = 0; index < values.length; index++) {
    const first = values[index]!
    let last = first
    while (values[index + 1] === last + 1) last = values[++index]!
    ranges.push(first === last ? String(first) : `${first}–${last}`)
  }
  return ranges.join(', ')
}
function count(value: number | undefined) {
  return Number.isSafeInteger(value) && value! >= 0 ? String(value) : 'Нет данных'
}
function downloadUrl(document: EventDocument) {
  for (const value of [document.url, document.cloud_url]) {
    if (/^\/api\/events\/events\/[1-9]\d*\/documents\/[1-9]\d*\/content$/.test(value ?? '')) return value
    try {
      const url = new URL(value)
      if (url.protocol === 'https:' && url.hostname === 'cloud.mirea.ru' && !url.username && !url.password && (!url.port || url.port === '443')) return url.href
    } catch { /* Missing file links remain visibly unavailable. */ }
  }
  return ''
}
</script>

<template>
  <li v-if="documents.length" class="doc documentary-evidence">
    <span class="doc-state" aria-hidden="true"><Icon name="file" :size="16" /></span>
    <div class="doc-text">
      <span class="doc-title">Подтверждающие документы</span>
      <div v-for="document in documents" :key="document.id" class="evidence-entry">
        <strong class="evidence-name">{{ document.file_name }}</strong>
        <span class="doc-meta">{{ documentRoles(document) }}</span>
        <span v-if="document.documentary_evidence" :class="document.documentary_evidence?.status === 'confirmed' ? 'doc-meta' : 'requisites-missing'">
          {{ statusTitle(document) }}
        </span>
        <span v-if="sourcePages(document.documentary_evidence?.source_pages ?? [])" class="doc-meta">Страницы исходного документа: {{ sourcePages(document.documentary_evidence?.source_pages ?? []) }}</span>
        <span v-if="document.documentary_evidence" class="doc-meta">Строк участников в источнике: {{ count(document.documentary_evidence?.participants) }} · Не сопоставлены с профилями: {{ count(document.documentary_evidence?.unresolved) }}</span>
        <span v-for="(reason, index) in document.documentary_evidence?.reasons ?? []" :key="index" class="requisites-missing">{{ reason }}</span>
        <a v-if="downloadUrl(document)" class="doc-file" :href="downloadUrl(document)" target="_blank" rel="noopener"><Icon name="download" :size="14" /> Скачать документ</a>
        <span v-else class="doc-meta">Файл временно недоступен</span>
        <span v-if="document.reporting_evidence?.status === 'confirmed'" class="doc-meta">Отчётный документ и список из {{ document.reporting_evidence.participants }} участников подтверждены вручную.</span>
        <span v-else-if="document.reporting_evidence?.status === 'stale'" class="requisites-missing">Данные изменились после ручного подтверждения. Проверьте документ и список повторно.</span>
        <button v-if="canConfirmDocument(document)" class="btn btn-ghost btn-sm" :disabled="busy" @click="emit('confirmReport', document.id)">Подтвердить отчётный документ · {{ participantCount }} участников</button>
        <button v-if="canManage && document.documentary_evidence?.status === 'needs_review'" class="btn btn-ghost btn-sm" :disabled="busy" @click="emit('retry', document.id)">Повторить проверку ИИ</button>
      </div>
    </div>
  </li>
</template>

<style scoped>
.evidence-entry { display: flex; flex-direction: column; gap: 6px; margin-top: 12px; }
.evidence-entry + .evidence-entry { padding-top: 12px; border-top: 1px solid var(--border); }
.evidence-name { overflow-wrap: anywhere; }
.evidence-entry > .btn { align-self: flex-start; }
</style>
