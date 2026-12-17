<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { EventParticipant, ReportingEvidenceConfirmation, ReportingEvidenceSnapshot } from '@/api/events'

const props = defineProps<{
  open: boolean
  loading: boolean
  saving: boolean
  fileName: string
  documentId: number
  documentKind: string
  snapshot: ReportingEvidenceSnapshot | null
  participants?: EventParticipant[]
  departments: Array<{ id: number; name: string; short_name: string }>
}>()
const emit = defineEmits<{ close: []; save: [body: ReportingEvidenceConfirmation] }>()
const departments = ref<number[]>([])
const note = ref('')
watch(() => [props.open, props.documentId, props.snapshot] as const, ([open]) => {
  if (!open) return
  departments.value = [...(props.snapshot?.coverage_subdivision_ids ?? props.snapshot?.subdivision_ids ?? [])]
  note.value = ''
})
const valid = computed(() => Boolean(props.snapshot && departments.value.length))
function submit() {
  if (!valid.value || props.saving || props.loading) return
  emit('save', { evidence_role: props.snapshot?.evidence_role, coverage_subdivision_ids: [...new Set(departments.value)].sort((a, b) => a - b),
    confirm_document_supports_event: true, confirm_roster_is_actual: true, note: note.value.trim() })
}
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="modal-overlay" @click.self="!saving && emit('close')">
      <section class="modal-panel modal-panel-sm" role="dialog" aria-modal="true" aria-label="Подтверждение отчётного документа">
        <h3 class="modal-title">Подтвердить отчётный документ</h3>
        <p class="report-file">{{ fileName }}</p>
        <p v-if="loading" role="status">Проверяем документ и актуальный список участников…</p>
        <form v-else-if="snapshot" @submit.prevent="submit">
          <p>В карточке {{ snapshot.participants }} участников, из них {{ snapshot.unresolved }} не сопоставлены с профилями. Подтверждается существующий список; результат распознавания ИИ сохраняется отдельно.</p>
          <p>Нажимая «Подтвердить документ и список», подтверждаю, что PDF относится к этому мероприятию и приведены фактические участники.</p>
          <div class="report-roster"><table class="ev-table"><thead><tr><th>№</th><th>ФИО</th><th>Группа</th></tr></thead><tbody><tr v-for="(participant, index) in participants || []" :key="participant.id"><td>{{ index + 1 }}</td><td>{{ participant.full_name }}</td><td>{{ participant.study_group_title }}</td></tr></tbody></table></div>
          <label class="field"><span class="field-label">Комментарий (необязательно)</span><textarea v-model="note" class="textarea" maxlength="1000" :disabled="saving" /></label>
          <div class="action-row report-actions">
            <button type="button" class="btn btn-secondary" :disabled="saving" @click="emit('close')">Назад</button>
            <button type="submit" class="btn btn-primary" :disabled="!valid || saving">{{ saving ? 'Сохраняем…' : 'Подтвердить документ и список' }}</button>
          </div>
        </form>
        <button v-else type="button" class="btn btn-secondary" @click="emit('close')">Закрыть</button>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.report-roster { max-height: 320px; overflow: auto; }
.report-file { overflow-wrap: anywhere; color: var(--muted); }
.report-hosts { border: 1px solid var(--border); border-radius: 8px; padding: 12px; margin: 14px 0; }
.report-check { display: flex; align-items: flex-start; gap: 8px; margin: 12px 0; }
.report-check input { flex: none; margin-top: 3px; }
.report-actions { justify-content: flex-end; margin-top: 18px; }
</style>
