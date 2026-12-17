<script setup lang="ts">
import { computed } from "vue"
import Icon from "@/components/Icon.vue"
import DatePicker from "@/components/ui/DatePicker.vue"

export type BroadcastSendModeValue = "now" | "draft" | "schedule"

const mode = defineModel<BroadcastSendModeValue>("mode", { required: true })
const scheduledAt = defineModel<string>("scheduledAt", { required: true })

const props = withDefaults(defineProps<{ allowNow?: boolean }>(), { allowNow: true })

interface Option {
  value: BroadcastSendModeValue
  label: string
  icon: string
}

// «Отправить сейчас» — первый вариант и режим по умолчанию в конструкторе: обычная
// рассылка уходит сразу, а черновик и расписание — частные случаи. Там, где мгновенная
// отправка недоступна (правка существующей рассылки), порядок остальных не меняется.
const options = computed<Option[]>(() => {
  const list: Option[] = []
  if (props.allowNow) {
    list.push({ value: "now", label: "Отправить сейчас", icon: "megaphone" })
  }
  list.push(
    { value: "draft", label: "Черновик", icon: "file" },
    { value: "schedule", label: "Запланировать", icon: "calendar" },
  )
  return list
})
</script>

<template>
  <div class="sm">
    <div class="sm-seg" role="radiogroup" aria-label="Режим отправки">
      <button
        v-for="opt in options"
        :key="opt.value"
        type="button"
        class="sm-opt"
        :class="{ active: mode === opt.value }"
        role="radio"
        :aria-checked="mode === opt.value"
        @click="mode = opt.value"
      >
        <Icon :name="opt.icon" :size="16" />
        <span>{{ opt.label }}</span>
      </button>
    </div>

    <label v-if="mode === 'schedule'" class="sm-when">
      <DatePicker v-model="scheduledAt" include-time aria-label="Дата и время отправки" />
    </label>
    <p v-else-if="mode === 'draft'" class="sm-note">Сохраним черновик — отправите вручную позже.</p>
    <p v-else class="sm-note">Рассылка уйдёт получателям сразу после создания.</p>
  </div>
</template>

<style scoped>
.sm {
  display: grid;
  gap: 12px;
}
.sm-seg {
  display: inline-flex;
  flex-wrap: wrap;
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-md);
  overflow: hidden;
  width: fit-content;
  max-width: 100%;
}
.sm-opt {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 9px 16px;
  font-size: 0.9rem;
  font-weight: 600;
  color: var(--muted);
  background: var(--surface);
  border: none;
  border-left: 1px solid var(--border);
  cursor: pointer;
  transition: background 0.15s ease, color 0.15s ease;
}
.sm-opt:first-child {
  border-left: none;
}
.sm-opt:hover {
  background: var(--surface-muted);
  color: var(--text);
}
.sm-opt.active {
  background: var(--accent-soft);
  color: var(--accent-strong);
}
.sm-when {
  display: grid;
  gap: 6px;
  max-width: 320px;
}
.sm-note {
  margin: 0;
  font-size: 0.82rem;
  color: var(--muted);
}
</style>
