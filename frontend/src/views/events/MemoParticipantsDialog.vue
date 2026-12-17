<script setup lang="ts">
// Окно участников из служебной записки.
//
// Нейросеть выписала таблицу участников, справочник людей предложил профили.
// Человек сверяет со сканом: правит ФИО и группу, выбирает профиль из
// кандидатов, убирает лишние строки, дописывает пропущенных. «Сохранить
// список» обновляет вклад этой СЗ, сохраняя остальных участников; поправленные строки
// сопоставляются заново на сервере.
import { computed, ref, watch } from 'vue'
import type {
  DraftReportingPreview,
  ScanPreview,
  MatchStatus,
  MemoParticipantRow,
  ParticipantCandidate,
  Recognition,
  RecognizedParticipant,
} from '@/api/events'
import Icon from '@/components/Icon.vue'
import DatePicker from '@/components/ui/DatePicker.vue'
import SelectMenu from '@/components/ui/SelectMenu.vue'
import { plural } from './eventFormat'

interface EditableRow {
  memo_subdivision_id?: number | null
  memo_department?: string
  key: number
  full_name: string
  group_title: string
  profile_id: number | null
  study_group_id: number | null
  match_status: MatchStatus | ''
  candidates: ParticipantCandidate[]
  /** Как в записке — для подсказки, если профиль подставил другое написание. */
  source: string
}

const props = defineProps<{
  open: boolean
  loading: boolean
  saving: boolean
  readOnly?: boolean
  fileName: string
  documentId: number
  recognition: Recognition | null
  scanPreview?: ScanPreview | null
  draftPreview?: DraftReportingPreview | null
  draftLoading?: boolean
  draftError?: string
  departments: Array<{ id: number; name: string; short_name: string }>
  selectedDepartments: number[]
  /** Участники других СЗ и ручного ввода сохраняются. */
  replaces: number
  /** Мероприятие уже отмечено проведённым — дату из записки не предлагаем. */
  held: boolean
}>()

const emit = defineEmits<{
  close: []
  /** Строки и кандидаты для тех, кого не сопоставили, — по номеру сохранённой строки. */
  save: [
    rows: MemoParticipantRow[],
    candidates: Record<string, ParticipantCandidate[]>,
    heldOn: string | null,
    subdivisionIds: number[],
  ]
  recognize: []
  saveDraft: []
}>()

const rows = ref<EditableRow[]>([])
const source = ref<'scan' | 'draft'>('scan')
const scan = computed(() => props.scanPreview ?? props.recognition?.scan_preview)
const scanRows = computed<RecognizedParticipant[]>(() => {
  if (!['draft', 'manual'].includes(props.recognition?.participants_source ?? '') && props.recognition?.participants?.length) return props.recognition.participants
  return (scan.value?.participants ?? []).map((row, index) => ({ ...row, row_number: index + 1, profile_id: null, study_group_id: null, match_status: 'not_found' as const, candidates: [], source_name: row.full_name, source_group: row.group_title }))
})
const draftAvailable = computed(() => !!props.draftPreview?.rows?.length)
watch(() => [props.documentId, props.open], () => { source.value = 'scan' })

// Дата проведения из записки. Мероприятие ещё не проведено в IRIS — после
// сохранения оно станет проведённым этой датой.
const heldOn = ref('')
const departmentIds = ref<number[]>([])
let nextKey = 1
let initializedDocument: number | null = null
let initialForm = ''
function formSnapshot() {
  return JSON.stringify({ rows: rows.value, heldOn: heldOn.value, departments: departmentIds.value })
}

watch(
  () => [props.open, props.loading, props.recognition, props.documentId, props.scanPreview] as const,
  ([open, loading]) => {
    if (!open) { initializedDocument = null; return }
    if (loading) return
    if (initializedDocument === props.documentId && formSnapshot() !== initialForm) return
    heldOn.value = scan.value?.held_on ?? (['draft', 'manual'].includes(props.recognition?.participants_source ?? '') ? '' : props.recognition?.held_on ?? '')
    departmentIds.value = props.selectedDepartments.filter(id => props.departments.some(d => d.id === id))
    if (!departmentIds.value.length && props.departments.length === 1) departmentIds.value = [props.departments[0].id]
    rows.value = scanRows.value.map((row) => ({
      key: nextKey++,
      memo_subdivision_id: row.memo_subdivision_id,
      memo_department: row.memo_department,
      full_name: row.full_name,
      group_title: row.group_title,
      profile_id: row.profile_id,
      study_group_id: row.study_group_id,
      match_status: row.match_status,
      candidates: row.candidates ?? [],
      source: [row.source_name, row.source_group].filter(Boolean).join(', '),
    }))
    initializedDocument = props.documentId
    initialForm = formSnapshot()
  },
  { immediate: true },
)

const reviewReasons = computed(() => props.recognition?.auto_apply?.reasons ?? [])
const pendingOrder = computed(() => props.recognition?.auto_apply?.status === 'pending_order')
const filled = computed(() => rows.value.filter((row) => row.full_name.trim()))
const resolved = computed(() => filled.value.filter((row) => row.profile_id !== null).length)

/** Правка ФИО или группы снимает сопоставление: сервер найдёт человека заново. */
function edited(row: EditableRow) {
  row.profile_id = null
  row.study_group_id = null
  row.match_status = ''
}

function pick(row: EditableRow, value: string) {
  const candidate = row.candidates.find((item) => String(item.profile_id) === value)
  if (!candidate) return
  row.profile_id = candidate.profile_id
  row.study_group_id = candidate.study_group_id
  row.full_name = candidate.full_name
  row.group_title = candidate.study_group_title
  row.match_status = 'manual'
}

function addRow() {
  rows.value.push({
    key: nextKey++,
    full_name: '',
    group_title: '',
    profile_id: null,
    study_group_id: null,
    match_status: '',
    candidates: [],
    source: '',
  })
}

function removeRow(key: number) {
  rows.value = rows.value.filter((row) => row.key !== key)
}

function statusOf(row: EditableRow): { text: string; tone: string } {
  if (row.profile_id !== null) {
    return row.match_status === 'matched'
      ? { text: 'найден', tone: 'badge-pass' }
      : { text: 'выбран', tone: 'badge-pass' }
  }
  if (row.match_status === 'ambiguous') return { text: 'Несопоставлен', tone: 'badge-scheduled ev-match-unresolved' }
  if (row.match_status === '') return { text: 'сопоставим при сохранении', tone: 'badge-scheduled' }
  return { text: 'Несопоставлен', tone: 'badge-scheduled ev-match-unresolved' }
}

function submit() {
  if (props.saving || props.readOnly) return
  if (source.value === 'draft') { if (draftAvailable.value && !props.draftLoading) emit('saveDraft'); return }
  const candidates: Record<string, ParticipantCandidate[]> = {}
  filled.value.forEach((row, index) => {
    if (row.profile_id === null && row.candidates.length) candidates[String(index + 1)] = row.candidates
  })
  emit(
    'save',
    filled.value.map((row) => ({
      memo_subdivision_id: row.memo_subdivision_id,
      memo_department: row.memo_department,
      full_name: row.full_name.trim(),
      group_title: row.group_title.trim(),
      profile_id: row.profile_id,
      study_group_id: row.study_group_id,
      match_status: row.match_status,
    })),
    candidates,
    props.held ? null : heldOn.value || null,
    departmentIds.value,
  )
}
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="modal-overlay" @click.self="!loading && emit('close')">
      <section class="modal-panel modal-panel-lg" role="dialog" aria-modal="true" aria-label="Участники из служебной записки">
        <h3 class="modal-title">Уточнить участников</h3>
        <p class="dialog-file">{{ fileName }}</p>
        <p v-if="recognition?.participants_source === 'manual'" class="note">Список в карточке подтверждён вручную; он не является результатом чтения скана.</p>
        <p v-if="readOnly" class="note">Мероприятие принято. Здесь можно просмотреть сведения; подтверждённые данные не изменяются.</p>
        <p v-if="!loading && pendingOrder" class="note note-warning">СЗ сохранена. После распознавания распоряжения или приказа участники добавятся автоматически; сохранять список вручную не требуется.</p>
        <p v-if="!loading && reviewReasons.length" class="note note-warning">{{ reviewReasons.join(' ') }}</p>

        <div v-if="loading" class="recognizing" role="status">
          <span class="spinner" aria-hidden="true" />
          <div>
            <strong>ИИ читает документ…</strong>
            <p>Читаем все страницы и сопоставляем участников с базой. Однозначные сведения сохраняются автоматически.</p>
          </div>
        </div>

        <form v-else @submit.prevent="submit">
          <fieldset class="memo-departments">
            <legend>Источник списка участников</legend>
            <label class="memo-department-choice"><input v-model="source" type="radio" value="scan" :disabled="saving || readOnly" /> Из загруженного документа (приоритетный источник)</label>
            <label class="memo-department-choice"><input v-model="source" type="radio" value="draft" :disabled="saving || !draftAvailable" /> Из сохранённого проекта СЗ</label>
            <p v-if="draftLoading" class="table-note" role="status">Проверяем сохранённый проект…</p>
            <p v-else-if="draftError" class="table-note">{{ draftError }}</p>
            <p v-else-if="!draftAvailable" class="table-note">Сохранённый список для этого документа недоступен.</p>
          </fieldset>
          <div v-if="scan" class="note">
            <p v-if="scan.event_title">В скане: {{ scan.event_title }}</p>
            <p v-if="scan.held_on_quote || scan.held_on">Дата в скане: {{ scan.held_on_quote || scan.held_on }}</p>
            <p v-if="scan.missing_student_appendix" class="note-warning">В загруженном документе не найдено приложение со списком студентов.</p>
            <p v-for="(conflict, index) in scan.identity_conflicts || []" :key="index" class="note-warning">{{ conflict.field === 'held_on' ? 'Дата' : 'Название мероприятия' }}: в скане «{{ conflict.scan_value || conflict.scan }}», в карточке «{{ conflict.card_value || conflict.card }}». Проверьте соответствие документа мероприятию.</p>
          </div>
          <div v-if="source === 'draft'">
            <p class="note">Источник — сохранённый проект СЗ, не распознавание скана. Подтвердите, что загруженный документ относится к этому мероприятию, а список соответствует фактическим участникам.</p>
            <div class="memo-table-wrap"><table class="ev-table memo-table"><thead><tr><th>№</th><th>ФИО</th><th>Группа</th></tr></thead><tbody><tr v-for="(row, index) in draftPreview?.rows || []" :key="index"><td>{{ index + 1 }}</td><td>{{ row.full_name }}</td><td>{{ row.study_group_title }}</td></tr></tbody></table></div>
          </div>
          <div v-else>
          <p v-if="recognition?.error" class="note note-warning">
            {{ recognition.error }}. Добавьте участников вручную или
            <button type="button" class="link-button" :disabled="saving || readOnly" @click="emit('recognize')">распознайте ещё раз</button>.
          </p>
          <p v-else-if="recognition && !recognition.participants?.length" class="note note-warning">
            Таблица участников в записке не найдена. Проверьте скан или добавьте участников вручную.
          </p>
          <p v-else-if="recognition && recognition.matching_available === false" class="note note-warning">
            Справочник людей сейчас не ответил — список сохранится, строки сопоставятся позже вручную.
          </p>
          <p v-else-if="recognition" class="note">
            <Icon name="check" :size="14" />
            Найдено {{ filled.length }} {{ plural(filled.length, 'участник', 'участника', 'участников') }},
            сопоставлено {{ resolved }}. Сверьте со сканом и при необходимости поправьте.
          </p>


          <div v-if="!held" class="held-field">
            <label class="field">
              <span class="field-label">Дата проведения</span>
              <DatePicker :disabled="readOnly || saving" v-model="heldOn" aria-label="Дата проведения" placeholder="Дата из записки" />
            </label>
            <p class="held-hint">
              <template v-if="recognition?.held_on">Взята из записки. </template>
              <template v-else>В записке дата не найдена. </template>
              Мероприятие ещё не проведено в IRIS — после сохранения оно будет отмечено проведённым
              этой датой. Оставьте поле пустым, если дату укажете позже.
            </p>
          </div>

          <div v-if="rows.length" class="memo-table-wrap">
            <table class="ev-table memo-table">
              <thead>
                <tr>
                  <th class="col-num">№</th>
                  <th>ФИО</th>
                  <th class="col-group">Группа</th>
                  <th class="col-status">Профиль</th>
                  <th class="col-action"><span class="sr-only">Удалить</span></th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="(row, index) in rows" :key="row.key">
                  <td class="ev-num col-num">{{ index + 1 }}</td>
                  <td class="col-name">
                    <input
                      :disabled="readOnly || saving"
                      v-model="row.full_name"
                      class="input input-compact"
                      type="text"
                      maxlength="512"
                      :aria-label="`ФИО, строка ${index + 1}`"
                      placeholder="Фамилия Имя Отчество"
                      @input="edited(row)"
                    />
                    <span v-if="row.source && row.source !== [row.full_name, row.group_title].filter(Boolean).join(', ')" class="row-source">
                      в записке: {{ row.source }}
                    </span>
                  </td>
                  <td class="col-group">
                    <input
                      :disabled="readOnly || saving"
                      v-model="row.group_title"
                      class="input input-compact"
                      type="text"
                      maxlength="255"
                      :aria-label="`Группа, строка ${index + 1}`"
                      placeholder="Группа"
                      @input="edited(row)"
                    />
                  </td>
                  <td class="col-status">
                    <SelectMenu
                      v-if="row.candidates.length && row.profile_id === null"
                      model-value=""
                      :options="[{ value: '', label: 'Выберите…' }, ...row.candidates.map((candidate) => ({ value: String(candidate.profile_id), label: `${candidate.full_name}${candidate.study_group_title ? `, ${candidate.study_group_title}` : ''}` }))]"
                      :disabled="readOnly || saving"
                      class="input-compact"
                      :aria-label="`Выбрать профиль, строка ${index + 1}`"
                      @update:model-value="(value) => pick(row, String(value))"
                    />
                    <span v-else :class="statusOf(row).tone">{{ statusOf(row).text }}</span>
                  </td>
                  <td class="col-action">
                    <button
                      type="button"
                      :disabled="readOnly || saving"
                      class="row-remove"
                      :aria-label="`Удалить строку ${index + 1}`"
                      title="Удалить строку"
                      @click="removeRow(row.key)"
                    >
                      <Icon name="trash" :size="15" />
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <button v-if="!readOnly" type="button" class="btn btn-ghost btn-sm add-row" @click="addRow">
            <Icon name="plus" :size="14" /> Добавить участника
          </button>

          <p v-if="replaces" class="replace-hint">
            В мероприятии уже {{ replaces }} {{ plural(replaces, 'участник', 'участника', 'участников') }}. Участники других СЗ и добавленные вручную сохранятся; повторяющиеся студенты учитываются один раз.
          </p>

          </div>
          <div class="action-row dialog-actions">
            <button class="btn btn-secondary" type="button" @click="emit('close')">Позже</button>
            <button v-if="!readOnly" class="btn btn-primary" type="submit" :disabled="saving || (source === 'draft' ? draftLoading || !draftAvailable : !filled.length)">
              {{ saving ? 'Сохранение…' : 'Подтвердить список' }}
            </button>
          </div>
        </form>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.memo-departments { margin: 12px 0; padding: 12px; border: 1px solid var(--border); border-radius: var(--radius-sm); }
.memo-department-choice { display: flex; align-items: center; gap: 8px; margin: 8px 0; }
.dialog-file {
  margin: -0.75rem 0 1rem;
  color: var(--muted);
  font-size: 13px;
  overflow-wrap: anywhere;
}

.recognizing {
  display: flex;
  gap: 14px;
  align-items: flex-start;
  padding: 8px 0 4px;
}

.recognizing p {
  margin: 4px 0 0;
  color: var(--muted);
  font-size: 13px;
}

.spinner {
  flex: none;
  width: 22px;
  height: 22px;
  margin-top: 2px;
  border: 3px solid var(--border);
  border-top-color: var(--accent);
  border-radius: 50%;
  animation: spin 0.9s linear infinite;
}

@keyframes spin {
  to {
    transform: rotate(360deg);
  }
}

@media (prefers-reduced-motion: reduce) {
  .spinner {
    animation-duration: 3s;
  }
}

.note {
  display: flex;
  gap: 6px;
  align-items: flex-start;
  margin: 0 0 14px;
  padding: 8px 10px;
  border-radius: var(--radius-md);
  background: var(--surface-muted);
  font-size: 13px;
}

.note svg {
  flex: none;
  margin-top: 2px;
  color: var(--success);
}

.note-warning {
  display: block;
  border-left: 3px solid var(--warning);
}

.link-button {
  padding: 0;
  border: none;
  background: none;
  color: var(--link-color);
  font: inherit;
  text-decoration: underline;
  cursor: pointer;
}

.memo-table-wrap {
  max-height: min(52vh, 520px);
  overflow: auto;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
}

.memo-table {
  width: 100%;
  min-width: 560px;
}

.memo-table thead th {
  position: sticky;
  top: 0;
  z-index: 1;
  background: var(--surface);
}

.memo-table td {
  vertical-align: top;
}

.col-num {
  width: 36px;
}

.col-group {
  width: 150px;
}

.col-status {
  width: 170px;
}

.col-action {
  width: 52px;
  text-align: right;
}

.input-compact {
  width: 100%;
  min-height: 32px;
  padding: 4px 8px;
  font-size: 13.5px;
}

.row-source {
  display: block;
  margin-top: 2px;
  font-size: 12px;
  color: var(--muted);
}

.row-remove {
  display: inline-flex;
  flex: none;
  min-width: 28px;
  justify-content: center;
  padding: 6px;
  border: none;
  border-radius: var(--radius-sm);
  background: none;
  color: var(--muted);
  cursor: pointer;
}

.row-remove:hover {
  color: var(--danger);
  background: var(--surface-muted);
}

.add-row {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  margin-top: 10px;
}

/* На телефоне таблица на пять колонок не помещается: строка становится
   карточкой — ФИО и удаление сверху, группа и профиль под ними. */
@media (max-width: 640px) {
  .memo-table-wrap {
    max-height: none;
    overflow: visible;
    border: none;
  }

  .memo-table {
    min-width: 0;
  }

  .memo-table,
  .memo-table tbody {
    display: block;
  }

  .memo-table thead {
    display: none;
  }

  .memo-table tr {
    display: grid;
    grid-template-columns: 22px minmax(0, 1fr) auto;
    grid-template-areas:
      'num name del'
      'num group group'
      'num status status';
    gap: 6px 8px;
    padding: 10px;
    margin-bottom: 8px;
    border: 1px solid var(--border);
    border-radius: var(--radius-md);
  }

  .memo-table td {
    display: block;
    width: auto;
    padding: 0;
    border: none;
  }

  .memo-table .col-num {
    grid-area: num;
    padding-top: 8px;
  }

  .memo-table .col-name {
    grid-area: name;
  }

  .memo-table .col-group {
    grid-area: group;
  }

  .memo-table .col-status {
    grid-area: status;
  }

  .memo-table .col-action {
    grid-area: del;
  }
}

.held-field {
  display: grid;
  grid-template-columns: minmax(0, 220px) minmax(0, 1fr);
  gap: 6px 14px;
  align-items: end;
  margin-bottom: 14px;
}

.held-hint {
  margin: 0 0 4px;
  font-size: 12.5px;
  color: var(--muted);
}

@media (max-width: 640px) {
  .held-field {
    grid-template-columns: 1fr;
  }
}

.replace-hint {
  margin: 12px 0 0;
  font-size: 12.5px;
  color: var(--muted);
}

.dialog-actions {
  margin-top: 18px;
}
</style>
