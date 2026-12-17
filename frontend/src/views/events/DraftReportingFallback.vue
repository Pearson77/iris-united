<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { getDraftReportingPreview, confirmDraftReporting, type DraftReportingPreview } from '@/api/events'
import { HttpError } from '@/api/errors'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
const props = defineProps<{ eventId: number; documents: Array<{ id: number; kind: string; file_id: number | null; file_name: string }> }>()
const emit = defineEmits<{ saved: [] }>()
const available = computed(() => props.documents.filter(doc => ['memo', 'other'].includes(doc.kind) && doc.file_id))
const documentId = ref(0), snapshot = ref<DraftReportingPreview | null>(null), loading = ref(false), saving = ref(false), error = ref('')
const supports = ref(false), actual = ref(false), role = ref('other_report')
const documentOptions = computed<SelectOption<number>[]>(() => [{ value: 0, label: 'Выберите отчётный PDF' }, ...available.value.map(doc => ({ value: doc.id, label: doc.file_name }))])
const ROLE_OPTIONS: SelectOption<string>[] = [
  { value: 'other_report', label: 'Другой отчётный документ' }, { value: 'program', label: 'Программа' }, { value: 'theses', label: 'Тезисы' },
  { value: 'signed_memo', label: 'Служебная записка' }, { value: 'participant_appendix', label: 'Приложение со списком участников' }, { value: 'report', label: 'Отчёт' },
]
let generation = 0
watch(documentId, () => { generation++; snapshot.value = null; supports.value = false; actual.value = false }, { flush: 'sync' })
watch(() => props.eventId, () => { generation++; snapshot.value = null; documentId.value = 0; error.value = '' })
async function preview() {
  if (!documentId.value || loading.value) return
  const current = ++generation, id = props.eventId
  loading.value = true; error.value = ''; snapshot.value = null; supports.value = false; actual.value = false
  try { const result = await getDraftReportingPreview(id, documentId.value); if (current === generation && id === props.eventId) snapshot.value = result }
  catch (cause) { if (current === generation) error.value = cause instanceof HttpError ? cause.message : 'Не удалось проверить проект и документ' }
  finally { loading.value = false }
}
async function save() {
  const value = snapshot.value
  if (!value || !supports.value || !actual.value || saving.value) return
  const current = generation, id = props.eventId
  saving.value = true; error.value = ''
  try {
    await confirmDraftReporting(id, value.document_id, { expected_selection_version: value.expected_selection_version, expected_draft_fingerprint: value.expected_draft_fingerprint, expected_document_sha256: value.expected_document_sha256, coverage_subdivision_ids: value.coverage_subdivision_ids, evidence_role: role.value, confirm_document_supports_event: true, confirm_roster_is_actual: true })
    if (current === generation && id === props.eventId) { snapshot.value = null; emit('saved') }
  } catch (cause) { if (current === generation) error.value = cause instanceof HttpError ? cause.message : 'Не удалось подтвердить список. Сохранённый проект не изменён.' }
  finally { saving.value = false }
}
</script>
<template>
  <section v-if="available.length" class="draft-reporting-fallback">
    <h3>Подтвердить участие по сохранённому проекту</h3>
    <p>Если ИИ не смог полностью прочитать программу, тезисы или другой отчётный PDF, проверьте список проекта и подтвердите участие вручную. В системе будет указан ручной способ подтверждения.</p>
    <SelectMenu v-model="documentId" :options="documentOptions" aria-label="Отчётный PDF" :disabled="loading || saving" />
    <button class="btn btn-secondary" :disabled="!documentId || loading || saving" @click="preview">{{ loading ? 'Проверка…' : 'Проверить список и документ' }}</button>
    <p v-if="error" role="alert">{{ error }}</p>
    <div v-if="snapshot">
      <p>Проверьте всех {{ snapshot.participants }} участников. Будет сохранён именно этот фактический список.</p>
      <div class="ev-table-wrap"><table class="ev-table"><thead><tr><th>ФИО</th><th>Группа</th><th>Исходные данные проекта</th></tr></thead><tbody><tr v-for="(row,index) in snapshot.rows" :key="index"><td>{{ row.full_name }}</td><td>{{ row.study_group_title || 'Не указана' }}</td><td>{{ row.original_full_name }} · {{ row.original_group_title || 'Не указана' }}</td></tr></tbody></table></div>
      <div class="field"><span>Вид отчётного документа</span><SelectMenu v-model="role" :options="ROLE_OPTIONS" aria-label="Вид отчётного документа" :disabled="saving" /></div>
      <label class="check-inline"><input v-model="supports" type="checkbox" :disabled="saving"> Документ подтверждает мероприятие для всех кафедр этого проекта.</label>
      <label class="check-inline"><input v-model="actual" type="checkbox" :disabled="saving"> Все перечисленные студенты действительно участвовали; я проверил(а) список.</label>
      <button class="btn btn-primary" :disabled="!supports || !actual || saving" @click="save">{{ saving ? 'Подтверждение…' : 'Подтвердить документ и фактическое участие' }}</button>
    </div>
  </section>
</template>
<style scoped>
.draft-reporting-fallback { display: grid; gap: 12px; margin: 16px 0; }
.draft-reporting-fallback > div { display: grid; gap: 12px; }
.draft-reporting-fallback .check-inline { align-items: flex-start; }
.draft-reporting-fallback .check-inline input { margin-top: 2px; }
</style>
