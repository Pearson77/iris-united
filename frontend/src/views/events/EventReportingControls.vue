<script setup lang="ts">
import { computed, onActivated, onBeforeUnmount, onDeactivated, ref, watch } from 'vue'
import { useAuthStore } from '@/stores/auth'
import { getEventParticipationPoints, saveEventParticipationPoints, saveEventReportingSettings, type EventDetail, type EventParticipationPoints } from '@/api/events'
const props = defineProps<{ eventId: number; canManage: boolean; enabled: boolean; version: number }>()
const emit = defineEmits<{ updated: [event: EventDetail]; busy: [value: boolean] }>()
const auth = useAuthStore()
const enabled = ref(props.enabled), flagBusy = ref(false), pointsBusy = ref(false), loading = ref(false), error = ref(''), notice = ref('')
const points = ref<number | null>(null), state = ref<EventParticipationPoints | null>(null)
let generation = 0, active = true
const permitted = computed(() => props.canManage && auth.canReviewEvents)
const busy = computed(() => flagBusy.value || pointsBusy.value)
watch(busy, value => emit('busy', value), { flush: 'sync' })
const validPoints = computed(() => typeof points.value === 'number' && Number.isInteger(points.value) && points.value >= 0 && points.value <= 1000)
function snapshot() { const id = props.eventId, token = generation, principal = `${auth.userId}:${auth.profileId}`; return () => active && permitted.value && props.eventId === id && generation === token && `${auth.userId}:${auth.profileId}` === principal }
async function loadPoints() {
  if (!active || !permitted.value) return
  const current = snapshot(); loading.value = true
  try { const result = await getEventParticipationPoints(props.eventId); if (current()) { state.value = result; points.value = result.points ?? result.effective_points } }
  catch (cause) { if (current()) error.value = cause instanceof Error ? cause.message : 'Не удалось загрузить бонусы.' }
  finally { if (current()) loading.value = false }
}
async function toggle(value: boolean) {
  if (!permitted.value || busy.value || !active) return
  const current = snapshot(), previous = props.enabled, version = props.version
  enabled.value = value; flagBusy.value = true; error.value = ''; notice.value = ''
  try { const result = await saveEventReportingSettings(props.eventId, value, version); if (current()) { enabled.value = result.curator_reporting_enabled ?? true; emit('updated', result); notice.value = 'Настройка учёта сохранена.' } }
  catch (cause) { if (current()) { enabled.value = previous; error.value = cause instanceof Error ? cause.message : 'Не удалось сохранить настройку.' } }
  finally { if (current()) flagBusy.value = false }
}
async function savePoints() {
  if (!permitted.value || !active || busy.value || loading.value || !state.value || state.value.locked || !validPoints.value) return
  const current = snapshot(); pointsBusy.value = true; error.value = ''; notice.value = ''
  try { const result = await saveEventParticipationPoints(props.eventId, points.value, state.value.version); if (current()) { state.value = result; points.value = result.points ?? result.effective_points; notice.value = 'Бонусы за участие сохранены.' } }
  catch (cause) { if (current()) error.value = cause instanceof Error ? cause.message : 'Не удалось сохранить бонусы.' }
  finally { if (current()) pointsBusy.value = false }
}
watch(() => props.enabled, value => { if (!flagBusy.value) enabled.value = value })
function reset() { generation++; enabled.value = props.enabled; state.value = null; points.value = null; flagBusy.value = pointsBusy.value = loading.value = false; error.value = ''; notice.value = ''; if (active && permitted.value) void loadPoints() }
watch(() => [props.eventId, permitted.value, auth.userId, auth.profileId], reset, { immediate: true, flush: 'sync' })
onDeactivated(() => { active = false; generation++; flagBusy.value = pointsBusy.value = loading.value = false })
onActivated(() => { if (!active) { active = true; reset() } })
onBeforeUnmount(() => { active = false; generation++; emit('busy', false) })
</script>
<template>
  <div v-if="permitted" class="reporting-controls">
    <label class="flag"><input type="checkbox" :checked="enabled" :disabled="busy" @change="toggle(($event.target as HTMLInputElement).checked)" /> Добавлять в отчёты кураторов, групп и ответственных</label>
    <p class="ev-hint">СЗ для кураторов формируются автоматически после приёмки.</p>
    <div class="points"><label>Минимальные бонусы за участие<input v-model.number="points" class="input" type="number" min="0" max="1000" step="1" :disabled="loading || busy || !state || state.locked" /></label><button type="button" class="btn btn-secondary" :disabled="loading || busy || !state || state.locked || !validPoints" @click="savePoints">{{ pointsBusy ? 'Сохранение…' : 'Сохранить бонусы' }}</button></div>
    <p v-if="loading" class="ev-hint" role="status">Загружаем бонусы…</p>
    <p v-if="state?.locked" class="ev-hint">{{ state.lock_reason }}</p>
    <p v-if="error" class="settings-error" role="alert">{{ error }}</p><p v-if="notice" class="ev-hint" role="status">{{ notice }}</p>
  </div>
</template>
<style scoped>.reporting-controls { display: grid; gap: 12px; margin: 16px 0; }.flag { display: flex; align-items: center; gap: 8px; }.points { display: flex; align-items: end; gap: 12px; flex-wrap: wrap; }.points label { display: grid; gap: 6px; }.points input { max-width: 160px; }.settings-error { color: var(--danger); }</style>
