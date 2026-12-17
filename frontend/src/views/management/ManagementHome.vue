<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import { fetchActionLogs, type ActionLogItem } from '@/api/logs'
import { fetchAuditActors, type AuditActor } from '@/api/profiles'
import { actionLabel, actorTypeLabel } from '@/utils/actionLogs'
import { formatDateTime } from '@/utils/datetime'
import PageHeader from '@/components/ui/PageHeader.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import Icon from '@/components/Icon.vue'
import { managementSections, type AccessKey, type NavItem } from '@/config/navigation'

// Главная админ-панели: последние события аудита (для пользователей с доступом к
// логам) и одна плашка переходов. Полная карта разделов живёт в сайдбаре (на
// телефоне — в ленте подменю), поэтому здесь остаются только четыре пункта,
// которые чаще всего нужны сразу со входа.
const auth = useAuthStore()
const can = (key: AccessKey) => auth[key]
const HOME_LINK_NAMES = ['mgmt-roles', 'mgmt-invites', 'mgmt-registration-requests', 'mgmt-actions']
const menuItems = managementSections.flatMap((section) => section.items)
const links: NavItem[] = HOME_LINK_NAMES
  .map((name) => menuItems.find((item) => item.name === name))
  .filter((item): item is NavItem => item != null && (!item.access || can(item.access)))

const actions = ref<ActionLogItem[]>([])
const actors = ref<AuditActor[]>([])
const actionsLoading = ref(false)
const actionsError = ref('')

async function loadActions() {
  if (!auth.canViewLogs) return
  actionsLoading.value = true
  actionsError.value = ''
  try {
    const [res, actorResponse] = await Promise.all([fetchActionLogs({ limit: 8 }), fetchAuditActors()])
    actions.value = res.items
    actors.value = actorResponse.items
  } catch (e) {
    actionsError.value = e instanceof Error ? e.message : 'Не удалось загрузить журнал'
  } finally {
    actionsLoading.value = false
  }
}

function actorName(item: ActionLogItem): string {
  if (item.actor_type === 'system') return 'Система'
  if (item.actor_id != null) {
    const actor = item.service === 'bot'
      ? actors.value.find((candidate) => candidate.max_user_id === item.actor_id)
      : item.service === 'telegram'
        ? actors.value.find((candidate) => candidate.telegram_user_id === item.actor_id)
        : actors.value.find((candidate) => candidate.id === item.actor_id)
    if (actor?.full_name.trim()) return actor.full_name
  }
  return item.actor_name.trim() || actorTypeLabel(item.actor_type)
}

function actorQuery(item: ActionLogItem): string {
  if (item.actor_type === 'system') return 'system'
  if (item.actor_id != null) return `event:${item.actor_type}:${item.actor_id}`
  return item.actor_name.trim() ? `name:${item.actor_name.trim()}` : ''
}

onMounted(loadActions)
</script>

<template>
  <div class="page stack">
    <PageHeader title="Администрирование" description="Управление структурой, доступом, интеграциями и диагностикой." />

    <section v-if="auth.canViewLogs" class="overview-block recent-panel">
      <header class="section-head">
        <h2 class="section-title">Последние события аудита</h2>
        <RouterLink to="/management/audit/actions" class="btn btn-ghost btn-sm">Весь журнал</RouterLink>
      </header>
      <Skeleton v-if="actionsLoading" variant="table" :rows="5" />
      <p v-else-if="actionsError" class="muted">{{ actionsError }}</p>
      <p v-else-if="!actions.length" class="muted">Событий пока нет.</p>
      <ul v-else class="recent-list">
        <li v-for="item in actions" :key="item.id" class="recent-item">
          <span class="recent-time">{{ formatDateTime(item.created_at, { seconds: true }) }}</span>
          <RouterLink
            :to="{ path: '/management/audit/actions', query: { user: actorQuery(item) } }"
            class="table-link recent-actor-name"
          >{{ actorName(item) }}</RouterLink>
          <RouterLink
            :to="{ path: '/management/audit/actions', query: { action: item.action } }"
            class="table-link recent-action"
          >{{ actionLabel(item.action) }}</RouterLink>
          <span class="recent-summary">{{ item.summary }}</span>
        </li>
      </ul>
    </section>

    <nav v-if="links.length" class="management-links" aria-label="Разделы администрирования">
      <RouterLink v-for="item in links" :key="item.to" :to="item.to" class="management-link">
        <Icon :name="item.icon || 'list'" :size="18" class="management-link-icon" />
        <span class="management-link-label">{{ item.label }}</span>
        <Icon name="chevron-right" :size="16" class="management-link-chevron" />
      </RouterLink>
    </nav>
  </div>
</template>

<style scoped>
.page { gap: 18px; }
.overview-block {
  padding: 16px 18px;
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  background: var(--surface);
}
.management-links {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  overflow: hidden;
  background: var(--surface);
}
.management-link {
  min-width: 0;
  min-height: 48px;
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 10px;
  padding: 10px 14px;
  color: var(--heading);
  text-decoration: none;
  border-top: 1px solid var(--border);
  transition: background-color 0.15s, color 0.15s;
}
.management-link:nth-child(-n + 2) { border-top: 0; }
.management-link:nth-child(even) { border-left: 1px solid var(--border); }
.management-link-icon { color: var(--accent); }
.management-link-label { min-width: 0; overflow-wrap: anywhere; }
.management-link-chevron { color: var(--muted); }
@media (hover: hover) {
  .management-link:hover { background: var(--accent-soft); color: var(--accent-text); }
}
.management-link:active { background: var(--accent-soft); }
.recent-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; }
.recent-item {
  display: grid;
  grid-template-columns: auto auto auto 1fr;
  align-items: center;
  gap: 10px;
  padding: 10px 0;
  border-top: 1px solid var(--border);
  font-size: 0.9rem;
}
.recent-item:first-child { border-top: none; }
.recent-time { color: var(--muted); white-space: nowrap; font-variant-numeric: tabular-nums; }
.recent-actor-name { color: var(--heading); white-space: nowrap; }
.recent-action { color: var(--accent); font-weight: 600; white-space: nowrap; }
.recent-summary { color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; }
@media (max-width: 760px) {
  .page { gap: 16px; }
  .overview-block { padding: 14px; }
  .recent-panel .section-head { flex-direction: row; align-items: center; }
  .recent-item { grid-template-columns: minmax(0, 1fr) auto; row-gap: 4px; }
  .recent-time { grid-column: 1; }
  .recent-actor-name { grid-column: 2; max-width: min(48vw, 210px); overflow: hidden; text-overflow: ellipsis; }
  .recent-action { grid-column: 1 / -1; white-space: normal; }
  .recent-summary { grid-column: 1 / -1; white-space: normal; }
  .management-links { grid-template-columns: minmax(0, 1fr); }
  .management-link:nth-child(even) { border-left: 0; }
  .management-link:nth-child(-n + 2) { border-top: 1px solid var(--border); }
  .management-link:first-child { border-top: 0; }
}
</style>
