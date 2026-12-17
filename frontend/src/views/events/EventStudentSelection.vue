<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import CheckboxFilter from '@/components/ui/CheckboxFilter.vue'
import SelectMenu from '@/components/ui/SelectMenu.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import { HttpError } from '@/api/errors'
import { getStudentCatalog, getStudentCandidates, getStudentBulkCandidates, getStudentSelection, saveStudentSelection, type SelectionStudent, type StudentSelection, type StudentSort } from '@/api/eventStudentSelection'
import { emptyStudentFilters, initialStudentFilters, reconcileStudentFilters, studentFilterOptions, type StudentCatalogGroup, type StudentFilters } from '@/utils/eventStudentFilters'

const props = defineProps<{ eventId: number; disabled?: boolean; revision?: string; departments: Array<{ id: number; name: string; short_name?: string }> }>()
const emit = defineEmits<{ saved: [] }>()
const catalog = ref<StudentCatalogGroup[]>([])
const filters = reactive<StudentFilters>(emptyStudentFilters())
const options = computed(() => studentFilterOptions(catalog.value, filters))
const state = ref<StudentSelection | null>(null)
const selected = ref(new Map<string, SelectionStudent>())
const hostDepartment = ref<number>(0)
const selectionKey = (row: SelectionStudent) => `${row.memo_subdivision_id ?? hostDepartment.value}:${row.profile_id}`
const unboundDraftRows = computed(() => state.value?.rows.filter(row => !row.profile_id || !row.study_group_id) || [])
const currentSelection = computed(() => [...selected.value.values()].filter(row => row.memo_subdivision_id === hostDepartment.value))
const hostLocked = computed(() => state.value?.departments.some(department => department.subdivision_id === hostDepartment.value && department.status === 'verified') ?? false)
const isChecked = (row: SelectionStudent) => selected.value.get(selectionKey({ ...row, memo_subdivision_id: hostDepartment.value }))?.study_group_id === row.study_group_id
const rows = ref<SelectionStudent[]>([])
const search = ref('')
const sort = ref<StudentSort>('full_name')
const order = ref<'asc' | 'desc'>('asc')
const page = ref(1)
const total = ref(0)
const loading = ref(false)
const initializing = ref(true)
const saving = ref(false)
const bulkBusy = ref(false)
const error = ref('')
const message = ref('')
const conflict = ref(false)
let generation = 0
let request = 0
let timer: ReturnType<typeof setTimeout> | undefined
let poll: ReturnType<typeof setTimeout> | undefined
const pages = computed(() => Math.max(1, Math.ceil(total.value / 50)))
const dirty = computed(() => {
  if (!state.value) return false
  const saved = new Map(state.value.rows.filter(row => row.profile_id && row.study_group_id).map(row => [selectionKey(row), row.study_group_id]))
  return saved.size !== selected.value.size || [...selected.value.values()].some(row => saved.get(selectionKey(row)) !== row.study_group_id)
})
const templatePending = computed(() => ['queued', 'pending', 'running', 'updating'].includes(state.value?.template_status.status || ''))
const templateError = computed(() => ['failed', 'error', 'locked', 'blocked'].includes(state.value?.template_status.status || ''))
async function refreshState(discardChanges = false) {
  const current = generation, id = props.eventId
  try {
    const result = await getStudentSelection(id)
    if (current !== generation || id !== props.eventId || !state.value) return
    if (!dirty.value || discardChanges) { state.value = result; selected.value = new Map(result.rows.filter(row => row.profile_id && row.study_group_id).map(row => [selectionKey(row), row])); conflict.value = false; error.value = '' }
    else if (result.version !== state.value.version) message.value = 'Список изменился после обработки СЗ. Несохранённый выбор оставлен на экране; обновите список перед сохранением.'
    schedulePoll(current)
  } catch (cause) { if (current === generation) error.value = cause instanceof Error ? cause.message : 'Не удалось обновить статус.' }
}
function updateFilter(key: keyof StudentFilters, value: (string | number)[] | null) {
  if (value?.length && value.length === options.value[key].length && options.value[key].every(option => value!.includes(option.value))) value = null
  if (key === 'levels' || key === 'courses') filters[key] = value === null ? null : value.map(String)
  else filters[key] = value === null ? null : value.map(Number)
  if (key === 'departments') {
    Object.assign(filters, initialStudentFilters(catalog.value, { department_ids: filters.departments ?? undefined }))
  } else Object.assign(filters, reconcileStudentFilters(catalog.value, filters))
}
function schedule() {
  clearTimeout(timer)
  // Invalidate immediately; a previous page must never overwrite new filters.
  request++
  if (initializing.value) return
  if (state.value && !initializing.value) loading.value = true
  timer = setTimeout(() => void loadRows(), 250)
}
async function loadRows() {
  if (initializing.value || !state.value) return
  const token = ++request, current = generation, id = props.eventId
  if (Object.values(filters).some(value => value !== null && value.length === 0)) {
    rows.value = []; total.value = 0; loading.value = false
    return
  }
  loading.value = true
  error.value = ''
  try {
    const result = await getStudentCandidates(id, { ...filters }, search.value, sort.value, order.value, page.value, currentSelection.value)
    if (current !== generation || token !== request || id !== props.eventId) return
    rows.value = result.items
    total.value = result.total
  } catch (cause) {
    if (current === generation && token === request) error.value = cause instanceof Error ? cause.message : 'Не удалось загрузить студентов.'
  } finally {
    if (current === generation && token === request) loading.value = false
  }
}
async function initialize() {
  const current = ++generation, id = props.eventId
  request++
  clearTimeout(timer); clearTimeout(poll)
  initializing.value = true; loading.value = false; error.value = ''; message.value = ''; conflict.value = false
  catalog.value = []; rows.value = []; state.value = null; selected.value = new Map(); total.value = 0
  Object.assign(filters, emptyStudentFilters())
  hostDepartment.value = props.departments[0]?.id || 0
  search.value = ''; sort.value = 'full_name'; order.value = 'asc'; page.value = 1
  try {
    const [available, saved] = await Promise.all([getStudentCatalog(id), getStudentSelection(id)])
    if (current !== generation || id !== props.eventId) return
    catalog.value = available.groups; state.value = saved
    Object.assign(filters, initialStudentFilters(available.groups, available.defaults))
    selected.value = new Map(saved.rows.filter(row => row.profile_id && row.study_group_id).map(row => [selectionKey(row), row]))
  } catch (cause) {
    if (current === generation) error.value = cause instanceof Error ? cause.message : 'Не удалось загрузить выбор студентов.'
  } finally {
    if (current === generation) { initializing.value = false; void loadRows(); schedulePoll(current) }
  }
}
function changeSort(key: StudentSort) {
  if (sort.value === key) order.value = order.value === 'asc' ? 'desc' : 'asc'
  else { sort.value = key; order.value = 'asc' }
}
function toggle(row: SelectionStudent) {
  if (hostLocked.value || bulkBusy.value) return
  const selectedRow = { ...row, memo_subdivision_id: hostDepartment.value }, key = selectionKey(selectedRow)
  if (selected.value.get(key)?.study_group_id === row.study_group_id) selected.value.delete(key)
  else {
    if (!selected.value.has(key) && selected.value.size >= 2000) { error.value = 'В один проект можно добавить не более 2000 строк участников.'; return }
    selected.value.set(key, selectedRow)
  }
  message.value = ''
  if (sort.value === 'selected') schedule()
}
async function selectFiltered(select: boolean) {
  if (!state.value || bulkBusy.value || saving.value || props.disabled || hostLocked.value || !hostDepartment.value) return
  if (Object.values(filters).some(value => value !== null && value.length === 0)) return
  const current = generation, id = props.eventId, host = hostDepartment.value
  const version = state.value.version
  const filterSnapshot = JSON.stringify(filters), searchSnapshot = search.value
  bulkBusy.value = true; error.value = ''; message.value = ''
  try {
    const result = await getStudentBulkCandidates(id, { ...filters }, searchSnapshot, currentSelection.value, !select)
    if (current !== generation || id !== props.eventId) return
    if (host !== hostDepartment.value || filterSnapshot !== JSON.stringify(filters) || searchSnapshot !== search.value || hostLocked.value || state.value?.version !== version) {
      message.value = 'Фильтры или кафедра изменились. Повторите выбор для текущего списка.'
      return
    }
    if (result.too_many) { error.value = `Найдено больше ${result.limit} студентов. Уточните фильтры; прежний выбор сохранён.`; return }
    const next = new Map(selected.value)
    let keptOtherEducation = 0
    for (const row of result.items) {
      const assigned = { ...row, memo_subdivision_id: host }, key = selectionKey(assigned)
      // Bulk selection preserves a prior education choice outside this filter.
      // Changing that choice remains an explicit action on an individual row.
      if (select) {
        if (!next.has(key)) next.set(key, assigned)
        else if (next.get(key)?.study_group_id !== row.study_group_id) keptOtherEducation++
      }
      else if (next.get(key)?.study_group_id === row.study_group_id) next.delete(key)
    }
    if (next.size > 2000) { error.value = 'В один проект можно добавить не более 2000 строк участников. Уточните фильтры; прежний выбор сохранён.'; return }
    selected.value = next
    message.value = select ? `Найденные студенты отмечены. ${keptOtherEducation ? `У ${keptOtherEducation} студентов сохранено ранее выбранное обучение. ` : ''}Отметки вне фильтра сохранены. Нажмите «Сохранить список в проект СЗ».` : 'Выбор снят у студентов текущего фильтра. Остальные отметки сохранены.'
    if (sort.value === 'selected') schedule()
  } catch (cause) { if (current === generation) error.value = cause instanceof Error ? cause.message : 'Не удалось изменить выбор. Прежние отметки сохранены.' }
  finally { if (current === generation) bulkBusy.value = false }
}
function arrow(key: StudentSort) { return sort.value === key ? (order.value === 'asc' ? ' ↑' : ' ↓') : ' ↕' }
function ariaSort(key: StudentSort) { return sort.value === key ? (order.value === 'asc' ? 'ascending' : 'descending') : 'none' }
function departmentName(id: number) { return props.departments.find(department => department.id === id)?.name || catalog.value.find(group => group.subdivision_id === id)?.subdivision_name || `Кафедра № ${id}` }
function schedulePoll(current: number, attempt = 0) {
  clearTimeout(poll)
  if (!templatePending.value || current !== generation || attempt >= 15) return
  poll = setTimeout(async () => {
    const id = props.eventId
    try {
      const result = await getStudentSelection(id)
      if (current !== generation || id !== props.eventId) return
      // Polling updates job status, never unsaved checkboxes.
      if (state.value && result.version === state.value.version) state.value.template_status = result.template_status
      else if (!dirty.value) { state.value = result; selected.value = new Map(result.rows.filter(row => row.profile_id && row.study_group_id).map(row => [selectionKey(row), row])) }
    } catch { /* The saved selection remains usable while an optional status check fails. */ }
    schedulePoll(current, attempt + 1)
  }, 4000)
}
async function save() {
  if (!state.value || saving.value || bulkBusy.value || props.disabled) return
  const current = generation, id = props.eventId
  saving.value = true; error.value = ''; message.value = ''
  try {
    const result = await saveStudentSelection(id, state.value.version, [...selected.value.values()])
    if (current !== generation || id !== props.eventId) return
    state.value = result; selected.value = new Map(result.rows.filter(row => row.profile_id && row.study_group_id).map(row => [selectionKey(row), row]))
    message.value = 'Список сохранён. Проект СЗ обновляется автоматически.'
    schedulePoll(current); emit('saved')
  } catch (cause) {
    if (current === generation) {
      conflict.value = cause instanceof HttpError && cause.status === 409
      error.value = cause instanceof Error ? cause.message : 'Не удалось сохранить список. Выбор сохранён на экране.'
    }
  } finally { if (current === generation) saving.value = false }
}
watch(() => props.eventId, () => { saving.value = false; bulkBusy.value = false; void initialize() }, { immediate: true })
watch(() => props.revision, () => { if (!initializing.value) void refreshState() })
watch([() => JSON.stringify(filters), search, sort, order], () => { page.value = 1; schedule() }, { flush: 'sync' })
watch(page, schedule, { flush: 'sync' })
watch(hostDepartment, () => { if (sort.value === 'selected') { page.value = 1; schedule() } })
onBeforeUnmount(() => { generation++; request++; clearTimeout(timer); clearTimeout(poll) })
</script>

<template>
  <div class="student-selection">
    <section v-if="unboundDraftRows.length" class="draft-excel-unmatched">
      <h3>Строки проекта СЗ без привязки к справочнику</h3>
      <p>Эти ФИО и группы сохранены из Excel и входят в проект Word. Участие будет подтверждено после проверки отчётного документа.</p>
      <table class="ev-table"><thead><tr><th>ФИО</th><th>Учебная группа</th></tr></thead><tbody><tr v-for="(row,index) in unboundDraftRows" :key="index"><td>{{ row.full_name }}</td><td>{{ row.study_group_title || 'Не указана' }}</td></tr></tbody></table>
    </section>
    <h3>Выбрать студентов из базы для проекта СЗ</h3>
    <p class="table-note">Выберите, в какую СЗ добавить студентов. Затем отметьте участников из базы и сохраните список: ФИО и группы попадут в приложение выбранной кафедры. После загрузки подписанного скана ИИ сверит список; окончательные участники определяются по подписанной СЗ.</p>
    <ErrorBanner v-if="error" :message="error" @retry="state ? refreshState() : initialize()" />
    <button v-if="conflict" type="button" class="btn btn-secondary" @click="refreshState(true)">Загрузить актуальный список вместо несохранённого выбора</button>
    <button v-if="!state && !initializing" type="button" class="btn btn-secondary" @click="initialize">Повторить загрузку</button>
    <p v-if="initializing" role="status">Загрузка фильтров и сохранённого списка…</p>
    <template v-if="state">
      <label v-if="departments.length > 1" class="student-search">СЗ кафедры<SelectMenu v-model="hostDepartment" :options="departments.map(department => ({ value: department.id, label: department.name }))" aria-label="СЗ кафедры" /></label>
      <p v-else class="table-note">СЗ кафедры: {{ departments[0]?.name || 'Не указана' }}</p>
      <p v-if="hostLocked" role="status">Подписанная СЗ этой кафедры загружена. Состав участников изменяется через исправленный скан.</p>
      <div class="student-filters">
        <CheckboxFilter :model-value="filters.departments" :options="options.departments" aria-label="Кафедры студентов" all-label="Все кафедры студентов" @update:model-value="updateFilter('departments', $event)" />
        <CheckboxFilter :model-value="filters.levels" :options="options.levels" aria-label="Уровень образования" all-label="Все уровни" @update:model-value="updateFilter('levels', $event)" />
        <CheckboxFilter :model-value="filters.courses" :options="options.courses" aria-label="Курсы" all-label="Все курсы" @update:model-value="updateFilter('courses', $event)" />
        <CheckboxFilter :model-value="filters.directions" :options="options.directions" aria-label="Направления" all-label="Все направления" @update:model-value="updateFilter('directions', $event)" />
        <CheckboxFilter :model-value="filters.programs" :options="options.programs" aria-label="Программы" all-label="Все программы" @update:model-value="updateFilter('programs', $event)" />
        <CheckboxFilter :model-value="filters.groups" :options="options.groups" aria-label="Учебные группы" all-label="Все группы" @update:model-value="updateFilter('groups', $event)" />
      </div>
      <label class="student-search">Поиск по ФИО или группе<input v-model="search" class="input" type="search" maxlength="120" placeholder="ФИО или учебная группа" /></label>
      <p class="table-note" role="status">Выбрано в эту СЗ: {{ currentSelection.length }}. Во все СЗ: {{ selected.size }}. Найдено по фильтрам: {{ total }}<span v-if="loading"> · Загрузка…</span></p>
      <div class="student-actions">
        <button type="button" class="btn btn-secondary btn-sm" :disabled="disabled || saving || bulkBusy || loading || hostLocked || !total" @click="selectFiltered(true)">Выбрать всех найденных</button>
        <button type="button" class="btn btn-secondary btn-sm" :disabled="disabled || saving || bulkBusy || loading || hostLocked || !currentSelection.length" @click="selectFiltered(false)">Снять выбор у найденных</button>
        <span v-if="bulkBusy" role="status">Обновление выбора по всем страницам…</span>
      </div>
      <div class="ev-table-wrap" :aria-busy="loading">
        <table class="ev-table">
          <thead><tr>
            <th :aria-sort="ariaSort('selected')"><button type="button" @click="changeSort('selected')">Участвует{{ arrow('selected') }}</button></th>
            <th :aria-sort="ariaSort('full_name')"><button type="button" @click="changeSort('full_name')">ФИО{{ arrow('full_name') }}</button></th>
            <th :aria-sort="ariaSort('group')"><button type="button" @click="changeSort('group')">Учебная группа{{ arrow('group') }}</button></th>
          </tr></thead>
          <tbody><tr v-for="row in rows" :key="`${row.profile_id}:${row.study_group_id}`">
            <td><input type="checkbox" :checked="isChecked(row)" :disabled="disabled || saving || bulkBusy || loading || !hostDepartment || hostLocked" :aria-label="`Участвует: ${row.full_name}, ${row.study_group_title}`" @change="toggle(row)" /></td>
            <td><RouterLink :to="`/structure/students/${row.profile_id}`" class="ev-link">{{ row.full_name }}</RouterLink></td>
            <td>{{ row.study_group_title }}</td>
          </tr><tr v-if="!rows.length && !loading"><td colspan="3">По выбранным фильтрам студентов нет.</td></tr></tbody>
        </table>
      </div>
      <div class="student-actions">
        <button type="button" class="btn btn-secondary btn-sm" :disabled="page <= 1 || loading" @click="page--">Назад</button>
        <span>Страница {{ page }} из {{ pages }}</span>
        <button type="button" class="btn btn-secondary btn-sm" :disabled="page >= pages || loading" @click="page++">Далее</button>
        <button type="button" class="btn btn-primary" :disabled="disabled || saving || bulkBusy || conflict || (!dirty && !templateError)" @click="save">{{ saving ? 'Сохранение…' : templateError && !dirty ? 'Повторить обновление СЗ' : 'Сохранить список в проект СЗ' }}</button>
      </div>
      <p v-if="message" role="status">{{ message }}</p>
      <p v-if="templatePending" role="status">Проект СЗ обновляется. Откройте его после завершения обновления.</p>
      <p v-if="templateError" role="alert">Список сохранён, но проект СЗ пока не обновлён. {{ state.template_status.error }} Закройте редактор документа и повторите обновление.</p>
      <div v-for="department in state.departments.filter(item => item.comparison_status === 'verified')" :key="department.subdivision_id" class="table-note">
        <p>{{ departmentName(department.subdivision_id) }}: список проверен по подписанной СЗ. Итоговые участники указаны ниже.</p>
        <p v-if="department.added?.length">Есть в подписанной СЗ, добавлены в участники: {{ department.added.map(row => `${row.full_name} (${row.study_group_title})`).join('; ') }}.</p>
        <p v-if="department.removed?.length">Были выбраны, отсутствуют в подписанной СЗ: {{ department.removed.map(row => `${row.full_name} (${row.study_group_title})`).join('; ') }}.</p>
      </div>
      <p v-for="department in state.departments.filter(item => item.comparison_status === 'needs_review')" :key="`review-${department.subdivision_id}`" role="status">{{ departmentName(department.subdivision_id) }}: не удалось однозначно сверить отдельные СЗ. {{ department.comparison_error }} Итоговый список распознанных участников указан ниже.</p>
      <p v-if="dirty" class="table-note">Есть несохранённые изменения. Фильтры и страницы сохраняют отмеченных студентов.</p>
    </template>
  </div>
</template>

<style scoped>
.student-selection { display: grid; gap: 12px; padding-bottom: 20px; margin-bottom: 20px; border-bottom: 1px solid var(--border); }
.student-selection h3 { margin: 0; }
.student-filters { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; }
.student-search { display: grid; gap: 5px; color: var(--muted); font-size: .875rem; }
.student-actions { display: flex; gap: 12px; flex-wrap: wrap; align-items: center; }
th button { background: none; border: none; color: inherit; font: inherit; cursor: pointer; padding: 0; text-align: left; }
@media (max-width: 900px) { .student-filters { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 600px) { .student-filters { grid-template-columns: minmax(0, 1fr); } }
</style>
