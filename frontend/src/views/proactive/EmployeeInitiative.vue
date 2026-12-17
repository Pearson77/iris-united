<script setup lang="ts">
import { ref, onMounted, watch } from 'vue'
import { listEvents, type EventSummary } from '@/api/events'
import ErrorBanner from '@/components/ErrorBanner.vue'
const props = defineProps<{ profileId: number }>()
const rows = ref<EventSummary[]>([])
const total = ref(0)
const error = ref('')
const loading = ref(false)
async function load(append = false) {
  loading.value = true
  error.value = ''
  try {
    const result = await listEvents({ activity_projection: true, responsible_profile_id: props.profileId, limit: 100, offset: append ? rows.value.length : 0 })
    rows.value = append ? [...rows.value, ...result.items] : result.items
    total.value = result.total
  } catch (e) { error.value = e instanceof Error ? e.message : 'Не удалось загрузить мероприятия' }
  finally { loading.value = false }
}
onMounted(() => load())
watch(() => props.profileId, () => load())
</script>
<template>
  <section>
    <h2>Мероприятия сотрудника</h2>
    <p>Мероприятия, в которых сотрудник указан ответственным: {{ total }}.</p>
    <ErrorBanner v-if="error" :message="error" @retry="load()" />
    <ul v-if="rows.length">
      <li v-for="event in rows" :key="event.id" style="margin: 12px 0">
        <RouterLink :to="`/events/${event.id}`">{{ event.title }}</RouterLink>
        <span> · {{ event.period_text || event.planned_from || 'Дата не указана' }} · {{ event.status_title }}</span>
      </li>
    </ul>
    <p v-else-if="!loading && !error">Мероприятий пока нет.</p>
    <p v-if="loading">Загружаем…</p>
    <button v-if="rows.length < total" class="btn btn-secondary" :disabled="loading" @click="load(true)">Показать ещё</button>
  </section>
</template>
