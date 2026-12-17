<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { createAchievement, getProactiveMeta, type ProactiveMeta } from '@/api/proactive'
import { HttpError } from '@/api/errors'
import { useToast } from '@/composables/useToast'
import PageHeader from '@/components/ui/PageHeader.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
import DatePicker from '@/components/ui/DatePicker.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import { formatSize } from './proactiveFormat'
import '../requests/requests.css'
import './proactive.css'

// Подача достижения: что было, когда, вид (от него зависят стандартные баллы)
// и подтверждение — грамота, сертификат, фото или PDF.
const MAX_FILES = 5
const MAX_BYTES = 15 * 1024 * 1024
const ACCEPTED = ['image/jpeg', 'image/png', 'image/webp', 'application/pdf']

const router = useRouter()
const toast = useToast()

const meta = ref<ProactiveMeta | null>(null)
const loadError = ref('')
const title = ref('')
const description = ref('')
const categoryId = ref('')
const subtypeCode = ref('')
const levelCode = ref('')
const involvementCode = ref('')
const activityDate = ref('')
const files = ref<File[]>([])
const submitting = ref(false)
const formError = ref('')

const categoryOptions = computed<SelectOption<string>[]>(() => [
  { value: '', label: 'Выберите категорию' },
  ...(meta.value?.categories ?? []).map((item) => ({
    value: String(item.id),
    label: item.title,
  })),
])
const chosenCategory = computed(
  () => meta.value?.categories.find((item) => String(item.id) === categoryId.value) ?? null,
)
watch(categoryId, () => {
  subtypeCode.value = ''
  levelCode.value = ''
  involvementCode.value = ''
})
const subtypeOptions = computed<SelectOption<string>[]>(() => [
  { value: '', label: 'Выберите тип достижения' },
  ...(chosenCategory.value?.subtypes ?? []).map(item => ({
    value: item.code,
    label: item.title,
  })),
])
const levelOptions = computed<SelectOption<string>[]>(() => [
  { value: '', label: 'Выберите уровень' },
  ...(meta.value?.achievement_levels ?? []).map(item => ({ value: item.code, label: item.title })),
])
const involvementOptions = computed<SelectOption<string>[]>(() => [
  { value: '', label: 'Выберите вовлечённость' },
  ...(meta.value?.involvements ?? []).map(item => ({ value: item.code, label: item.title })),
])
async function load() {
  loadError.value = ''
  try {
    meta.value = await getProactiveMeta()
  } catch (err) {
    loadError.value = err instanceof HttpError ? err.message : 'Не удалось загрузить виды достижений'
  }
}
onMounted(load)

function onPick(event: Event) {
  const input = event.target as HTMLInputElement
  const rejected: string[] = []
  for (const file of Array.from(input.files ?? [])) {
    if (files.value.length >= MAX_FILES) {
      rejected.push(`Не больше ${MAX_FILES} файлов`)
      break
    }
    if (!ACCEPTED.includes(file.type)) rejected.push(`«${file.name}»: подходят JPEG, PNG, WebP и PDF`)
    else if (file.size > MAX_BYTES) rejected.push(`«${file.name}» больше 15 МБ`)
    else files.value.push(file)
  }
  if (rejected.length) toast.error(rejected.join('\n'))
  input.value = ''
}

function removeFile(index: number) {
  files.value.splice(index, 1)
}

async function submit() {
  if (submitting.value) return
  formError.value = ''
  if (!title.value.trim()) formError.value = 'Укажите, в чём вы участвовали'
  else if (!categoryId.value) formError.value = 'Выберите категорию достижения'
  else if (chosenCategory.value?.scoring_kind === 'subtypes' && !subtypeCode.value) formError.value = 'Выберите тип достижения'
  else if (chosenCategory.value?.scoring_kind === 'weighted' && !levelCode.value) formError.value = 'Выберите уровень достижения'
  else if (chosenCategory.value?.scoring_kind === 'weighted' && !involvementCode.value) formError.value = 'Выберите степень вовлечённости'
  else if (!files.value.length) formError.value = 'Приложите подтверждение: грамоту, сертификат или фото'
  if (formError.value) return
  submitting.value = true
  try {
    const created = await createAchievement({
      title: title.value.trim(),
      description: description.value.trim(),
      category_id: categoryId.value ? Number(categoryId.value) : null,
      subtype_code: subtypeCode.value,
      level_code: levelCode.value,
      involvement_code: involvementCode.value,
      activity_date: activityDate.value,
      files: files.value,
    })
    toast.success('Достижение отправлено на проверку')
    await router.replace({ name: 'proactive-achievement-detail', params: { id: created.id } })
  } catch (err) {
    formError.value = err instanceof HttpError ? err.message : 'Не удалось подать достижение'
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div class="page">
    <PageHeader
      title="Новое достижение"
      description="За мероприятия института баллы начисляются сами. Сюда — то, о чём институт не знает: выезды, конкурсы, олимпиады, волонтёрство."
    />

    <ErrorBanner v-if="loadError" :message="loadError" @retry="load" />

    <div v-if="meta && !meta.active_semester" class="rq-card rq-muted">
      Сейчас нет идущего семестра — достижения не принимаются.
    </div>

    <form v-else-if="meta" class="rq-card rq-form" novalidate @submit.prevent="submit">
      <section class="rq-form-section">
        <label class="field pa-achievement-field">
          <span class="field-label">Что это было <span class="rq-required">*</span></span>
          <input
            v-model="title"
            class="input"
            type="text"
            maxlength="300"
            placeholder="Например: «Волонтёр на форуме „Наука 0+“»"
            required
          />
        </label>
        <label class="field pa-achievement-field">
          <span class="field-label">Категория достижения <span class="rq-required">*</span></span>
          <SelectMenu v-model="categoryId" :options="categoryOptions" aria-label="Категория достижения" />
        </label>
        <label v-if="chosenCategory?.scoring_kind === 'subtypes'" class="field pa-achievement-field">
          <span class="field-label">Тип достижения <span class="rq-required">*</span></span>
          <SelectMenu v-model="subtypeCode" :options="subtypeOptions" aria-label="Тип достижения" />
        </label>
        <label v-if="chosenCategory?.scoring_kind === 'weighted'" class="field pa-achievement-field">
          <span class="field-label">Уровень достижения <span class="rq-required">*</span></span>
          <SelectMenu v-model="levelCode" :options="levelOptions" :disabled="!categoryId" aria-label="Уровень достижения" />
        </label>
        <label v-if="chosenCategory?.scoring_kind === 'weighted'" class="field pa-achievement-field">
          <span class="field-label">Степень вовлечённости <span class="rq-required">*</span></span>
          <SelectMenu v-model="involvementCode" :options="involvementOptions" :disabled="!levelCode" aria-label="Степень вовлечённости" />
        </label>
        <p class="rq-hint">Баллы будут назначены после проверки достижения.</p>
        <label class="field pa-achievement-date">
          <span class="field-label">Дата</span>
          <DatePicker v-model="activityDate" placeholder="Когда это было" aria-label="Дата" />
        </label>
        <label class="field">
          <span class="field-label">Подробности</span>
          <textarea v-model="description" class="textarea" rows="4" maxlength="4000" placeholder="Необязательно: роль, результат, ссылка на новость" />
        </label>
      </section>

      <section class="rq-form-section">
        <div class="rq-section-head">
          <span class="field-label">Подтверждение <span class="rq-required">*</span></span>
          <span class="rq-muted rq-small">{{ files.length }} из {{ MAX_FILES }}</span>
        </div>
        <label v-if="files.length < MAX_FILES" class="rq-drop">
          <span class="rq-drop-icon"><Icon name="upload" :size="20" /></span>
          <span class="rq-drop-title"><span class="rq-drop-link">Выберите файлы</span> — грамота, сертификат, фото</span>
          <span class="rq-drop-hint">JPEG, PNG, WebP или PDF, до 15 МБ каждый</span>
          <input type="file" class="sr-only" multiple :accept="ACCEPTED.join(',')" @change="onPick" />
        </label>
        <ul v-if="files.length" class="pa-files">
          <li v-for="(file, index) in files" :key="`${file.name}-${index}`">
            <Icon name="file" :size="16" />
            <span>{{ file.name }} <span class="pa-muted pa-small">{{ formatSize(file.size) }}</span></span>
            <button type="button" class="btn btn-secondary btn-sm" :aria-label="`Убрать ${file.name}`" @click="removeFile(index)">
              <Icon name="x" :size="14" />
            </button>
          </li>
        </ul>
      </section>

      <div v-if="formError" class="rq-notice rq-notice-danger" role="alert">
        <Icon name="alert" :size="16" /> <span>{{ formError }}</span>
      </div>

      <div class="rq-form-actions">
        <RouterLink :to="{ name: 'proactive-achievements' }" class="btn btn-secondary">Отмена</RouterLink>
        <button type="submit" class="btn btn-primary" :disabled="submitting">
          {{ submitting ? 'Отправляем…' : 'Отправить на проверку' }}
        </button>
      </div>
    </form>
  </div>
</template>

<style scoped>
.rq-form-section > .field {
  min-width: 0;
}

.pa-achievement-field,
.pa-achievement-date {
  width: 100%;
  justify-self: start;
}

.pa-achievement-field {
  max-width: 720px;
}

.pa-achievement-date {
  max-width: 200px;
}

:deep(.select-menu-value) {
  white-space: normal;
  overflow-wrap: anywhere;
}
</style>
