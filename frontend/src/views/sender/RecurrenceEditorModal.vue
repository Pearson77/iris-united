<script setup lang="ts">
import { ref, watch } from "vue"
import ErrorBanner from "@/components/ErrorBanner.vue"
import RecurrenceFields, {
  buildRecurrencePayload,
  validateRecurrence,
} from "@/components/broadcast/RecurrenceFields.vue"
import type { BroadcastRecurrence, RecurrenceFrequency } from "@/types"
import type { RecurrencePayload } from "@/api/broadcasts"

const props = defineProps<{
  open: boolean
  title: string
  initial?: BroadcastRecurrence | null
  onSave: (payload: RecurrencePayload) => Promise<void>
}>()

const emit = defineEmits<{ (e: "close"): void }>()

const frequency = ref<RecurrenceFrequency>("daily")
const runTime = ref("11:00")
const daysOfWeek = ref<number[]>([])
const isActive = ref(true)
const submitting = ref(false)
const formError = ref("")

watch(
  () => props.open,
  (open) => {
    if (!open) return
    formError.value = ""
    submitting.value = false
    if (props.initial) {
      frequency.value = props.initial.frequency
      runTime.value = props.initial.run_time
      daysOfWeek.value = [...(props.initial.days_of_week ?? [])]
      isActive.value = props.initial.is_active
    } else {
      frequency.value = "daily"
      runTime.value = "11:00"
      daysOfWeek.value = []
      isActive.value = true
    }
  },
  { immediate: true },
)

async function submit() {
  const payload = buildRecurrencePayload(frequency.value, runTime.value, daysOfWeek.value, isActive.value)
  formError.value = validateRecurrence(payload)
  if (formError.value) return
  submitting.value = true
  try {
    await props.onSave(payload)
    emit("close")
  } catch (e) {
    formError.value = e instanceof Error ? e.message : "Не удалось сохранить расписание"
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <Teleport to="body">
    <div v-if="open" class="modal-overlay" @click.self="emit('close')">
      <section class="modal-panel" role="dialog" aria-modal="true" aria-label="Расписание рассылки">
        <div class="section-header">
          <h3 class="modal-title">{{ initial ? "Изменить расписание" : "Добавить в расписание" }}</h3>
          <button class="btn btn-ghost" type="button" @click="emit('close')">Закрыть</button>
        </div>

        <p v-if="title" class="table-note" style="margin-top: 4px">Рассылка: {{ title }}</p>

        <ErrorBanner v-if="formError" :message="formError" @retry="submit" />

        <RecurrenceFields
          v-model:frequency="frequency"
          v-model:run-time="runTime"
          v-model:days-of-week="daysOfWeek"
          v-model:is-active="isActive"
        />

        <div class="action-row" style="margin-top: 18px">
          <button class="btn btn-primary" type="button" @click="submit" :disabled="submitting">
            {{ submitting ? "Сохранение..." : initial ? "Сохранить" : "Добавить" }}
          </button>
          <button class="btn btn-ghost" type="button" @click="emit('close')">Отмена</button>
        </div>
      </section>
    </div>
  </Teleport>
</template>
