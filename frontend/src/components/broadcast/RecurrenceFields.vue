<script lang="ts">
import type { RecurrenceFrequency } from "@/types"
import type { RecurrencePayload } from "@/api/broadcasts"

export const WEEKDAYS: { value: number; label: string }[] = [
  { value: 0, label: "Пн" },
  { value: 1, label: "Вт" },
  { value: 2, label: "Ср" },
  { value: 3, label: "Чт" },
  { value: 4, label: "Пт" },
  { value: 5, label: "Сб" },
  { value: 6, label: "Вс" },
]

/**
 * Проверка расписания: текст ошибки либо "" если всё в порядке.
 *
 * Живёт рядом с полями, чтобы модалка «Расписание» и страница создания шаблона не
 * разошлись в правилах — иначе одна из них однажды примет то, что отвергнет вторая.
 */
export function validateRecurrence(payload: RecurrencePayload): string {
  if (!payload.run_time) return "Укажите время отправки"
  if (payload.frequency === "weekly" && payload.days_of_week.length === 0) {
    return "Выберите хотя бы один день недели"
  }
  return ""
}

export function buildRecurrencePayload(
  frequency: RecurrenceFrequency,
  runTime: string,
  daysOfWeek: number[],
  isActive: boolean,
): RecurrencePayload {
  return {
    frequency,
    run_time: runTime,
    days_of_week: frequency === "weekly" ? [...daysOfWeek].sort((a, b) => a - b) : [],
    is_active: isActive,
  }
}
</script>

<script setup lang="ts">
import SelectMenu, { type SelectOption } from "@/components/ui/SelectMenu.vue"

// Поля расписания повторяющейся рассылки (шаблона): периодичность, дни недели,
// время и признак активности. Используются и модалкой из карточки рассылки, и
// страницей создания шаблона.
const frequency = defineModel<RecurrenceFrequency>("frequency", { required: true })
const runTime = defineModel<string>("runTime", { required: true })
const daysOfWeek = defineModel<number[]>("daysOfWeek", { required: true })
const isActive = defineModel<boolean>("isActive", { required: true })

const frequencyOptions: SelectOption<RecurrenceFrequency>[] = [
  { value: "daily", label: "Ежедневно" },
  { value: "weekly", label: "По дням недели" },
]

function toggleDay(day: number) {
  const idx = daysOfWeek.value.indexOf(day)
  if (idx === -1) daysOfWeek.value = [...daysOfWeek.value, day]
  else daysOfWeek.value = daysOfWeek.value.filter((d) => d !== day)
}
</script>

<template>
  <div class="recurrence-fields">
    <label class="field">
      <span class="field-label">Периодичность</span>
      <SelectMenu v-model="frequency" :options="frequencyOptions" aria-label="Периодичность" />
    </label>

    <div v-if="frequency === 'weekly'" class="field">
      <span class="field-label">Дни недели</span>
      <div class="field-grid">
        <label v-for="d in WEEKDAYS" :key="d.value" class="check-label">
          <input type="checkbox" :checked="daysOfWeek.includes(d.value)" @change="toggleDay(d.value)" />
          <span class="check-mark"></span>
          <span>{{ d.label }}</span>
        </label>
      </div>
    </div>

    <label class="field">
      <span class="field-label">Время отправки (МСК)</span>
      <input class="input" type="time" v-model="runTime" />
    </label>

    <label class="check-label recurrence-active">
      <input type="checkbox" v-model="isActive" />
      <span class="check-mark"></span>
      <span>Активно в расписании</span>
    </label>
  </div>
</template>

<style scoped>
.recurrence-fields {
  display: grid;
  gap: 12px;
}
.recurrence-active {
  width: fit-content;
}
</style>
