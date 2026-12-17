<script setup lang="ts">
// Окно реквизитов распоряжения или приказа.
//
// Открывается сразу после выбора скана: пока файл грузится и нейросеть читает
// шапку, в окне крутится ожидание, потом подставляются номер и дата. Нейросеть
// применяет однозначные данные сама; ручное сохранение остаётся для исключений.
import { computed, reactive, watch } from 'vue'
import type { OrderType, Recognition } from '@/api/events'
import DatePicker from '@/components/ui/DatePicker.vue'
import Icon from '@/components/Icon.vue'

const props = defineProps<{
  open: boolean
  /** Файл грузится и распознаётся — полей ещё нет. */
  loading: boolean
  saving: boolean
  fileName: string
  documentId: number
  orderType: OrderType
  recognition: Recognition | null
  /** Уже подтверждённые реквизиты — при повторном открытии. */
  number?: string
  date?: string | null
  title?: string
}>()

const emit = defineEmits<{
  close: []
  save: [body: { doc_number: string; doc_date: string; doc_title: string; order_type: OrderType }]
  recognize: []
}>()

const form = reactive({ number: '', date: '', title:'', orderType: 'directive' as OrderType })

// A rerun must not discard unsaved user corrections. A different document
// always gets its own form, including when KeepAlive reuses this dialog.
let initializedDocument: number | null = null
let initialForm = ''
watch(
  () => [props.open, props.loading, props.recognition, props.documentId] as const,
  ([open, loading]) => {
    if (!open) { initializedDocument = null; return }
    if (loading) return
    const same = initializedDocument === props.documentId
    if (same && JSON.stringify(form) !== initialForm) return
    form.number = props.number || props.recognition?.number || ''
    form.date = props.date || props.recognition?.date || ''
    form.title = props.title || props.recognition?.title || ''
    form.orderType = props.orderType
    initializedDocument = props.documentId
    initialForm = JSON.stringify(form)
  },
  { immediate: true },
)
const reviewReasons = computed(() => props.recognition?.auto_apply?.reasons ?? [])

const recognized = computed(() => Boolean(props.recognition && !props.recognition.error))
const nothingFound = computed(
  () => recognized.value && !props.recognition?.number && !props.recognition?.date,
)
/** Нейросеть увидела в шапке другой вид документа, чем выбрал человек. */
const typeHint = computed(() => {
  const seen = (props.recognition?.document_type ?? '').toLowerCase()
  if (seen.startsWith('приказ') && form.orderType !== 'decree') return 'В шапке написано «Приказ».'
  if (seen.startsWith('распоряж') && form.orderType !== 'directive') return 'В шапке написано «Распоряжение».'
  return ''
})
const valid = computed(() => form.number.trim() !== '' && form.date !== '')

function submit() {
  if (!valid.value || props.saving) return
  emit('save', { doc_number: form.number.trim(), doc_date: form.date, doc_title:form.title.trim(), order_type: form.orderType })
}
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="modal-overlay" @click.self="!loading && emit('close')">
      <section class="modal-panel modal-panel-sm" role="dialog" aria-modal="true" aria-label="Номер и дата документа">
        <h3 class="modal-title">Номер и дата</h3>
        <p class="dialog-file">{{ fileName }}</p>

        <div v-if="loading" class="recognizing" role="status">
          <span class="spinner" aria-hidden="true" />
          <div>
            <strong>ИИ читает документ…</strong>
            <p>Сохраняем скан, распознаём номер и дату. Однозначные реквизиты применятся автоматически.</p>
          </div>
        </div>

        <form v-else @submit.prevent="submit">
          <p v-if="reviewReasons.length" class="note note-warning">{{ reviewReasons.join(' ') }}</p>
          <p v-if="recognition?.error" class="note note-warning">
            {{ recognition.error }}. Введите номер и дату вручную или
            <button type="button" class="link-button" :disabled="saving" @click="emit('recognize')">распознайте ещё раз</button>.
          </p>
          <p v-else-if="nothingFound" class="note note-warning">
            Нейросеть не нашла номер и дату в шапке — проверьте скан и заполните вручную.
          </p>
          <p v-else-if="recognized" class="note">
            <Icon name="check" :size="14" /> ИИ распознал данные. Уточните отмеченные сведения и сохраните исправления.
          </p>

          <div class="segment-tabs type-switch" role="radiogroup" aria-label="Вид документа">
            <button
              type="button"
              role="radio"
              class="segment-tab"
              :class="{ 'segment-tab-active': form.orderType === 'directive' }"
              :aria-checked="form.orderType === 'directive'"
              @click="form.orderType = 'directive'"
            >
              Распоряжение
            </button>
            <button
              type="button"
              role="radio"
              class="segment-tab"
              :class="{ 'segment-tab-active': form.orderType === 'decree' }"
              :aria-checked="form.orderType === 'decree'"
              @click="form.orderType = 'decree'"
            >
              Приказ
            </button>
          </div>
          <p v-if="typeHint" class="type-hint">{{ typeHint }}</p>

          <div class="requisites">
            <label class="field">
              <span class="field-label">Номер</span>
              <input
                v-model="form.number"
                class="input"
                type="text"
                maxlength="64"
                autocomplete="off"
                placeholder="Например, 1234-р"
                required
              />
            </label>
            <label class="field">
              <span class="field-label">Дата</span>
              <DatePicker v-model="form.date" aria-label="Дата документа" placeholder="Дата регистрации" />
            </label>
          </div>

          <label class="field">
            <span class="field-label">Наименование распорядительного документа</span>
            <textarea v-model="form.title" class="input" rows="3" maxlength="4096" placeholder="Заглавие распоряжения или приказа для отчёта" />
          </label>
          <div class="action-row dialog-actions">
            <button class="btn btn-secondary" type="button" @click="emit('close')">Позже</button>
            <button class="btn btn-primary" type="submit" :disabled="!valid || saving">
              {{ saving ? 'Сохранение…' : 'Сохранить' }}
            </button>
          </div>
        </form>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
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

.type-switch {
  margin-bottom: 6px;
}

.type-hint {
  margin: 0 0 8px;
  font-size: 12.5px;
  color: var(--warning);
}

.requisites {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 12px;
  margin-top: 8px;
}

@media (max-width: 520px) {
  .requisites {
    grid-template-columns: 1fr;
  }
}

.dialog-actions {
  margin-top: 18px;
}
</style>
