<script setup lang="ts">
import Icon from "@/components/Icon.vue"
import { SURVEY_MAX_POINTS } from "@/utils/broadcastButtons"

// Опрос за баллы «Инициативного студента»: студент, нажавший любую кнопку-ответ
// рассылки, получает установленное число баллов — один раз на рассылку.
const enabled = defineModel<boolean>("enabled", { required: true })
const points = defineModel<string>("points", { required: true })

// `locked` — у автора нет права начислять баллы: опрос, назначенный кем-то другим,
// можно снять, но не включить заново и не поменять число.
const props = defineProps<{ locked?: boolean }>()

function toggle(event: Event) {
  const checked = (event.target as HTMLInputElement).checked
  enabled.value = checked
  if (checked && !points.value.trim()) points.value = "5"
}
</script>

<template>
  <div class="sp" :class="{ 'sp-on': enabled }">
    <label class="switch-field sp-head">
      <span class="switch">
        <input
          type="checkbox"
          role="switch"
          :checked="enabled"
          :disabled="props.locked && !enabled"
          @change="toggle"
        />
        <span class="switch-track"></span>
        <span class="switch-thumb"></span>
      </span>
      <span class="sp-title"><Icon name="award" :size="16" /> Опрос за баллы «Инициативного студента»</span>
    </label>

    <div v-if="enabled" class="sp-body">
      <label class="field sp-points">
        <span class="field-label">Баллов за ответ</span>
        <input
          v-model="points"
          class="input"
          type="number"
          min="1"
          :max="SURVEY_MAX_POINTS"
          step="1"
          inputmode="numeric"
          :disabled="props.locked"
        />
      </label>
      <p class="table-note sp-note">
        Кнопки-ответы — варианты опроса. Студент, выбравший любой из них, получит баллы один раз:
        повторное нажатие или смена ответа ничего не добавят. Сотрудникам баллы не начисляются.
      </p>
    </div>
    <p v-else class="table-note sp-note">
      Включите, чтобы ответ на кнопки этой рассылки приносил студентам баллы.
    </p>
  </div>
</template>

<style scoped>
.sp {
  display: grid;
  gap: 12px;
  margin-top: 16px;
  padding: 14px 16px;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  background: var(--surface-muted);
  transition: border-color 0.15s, background 0.15s;
}
.sp-on {
  border-color: var(--accent);
  background: var(--accent-ghost);
}
.sp-head {
  white-space: normal;
}
.sp-title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-weight: 600;
  color: var(--heading);
}
/* Длинный заголовок на телефоне переносится — иконка при этом не сжимается. */
.sp-title > :first-child {
  flex-shrink: 0;
}
.sp-body {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 12px 18px;
}
.sp-points {
  flex: 0 0 160px;
}
.sp-note {
  flex: 1 1 260px;
  margin: 0;
}
</style>
