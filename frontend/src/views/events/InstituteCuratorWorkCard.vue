<script setup lang="ts">
import { onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import { getInstituteCuratorWorkCard, type CuratorWorkCard } from '@/api/instituteCuratorWork'
import PageHeader from '@/components/ui/PageHeader.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
const route = useRoute(), auth = useAuthStore()
const card = ref<CuratorWorkCard | null>(null), loading = ref(false), error = ref('')
let request = 0, active = true, activatedOnce = false
function positive(value: unknown): number | null { return typeof value === 'string' && /^[1-9]\d*$/.test(value) && Number.isSafeInteger(Number(value)) ? Number(value) : null }
async function load() {
  const token = ++request, context = route.fullPath
  card.value = null; error.value = ''; loading.value = false
  if (!active || !auth.canViewCuratorWork) return
  const kind = typeof route.params.kind === 'string' ? route.params.kind : ''
  const id = positive(route.params.id), eventId = positive(route.query.event_id), groupId = positive(route.query.group_id)
  const curatorId = route.query.curator_id === undefined ? null : positive(route.query.curator_id)
  if (!['event', 'group', 'curator', 'department'].includes(kind) || !id || !eventId || !groupId || (route.query.curator_id !== undefined && !curatorId)) { error.value = 'Некорректная ссылка на сведения о кураторской работе.'; return }
  loading.value = true
  try {
    const result = await getInstituteCuratorWorkCard({ kind, id, event_id: eventId, group_id: groupId, curator_id: curatorId })
    if (token === request && active && context === route.fullPath && auth.canViewCuratorWork) card.value = result
  } catch (cause) { if (token === request && active && context === route.fullPath) error.value = cause instanceof Error ? cause.message : 'Не удалось загрузить сведения.' }
  finally { if (token === request && active && context === route.fullPath) loading.value = false }
}
function displayDate(value: string) { const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value); return match ? `${match[3]}.${match[2]}.${match[1]}` : '—' }
function displayFact(value: string, label: string) { return label === 'Дата мероприятия' && /^\d{4}-\d{2}-\d{2}$/.test(value) ? displayDate(value) : value }
onMounted(() => void load())
onActivated(() => { active = true; if (activatedOnce) void load(); activatedOnce = true })
onDeactivated(() => { active = false; request++ })
onBeforeUnmount(() => { active = false; request++ })
watch(() => route.fullPath, () => { if (active && route.name === 'events-curator-work-card') void load() })
watch(() => auth.canViewCuratorWork, () => { if (active) void load() })
</script>
<template>
  <div class="page">
    <RouterLink to="/events/reports/curator-work" class="btn btn-secondary">К кураторской работе института</RouterLink>
    <p v-if="!auth.canViewCuratorWork" class="panel">Нет доступа к сводной кураторской работе института.</p>
    <p v-else-if="loading" class="panel" role="status">Загрузка сведений…</p>
    <ErrorBanner v-else-if="error" :message="error" @retry="load" />
    <template v-else-if="card">
      <PageHeader :title="card.title" :description="card.subtitle" />
      <section class="panel">
        <dl class="curator-facts"><div v-for="(fact, index) in card.facts" :key="index"><dt>{{ fact.label }}</dt><dd>{{ displayFact(fact.value, fact.label) }}</dd></div></dl>
      </section>
      <section class="panel">
        <h2>Связанные мероприятия и учебные группы</h2>
        <p class="table-note">Показано {{ card.related_rows.length }} из {{ card.related_total }}.</p>
        <ul class="curator-related"><li v-for="row in card.related_rows" :key="row.id">
          <span>{{ displayDate(row.date) }} · {{ row.event_type }} · {{ row.level_title }}</span>
          <RouterLink :to="row.event_url" class="table-link">{{ row.title }}</RouterLink>
          <span><RouterLink :to="row.group_url" class="table-link">{{ row.group_title }}</RouterLink> · {{ row.participant_count }} / {{ row.group_total }}</span>
          <RouterLink v-if="row.curator_url" :to="row.curator_url" class="table-link">{{ row.curator_name }}</RouterLink><span v-else>{{ row.curator_name }}</span>
          <RouterLink v-if="row.department_url" :to="row.department_url" class="table-link">{{ row.department_short_name || row.department_name }}</RouterLink><span v-else>{{ row.department_short_name || row.department_name }}</span>
        </li></ul>
      </section>
    </template>
  </div>
</template>
<style scoped>
.curator-facts { display: grid; gap: 12px; }
.curator-facts dt { color: var(--muted); font-size: .875rem; }
.curator-facts dd { margin: 4px 0 0; overflow-wrap: anywhere; }
.curator-related { list-style: none; padding: 0; display: grid; gap: 16px; }
.curator-related li { display: grid; gap: 6px; padding-bottom: 12px; border-bottom: 1px solid var(--border); }
</style>
