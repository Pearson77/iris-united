<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { getProactiveMeta, getRating, type ProactiveMeta, type RatingResponse, type Standing } from '@/api/proactive'
import { HttpError } from '@/api/errors'
import { useQuerySync } from '@/composables/useQuerySync'
import PageHeader from '@/components/ui/PageHeader.vue'
import FilterBar from '@/components/ui/FilterBar.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import { semesterLabel } from './proactiveFormat'
import '../requests/requests.css'
import './proactive.css'

// Таблица лидеров: место, ФИО, группа и баллы — больше о студентах здесь
// ничего не показывается. Категории видят только те, кому открыты итоги.
const meta = ref<ProactiveMeta | null>(null)
const data = ref<RatingResponse | null>(null)
const loading = ref(false)
const error = ref('')

const search = ref('')
const semester = ref('')
const group = ref('')
useQuerySync({ q: search, semester, group })

const semesterOptions = computed<SelectOption<string>[]>(() => [
  { value: '', label: 'Текущий семестр' },
  ...(meta.value?.semesters ?? []).map((item) => ({ value: String(item.id), label: semesterLabel(item) })),
])
const groupOptions = computed<SelectOption<string>[]>(() => [
  { value: '', label: 'Все группы' },
  ...(data.value?.groups ?? []).map((item) => ({ value: String(item.id), label: item.title })),
])

const showLevels = computed(() => Boolean(meta.value?.can_view_reports))
const columns = computed<Column<Standing>[]>(() => [
  { key: 'place', label: 'Место', width: '80px' },
  { key: 'full_name', label: 'Студент', mobile: 'primary' },
  { key: 'study_group_title', label: 'Группа', width: '150px' },
  ...(showLevels.value ? [{ key: 'level_title', label: 'Категория', width: '170px' }] : []),
  { key: 'earned', label: 'Баллы', width: '90px', align: 'right' as const },
])

async function load() {
  loading.value = true
  error.value = ''
  try {
    if (!meta.value) meta.value = await getProactiveMeta()
    data.value = await getRating({
      semester_id: semester.value ? Number(semester.value) : null,
      study_group_id: group.value ? Number(group.value) : null,
      search: search.value,
      limit: 500,
    })
  } catch (err) {
    error.value = err instanceof HttpError ? err.message : 'Не удалось загрузить рейтинг'
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch([search, semester, group], load)

function rowClass(row: Standing): string {
  return row.profile_id === data.value?.me?.profile_id ? 'pa-me-row' : ''
}
</script>

<template>
  <div class="page">
    <PageHeader
      title="Рейтинг"
      description="Кто сколько баллов заработал за семестр. Траты на призы место в рейтинге не меняют."
    />

    <ErrorBanner v-if="error" :message="error" @retry="load" />

    <div v-if="data?.me" class="rq-notice">
      <span>
        Ваше место — <strong>{{ data.me.place }}</strong>,
        баллов за семестр — <strong>{{ data.me.earned }}</strong>.
      </span>
    </div>

    <FilterBar v-model:search="search" search-placeholder="ФИО студента..." :active-count="[semester, group].filter(Boolean).length">
      <label class="field">
        <span class="field-label sr-only">Семестр</span>
        <SelectMenu v-model="semester" :options="semesterOptions" aria-label="Семестр" />
      </label>
      <label class="field">
        <span class="field-label sr-only">Группа</span>
        <SelectMenu v-model="group" :options="groupOptions" aria-label="Группа" />
      </label>
    </FilterBar>

    <DataTable
      :columns="columns"
      :rows="data?.items ?? []"
      row-key="profile_id"
      :loading="loading"
      :row-class="rowClass"
      :empty-message="data?.semester ? 'Баллов в этом семестре пока ни у кого нет' : 'Семестр ещё не открыт'"
    >
      <template #cell-place="{ row }">
        <span class="pa-points">{{ row.place }}</span>
      </template>
      <template #cell-full_name="{ row }">
        <RouterLink
          v-if="meta?.can_view_reports"
          :to="{ path: `/structure/students/${row.profile_id}`, query: { tab: 'initiative', semester: semester || undefined } }"
          class="pa-title"
        >{{ row.full_name || `Профиль № ${row.profile_id}` }}</RouterLink>
        <span v-else class="pa-title">{{ row.full_name || 'Студент' }}</span>
      </template>
      <template #cell-study_group_title="{ row }">
        <span class="pa-muted">{{ row.study_group_title || '—' }}</span>
      </template>
      <template #cell-level_title="{ row }">
        <span>{{ row.level_title || '—' }}</span>
      </template>
      <template #cell-earned="{ row }">
        <span class="pa-points">{{ row.earned }}</span>
      </template>
    </DataTable>
    <p v-if="data && data.total > data.items.length" class="rq-hint">
      Показаны первые {{ data.items.length }} из {{ data.total }}. Уточните поиск или выберите группу.
    </p>
  </div>
</template>
