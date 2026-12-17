<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { getCompleteness, type CompletenessResponse } from '@/api/events'
import { HttpError } from '@/api/errors'
import { useQuerySync } from '@/composables/useQuerySync'
import PageHeader from '@/components/ui/PageHeader.vue'
import SelectMenu from '@/components/ui/SelectMenu.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import LoadingSpinner from '@/components/LoadingSpinner.vue'
import EmptyState from '@/components/EmptyState.vue'
import ResponsibleLink from './ResponsibleLink.vue'
import { academicYearOptions, currentAcademicYear, formatDate, DOCUMENT_TITLES } from './eventFormat'

const year = ref(currentAcademicYear())
useQuerySync({ year })

const data = ref<CompletenessResponse | null>(null)
const loading = ref(false)
const error = ref('')
let loadVersion = 0

async function load() {
  const version = ++loadVersion
  loading.value = true
  error.value = ''
  try {
    const response = await getCompleteness(year.value)
    if (version === loadVersion) data.value = response
  } catch (err) {
    if (version !== loadVersion) return
    error.value = err instanceof HttpError ? err.message : 'Не удалось загрузить мониторинг'
  } finally {
    if (version === loadVersion) loading.value = false
  }
}

onMounted(load)
watch(year, load)

const nothingToDo = computed(
  () =>
    data.value !== null &&
    data.value.overdue_documents.length === 0 &&
    data.value.overdue_plan.length === 0 &&
    data.value.awaiting_signature.length === 0,
)

/** Чего чаще всего не хватает по институту — подсказка, о чём говорить на совещании. */
const missingSummary = computed(() => {
  const counts = data.value?.missing_counts ?? {}
  return Object.entries(counts)
    .sort((left, right) => right[1] - left[1])
    .map(([kind, count]) => `${DOCUMENT_TITLES[kind] ?? kind}: ${count}`)
})

function missingTitles(kinds: string[]): string {
  return kinds.map((kind) => DOCUMENT_TITLES[kind] ?? kind).join(', ')
}
</script>

<template>
  <div class="page">
    <PageHeader
      title="Мониторинг документов"
      description="Что ждёт подписи, что уже провели, но не оформили, и что не провели по плану."
    >
      <template #actions>
        <label class="field year-field">
          <span class="field-label sr-only">Учебный год</span>
          <SelectMenu v-model="year" :options="academicYearOptions()" aria-label="Учебный год" />
        </label>
      </template>
    </PageHeader>

    <ErrorBanner v-if="error" :message="error" @retry="load" />
    <LoadingSpinner v-else-if="loading" />

    <template v-else-if="data">
      <EmptyState
        v-if="nothingToDo"
        message="Долгов нет: все проведённые мероприятия оформлены, плановые сроки не просрочены."
      />

      <template v-else>
        <!-- Очередь представителя института: скачать проект, подписать,
             зарегистрировать и загрузить скан обратно. -->
        <section v-if="data.awaiting_signature.length">
          <header class="section-head">
            <h2>Распоряжения ждут подписания</h2>
            <span class="section-meta">всего {{ data.awaiting_signature.length }}</span>
          </header>

          <ul class="rows">
            <li v-for="row in data.awaiting_signature" :key="row.event_id" class="row row-accent">
              <RouterLink class="row-title" :to="{ name: 'event-detail', params: { id: row.event_id } }">
                {{ row.title }}
              </RouterLink>
              <div class="row-meta">
                {{ row.subdivision_name }}
                <template v-if="row.responsible_name">
                  · <ResponsibleLink :name="row.responsible_name" :profile-id="row.responsible_profile_id" short />
                </template>
                · проект загружен {{ formatDate(row.draft_uploaded_at) }}
              </div>
              <a
                class="row-download"
                :href="`/api/events/events/${row.event_id}/documents/${row.draft_document_id}/content`"
              >
                Скачать проект
              </a>
            </li>
          </ul>
        </section>

        <section v-if="data.overdue_documents.length">
          <header class="section-head">
            <h2>Проведены, но не оформлены</h2>
            <span class="section-meta">
              прошло больше {{ data.grace_days }} дней · всего {{ data.overdue_documents.length }}
            </span>
          </header>

          <p v-if="missingSummary.length" class="summary">
            Чаще всего не хватает — {{ missingSummary.join(', ') }}
          </p>

          <ul class="rows">
            <li v-for="row in data.overdue_documents" :key="row.event_id" class="row row-danger">
              <RouterLink class="row-title" :to="{ name: 'event-detail', params: { id: row.event_id } }">
                {{ row.title }}
              </RouterLink>
              <div class="row-meta">
                {{ row.subdivision_name }}
                <template v-if="row.responsible_name">
                  · <ResponsibleLink :name="row.responsible_name" :profile-id="row.responsible_profile_id" short />
                </template>
                · проведено {{ formatDate(row.held_on) }} ({{ row.days_since }} дн. назад)
              </div>
              <div class="row-missing">Не хватает: {{ missingTitles(row.missing) }}</div>
            </li>
          </ul>
        </section>

        <section v-if="data.overdue_plan.length">
          <header class="section-head">
            <h2>Не проведены в плановый срок</h2>
            <span class="section-meta">всего {{ data.overdue_plan.length }}</span>
          </header>

          <ul class="rows">
            <li v-for="row in data.overdue_plan" :key="row.event_id" class="row row-warning">
              <RouterLink class="row-title" :to="{ name: 'event-detail', params: { id: row.event_id } }">
                {{ row.title }}
              </RouterLink>
              <div class="row-meta">
                {{ row.subdivision_name }}
                <template v-if="row.responsible_name">
                  · <ResponsibleLink :name="row.responsible_name" :profile-id="row.responsible_profile_id" short />
                </template>
                · по плану {{ row.period_text || formatDate(row.planned_to) }}
              </div>
            </li>
          </ul>
        </section>
      </template>
    </template>
  </div>
</template>

<style scoped>
.year-field {
  min-width: 140px;
}

.section-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin: 24px 0 10px;
}

.section-head h2 {
  font-size: 16px;
  margin: 0;
}

.section-meta {
  font-size: 12.5px;
  color: var(--muted);
}

.summary {
  font-size: 13px;
  color: var(--muted);
  margin: 0 0 12px;
}

.rows {
  list-style: none;
  padding: 0;
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.row {
  border: 1px solid var(--card-border);
  border-left-width: 3px;
  border-radius: var(--radius-md);
  padding: 11px 14px;
  background: var(--card-bg);
  min-width: 0;
}

.row-danger {
  border-left-color: var(--danger);
}

.row-accent {
  border-left-color: var(--accent);
}

.row-download {
  display: inline-block;
  margin-top: 4px;
  width: fit-content;
  font-size: 13px;
  font-weight: 600;
  color: var(--link-color);
}

.row-warning {
  border-left-color: var(--warning);
}

.row-title {
  font-weight: 600;
  color: var(--heading);
  text-decoration: none;
}

.row-title:hover {
  color: var(--accent-text);
}

.row-meta {
  font-size: 12.5px;
  color: var(--muted);
  margin-top: 3px;
}

.row-missing {
  font-size: 12.5px;
  color: var(--danger);
  margin-top: 4px;
}
</style>
