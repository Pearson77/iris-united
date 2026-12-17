<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import {
  exportSemesterReport,
  getProactiveMeta,
  getSemesterReport,
  type ProactiveMeta,
  type SemesterReport,
  type Standing,
} from '@/api/proactive'
import { HttpError } from '@/api/errors'
import { useToast } from '@/composables/useToast'
import { useQuerySync } from '@/composables/useQuerySync'
import { triggerBase64Download } from '@/utils/downloads'
import PageHeader from '@/components/ui/PageHeader.vue'
import FilterBar from '@/components/ui/FilterBar.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
import DataTable, { type Column } from '@/components/ui/DataTable.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import { semesterLabel } from './proactiveFormat'
import '../requests/requests.css'
import './proactive.css'

// Итоги семестра для преподавателей: баллы и категория активности каждого
// студента. По ним решают, поощрить ли студента и как. У закрытого семестра —
// зафиксированный при закрытии снимок.
const router = useRouter()
const toast = useToast()

const meta = ref<ProactiveMeta | null>(null)
const report = ref<SemesterReport | null>(null)
const loading = ref(false)
const exporting = ref(false)
const error = ref('')

const search = ref('')
const semester = ref('')
const group = ref('')
const level = ref('')
useQuerySync({ q: search, semester, group, level })

// Поиск по ФИО — на месте: отчёт и так приходит целиком.
const rows = computed(() => {
  const needle = search.value.trim().toLowerCase()
  const items = report.value?.items ?? []
  return needle ? items.filter((row) => row.full_name.toLowerCase().includes(needle)) : items
})

const semesterOptions = computed<SelectOption<string>[]>(() => [
  { value: '', label: 'Текущий семестр' },
  ...(meta.value?.semesters ?? []).map((item) => ({ value: String(item.id), label: semesterLabel(item) })),
])
const groupOptions = computed<SelectOption<string>[]>(() => [
  { value: '', label: 'Все группы' },
  ...(report.value?.groups ?? []).map((item) => ({ value: String(item.id), label: item.title })),
])
const levelOptions = computed<SelectOption<string>[]>(() => [
  { value: '', label: 'Все категории' },
  ...(report.value?.levels ?? []).map((item) => ({ value: item.title, label: item.title })),
])

const columns: Column<Standing>[] = [
  { key: 'place', label: 'Место', width: '80px' },
  { key: 'full_name', label: 'Студент', mobile: 'primary' },
  { key: 'study_group_title', label: 'Группа', width: '150px' },
  { key: 'level_title', label: 'Категория', width: '180px' },
  { key: 'earned', label: 'Баллы', width: '90px', align: 'right' },
]

function params() {
  return {
    semester_id: semester.value ? Number(semester.value) : null,
    study_group_id: group.value ? Number(group.value) : null,
    level: level.value,
  }
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    if (!meta.value) meta.value = await getProactiveMeta()
    report.value = await getSemesterReport(params())
  } catch (err) {
    error.value = err instanceof HttpError ? err.message : 'Не удалось загрузить итоги'
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch([semester, group, level], load)

async function download() {
  exporting.value = true
  try {
    triggerBase64Download(await exportSemesterReport(params()))
  } catch (err) {
    toast.error(err instanceof HttpError ? err.message : 'Не удалось выгрузить итоги')
  } finally {
    exporting.value = false
  }
}

function open(row: Standing) {
  router.push({
    name: 'proactive-student',
    params: { id: row.profile_id },
    query: semester.value ? { semester: semester.value } : {},
  })
}
</script>

<template>
  <div class="page">
    <PageHeader
      title="Итоги семестра"
      description="Баллы и категории активности студентов. По ним преподаватели решают, поощрить ли студента и в какой мере."
    >
      <template #actions>
        <button type="button" class="btn btn-secondary" :disabled="exporting || !report?.items.length" @click="download">
          <Icon name="download" :size="16" /> Выгрузить в Excel
        </button>
      </template>
    </PageHeader>

    <ErrorBanner v-if="error" :message="error" @retry="load" />

    <div v-if="report?.levels.length" class="pa-metrics" style="margin-bottom: 16px">
      <div
        v-for="item in report.levels"
        :key="item.title"
        class="pa-metric"
      >
        <span>{{ item.title }}</span>
        <strong>{{ item.count }}</strong>
      </div>
    </div>

    <p v-if="report?.semester?.status === 'active'" class="rq-hint" style="margin-bottom: 12px">
      Семестр идёт — итоги ещё меняются. Окончательные зафиксируются при закрытии семестра.
    </p>

    <FilterBar
      v-model:search="search"
      search-placeholder="ФИО студента..."
      :active-count="[semester, group, level].filter(Boolean).length"
    >
      <label class="field">
        <span class="field-label sr-only">Семестр</span>
        <SelectMenu v-model="semester" :options="semesterOptions" aria-label="Семестр" />
      </label>
      <label class="field">
        <span class="field-label sr-only">Группа</span>
        <SelectMenu v-model="group" :options="groupOptions" aria-label="Группа" />
      </label>
      <label class="field">
        <span class="field-label sr-only">Категория</span>
        <SelectMenu v-model="level" :options="levelOptions" aria-label="Категория" />
      </label>
    </FilterBar>

    <DataTable
      :columns="columns"
      :rows="rows"
      row-key="profile_id"
      :loading="loading"
      clickable
      :empty-message="report?.semester ? 'Студентов с баллами нет' : 'Семестр ещё не открыт'"
      @row-click="open"
    >
      <template #cell-place="{ row }">
        <span class="pa-points">{{ row.place }}</span>
      </template>
      <template #cell-full_name="{ row }">
        <span class="pa-title">{{ row.full_name || `Профиль № ${row.profile_id}` }}</span>
      </template>
      <template #cell-study_group_title="{ row }">
        <span class="pa-muted">{{ row.study_group_title || '—' }}</span>
      </template>
      <template #cell-earned="{ row }">
        <span class="pa-points">{{ row.earned }}</span>
      </template>
    </DataTable>
  </div>
</template>
