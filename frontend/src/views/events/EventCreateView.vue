<script setup lang="ts">
import { isDepartmentType } from "@/api/subdivisions"
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { createEvent, getEventCreateOptions, type EventCreateOptions } from '@/api/events'
import { HttpError } from '@/api/errors'
import { useStructureStore } from '@/stores/structure'
import { useToast } from '@/composables/useToast'
import PageHeader from '@/components/ui/PageHeader.vue'
import SelectMenu from '@/components/ui/SelectMenu.vue'
import DatePicker from '@/components/ui/DatePicker.vue'
import CheckboxFilter from '@/components/ui/CheckboxFilter.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import { academicYearOptions, currentAcademicYear } from './eventFormat'
import './events.css'

const route = useRoute()
const router = useRouter()
const structure = useStructureStore()
const toast = useToast()
const options = ref<EventCreateOptions | null>(null)
const loading = ref(true)
const saving = ref(false)
const loadError = ref('')
const formError = ref('')
const requestedYear = String(route.query.year ?? '')
const form = reactive({
  title: '', direction: 'educational', level: 'university', venue: '', industrial_partner: '',
  period_text: '', planned_from: '', planned_to: '', target_headcount: 0,
  subdivisions: [] as number[], responsible_name: '', is_fundamental: false,
  academic_year: academicYearOptions().some((item) => item.value === requestedYear)
    ? requestedYear : currentAcademicYear(),
})

const departments = computed(() => structure.subdivisions.filter((item) =>
  isDepartmentType(item.type) && options.value &&
  (options.value.subdivision_ids === null || options.value.subdivision_ids.includes(item.id)),
))
const directionOptions = computed(() => [{ value: '', label: 'Не указана' }, ...(options.value?.directions ?? [])])
const levelOptions = computed(() => [{ value: '', label: 'Не указан' }, ...(options.value?.levels ?? [])])
const departmentOptions = computed(() => departments.value.map(item => ({
  value: item.id, label: item.short_name ? item.short_name + ' — ' + item.name : item.name,
})))
const selectedDepartments = computed<number[] | null>({
  get: () => departments.value.length && form.subdivisions.length === departments.value.length ? null : form.subdivisions,
  set: value => { form.subdivisions = value ?? departments.value.map(item => item.id) },
})
const automaticFundamental = computed(() => departments.value.some(item =>
  form.subdivisions.includes(item.id) && ['ФТМ', 'ВМ-3', 'ИГ', 'ЭС'].includes(item.short_name?.replace(/[–—−]/g, '-') || ''),
))
watch(automaticFundamental, value => { if (value) form.is_fundamental = true }, { immediate: true })

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const [result] = await Promise.all([getEventCreateOptions(), structure.ensureSubdivisionsLoaded()])
    options.value = result
    const own = (result.default_subdivision_ids || []).filter(id => departments.value.some(d => d.id === id))
    form.subdivisions = own.length ? own : departments.value.length === 1 ? [departments.value[0].id] : []
  } catch (err) {
    loadError.value = err instanceof HttpError ? err.message : 'Не удалось загрузить форму мероприятия'
  } finally {
    loading.value = false
  }
}
onMounted(load)

async function submit() {
  if (saving.value || loading.value || loadError.value) return
  formError.value = ''
  const department = departments.value.find((item) => item.id === form.subdivisions[0])
  if (!form.title.trim() || !department || !form.planned_from || !form.venue.trim()) {
    formError.value = 'Укажите название мероприятия, кафедру, место и дату начала проведения'
    return
  }
  if (form.planned_from && form.planned_to && form.planned_from > form.planned_to) {
    formError.value = 'Окончание срока по плану не может быть раньше начала'
    return
  }
  saving.value = true
  try {
    const event = await createEvent({
      title: form.title.trim(), direction: form.direction, level: form.level,
      venue: form.venue.trim(), industrial_partner: form.industrial_partner.trim(),
      start_date: form.planned_from, subdivision_ids: form.subdivisions,
      subdivision_id: department.id, subdivision_name: department.name,
      is_fundamental: form.is_fundamental || automaticFundamental.value,
    })
    toast.success('Мероприятие добавлено в план')
    await router.push({ name: 'event-detail', params: { id: event.id } })
  } catch (err) {
    formError.value = err instanceof HttpError ? err.message : 'Не удалось добавить мероприятие'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div class="page">
    <PageHeader title="Добавить мероприятие" description="Новое мероприятие в плане института.">
      <template #actions>
        <RouterLink class="btn btn-secondary" :to="{ name: 'events', query: { year: form.academic_year } }">К мероприятиям</RouterLink>
      </template>
    </PageHeader>
    <ErrorBanner v-if="loadError" :message="loadError" @retry="load" />
    <p v-if="loading" class="ev-hint" role="status">Загружаем форму…</p>
    <form v-else-if="!loadError" class="ev-card create-form" @submit.prevent="submit">
      <fieldset :disabled="saving" class="fields">
        <label class="ev-field full-width">
          <span class="ev-field-label">Название мероприятия *</span>
          <input v-model="form.title" class="input" required maxlength="512" />
        </label>
        <label class="ev-field">
          <span class="ev-field-label">Направленность</span>
          <SelectMenu v-model="form.direction" :options="directionOptions" aria-label="Направленность" :disabled="saving" />
        </label>
        <label class="ev-field">
          <span class="ev-field-label">Уровень</span>
          <SelectMenu v-model="form.level" :options="levelOptions" aria-label="Уровень" :disabled="saving" />
        </label>
        <label class="ev-field">
          <span class="ev-field-label">Место проведения *</span>
          <input v-model="form.venue" class="input" maxlength="512" required />
        </label>
        <label class="ev-field">
          <span class="ev-field-label">Индустриальный партнёр</span>
          <input v-model="form.industrial_partner" class="input" maxlength="512" />
        </label>
        <label class="ev-field">
          <span class="ev-field-label">Дата начала проведения *</span>
          <DatePicker v-model="form.planned_from" aria-label="Дата начала проведения" :disabled="saving" />
        </label>
        <CheckboxFilter v-model="selectedDepartments" class="full-width"
          :options="departmentOptions" all-label="Все доступные кафедры" aria-label="Кафедры *" />
        <label class="fundamental full-width">
          <input v-model="form.is_fundamental" type="checkbox" :disabled="automaticFundamental" />
          <span>Фундаментальные дисциплины</span>
        </label>
      </fieldset>
      <p v-if="!departments.length" class="ev-hint">Нет доступных кафедр для создания мероприятия.</p>
      <p v-if="formError" class="ev-notice ev-notice-danger" role="alert">{{ formError }}</p>
      <div class="form-actions">
        <button class="btn btn-primary" type="submit" :disabled="saving || !departments.length">{{ saving ? 'Добавляем…' : 'Добавить в план' }}</button>
        <RouterLink class="btn btn-secondary" :to="{ name: 'events', query: { year: form.academic_year } }">Отмена</RouterLink>
      </div>
    </form>
  </div>
</template>

<style scoped>
.create-form { max-width: 960px; margin-top: 16px; }
.fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 18px; border: 0; padding: 0; margin: 0; min-width: 0; }
.full-width { grid-column: 1 / -1; }
.fundamental, .form-actions { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.form-actions { margin-top: 22px; }
@media (max-width: 640px) { .fields { grid-template-columns: minmax(0, 1fr); } }
</style>
