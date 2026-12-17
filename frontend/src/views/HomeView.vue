<script setup lang="ts">
import { computed, ref } from 'vue'
import { RouterLink } from 'vue-router'
import TrendChart from '@/components/TrendChart.vue'
import Icon from '@/components/Icon.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import { useAuthStore } from '@/stores/auth'
import { useStatsStore } from '@/stores/stats'
import { roleLabel } from '@/utils/roleLabel'
import {
  aggregateByDate,
  sortSnapshotsByDate,
} from '@/utils/stats'
import { fetchBroadcasts } from '@/api/broadcasts'
import { broadcastStatusClass, broadcastStatusLabel } from '@/utils/broadcastStatus'
import { useAutoRefresh } from '@/composables/useAutoRefresh'
import type { BroadcastListItem } from '@/types'

// Персонализированная главная портала. Набор виджетов и быстрых действий
// формируется по разрешениям пользователя; каждый виджет грузится и падает
// независимо, чтобы ошибка одного API не ломала всю страницу. Главная не
// обращается к данным, на которые у пользователя нет прав.
const auth = useAuthStore()
const stats = useStatsStore()

const greeting = computed(() => {
  const h = new Date().getHours()
  if (h < 6) return 'Доброй ночи'
  if (h < 12) return 'Доброе утро'
  if (h < 18) return 'Добрый день'
  return 'Добрый вечер'
})

// --- Быстрые действия (по разрешениям) ---
interface QuickAction {
  to: string
  icon: string
  label: string
  show: boolean
}
const quickActions = computed<QuickAction[]>(() =>
  [
    { to: '/structure/subdivisions', icon: 'building', label: 'Орг. структура', show: auth.canViewStructure },
    { to: '/structure/employees', icon: 'users', label: 'Найти сотрудника', show: auth.canViewEmployees },
    { to: '/admission', icon: 'chart', label: 'Открыть статистику', show: auth.canAccessStats },
    { to: '/me', icon: 'user-shield', label: 'Мой профиль', show: true },
  ].filter((a) => a.show),
)

// --- Виджет статистики ---
const statsLoading = ref(false)
const statsError = ref('')
const statsLoaded = ref(false)
const budgetPoints = computed(() =>
  aggregateByDate(sortSnapshotsByDate(stats.finalRange), 'total_applications'),
)
const budgetSummary = computed(() =>
  budgetPoints.value.length
    ? { value: budgetPoints.value[budgetPoints.value.length - 1].value, delta: null }
    : null,
)

async function loadStats() {
  if (!auth.canAccessStats) return
  statsLoading.value = !statsLoaded.value
  if (!statsLoaded.value) statsError.value = ''
  try {
    await stats.loadFinalPeriod()
    if (stats.error) throw new Error(stats.error)
    statsLoaded.value = true
    statsError.value = ''
  } catch (e) {
    if (!statsLoaded.value) {
      statsError.value = e instanceof Error ? e.message : 'Не удалось загрузить статистику'
    }
  } finally {
    statsLoading.value = false
  }
}

// --- Виджет рассылок ---
const broadcasts = ref<BroadcastListItem[]>([])
const broadcastsLoading = ref(false)
const broadcastsError = ref('')
const broadcastsLoaded = ref(false)

async function loadBroadcasts() {
  if (!auth.canViewBroadcasts) return
  broadcastsLoading.value = !broadcastsLoaded.value
  if (!broadcastsLoaded.value) broadcastsError.value = ''
  try {
    // Только рассылки: личные диалоги на главной не показываем — у них своя вкладка.
    const res = await fetchBroadcasts({ limit: 5, offset: 0, scope: 'mine' })
    broadcasts.value = res.data.items
    broadcastsLoaded.value = true
    broadcastsError.value = ''
  } catch (e) {
    if (!broadcastsLoaded.value) {
      broadcastsError.value = e instanceof Error ? e.message : 'Не удалось загрузить рассылки'
    }
  } finally {
    broadcastsLoading.value = false
  }
}

const hasAnyWidget = computed(() => auth.canAccessStats || auth.canViewBroadcasts)

// Единый авто-refresh работает и при первом открытии, и после возврата из
// KeepAlive/другой вкладки, и затем периодически, пока главная видима.
useAutoRefresh(async () => {
  await Promise.all([loadStats(), loadBroadcasts()])
}, { intervalMs: 30_000, immediate: true })
</script>

<template>
  <section class="stack">
    <!-- Персональное приветствие + карточка пользователя -->
    <section class="panel welcome-card">
      <div class="welcome-copy">
        <p class="welcome-hello">{{ greeting }},</p>
        <h1 class="welcome-name">{{ auth.greetingName }}</h1>
        <p class="welcome-role table-note">{{ roleLabel(auth.highestRole) || 'Сотрудник' }}</p>
      </div>
      <RouterLink to="/me" class="btn btn-secondary">
        <Icon name="user-shield" :size="16" />
        <span>Мой профиль</span>
      </RouterLink>
    </section>

    <!-- Быстрые действия -->
    <section v-if="quickActions.length" class="quick-actions">
      <RouterLink v-for="a in quickActions" :key="a.to" :to="a.to" class="quick-action">
        <div class="quick-action-icon"><Icon :name="a.icon" :size="20" /></div>
        <span>{{ a.label }}</span>
      </RouterLink>
    </section>

    <!-- Виджет статистики приёма -->
    <section v-if="auth.canAccessStats" class="panel widget">
      <header class="section-head">
        <h2 class="section-title">Приём: динамика заявлений</h2>
        <RouterLink to="/admission" class="btn btn-ghost btn-sm">Подробнее</RouterLink>
      </header>
      <Skeleton v-if="statsLoading" variant="block" />
      <p v-else-if="statsError" class="muted">{{ statsError }}</p>
      <TrendChart
        v-else
        embedded
        title="Бюджет, 12.07–12.08"
        :subtitle="`${budgetPoints.length} точек · кампания завершена`"
        :points="budgetPoints"
        :summary="budgetSummary"
      />
    </section>

    <!-- Виджет рассылок -->
    <section v-if="auth.canViewBroadcasts" class="panel widget">
      <header class="section-head">
        <h2 class="section-title">Последние рассылки</h2>
        <RouterLink to="/communications/broadcasts" class="btn btn-ghost btn-sm">Все</RouterLink>
      </header>
      <Skeleton v-if="broadcastsLoading" variant="table" :rows="4" />
      <p v-else-if="broadcastsError" class="muted">{{ broadcastsError }}</p>
      <p v-else-if="!broadcasts.length" class="muted">Рассылок пока нет.</p>
      <ul v-else class="mini-list">
        <li v-for="b in broadcasts" :key="b.id" class="mini-list-item">
          <RouterLink :to="`/communications/broadcasts/${b.id}`" class="table-link mini-list-title">
            {{ b.title || 'Без названия' }}
          </RouterLink>
          <span :class="broadcastStatusClass(b.status)">{{ broadcastStatusLabel(b.status) }}</span>
        </li>
      </ul>
    </section>

    <!-- Пустое состояние для пользователя с минимальными правами -->
    <section v-if="!hasAnyWidget && quickActions.length <= 1" class="panel empty-home">
      <Icon name="home" :size="28" />
      <h2>Добро пожаловать в портал</h2>
      <p class="table-note">
        Пока для вас нет доступных разделов с данными. Загляните в свой профиль или
        обратитесь к администратору за нужными правами.
      </p>
      <RouterLink to="/me" class="btn btn-primary">Открыть мой профиль</RouterLink>
    </section>
  </section>
</template>

<style scoped>
.welcome-card { display: flex; align-items: center; justify-content: space-between; gap: 16px; }
.welcome-hello { margin: 0; color: var(--muted); }
.welcome-name { margin: 2px 0 4px; font-size: 1.5rem; }
.welcome-role { margin: 0; }

.quick-actions { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; }
.quick-action {
  display: flex; align-items: center; gap: 12px;
  padding: 14px 16px; border: 1px solid var(--border); border-radius: 12px;
  background: var(--surface); color: var(--heading); text-decoration: none;
  transition: border-color 0.15s, transform 0.15s;
}
/* Сдвиг — только для мыши: на тач-экране :hover залипает после касания. */
@media (hover: hover) {
  .quick-action:hover { border-color: var(--accent); transform: translateY(-1px); }
}
.quick-action-icon {
  display: grid; place-items: center; width: 40px; height: 40px; border-radius: 10px;
  background: var(--accent-soft); color: var(--accent); flex-shrink: 0;
}

.mini-list { list-style: none; margin: 0; padding: 0; }
.mini-list-item { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 8px 0; border-top: 1px solid var(--border); }
.mini-list-item:first-child { border-top: none; }
.mini-list-title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

/* Телефон: быстрые действия плиткой в две колонки (по 180px в ряд их вставала
   одна), приветствие — над кнопкой профиля, а не рядом с ней. */
@media (max-width: 760px) {
  .welcome-card { flex-direction: column; align-items: stretch; }
  .quick-actions { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
  .quick-action { flex-direction: column; align-items: flex-start; gap: 10px; padding: 12px; }
  /* Заголовок виджета и маленькая ссылка «Все» — в одну строку: общее правило
     телефона ставит .section-head столбиком, и кнопка растягивалась на всю ширину. */
  .widget .section-head { flex-direction: row; align-items: center; justify-content: space-between; }
}

.empty-home { text-align: center; display: flex; flex-direction: column; align-items: center; gap: 8px; color: var(--muted); }
.empty-home h2 { margin: 4px 0 0; color: var(--heading); }
</style>
