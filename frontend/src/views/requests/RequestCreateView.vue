<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { createRequest, getRequestTypes, type RequestTypeInfo } from '@/api/requests'
import { getPrizeCatalog, type PrizeCatalog } from '@/api/proactive'
import { HttpError } from '@/api/errors'
import { useToast } from '@/composables/useToast'
import PageHeader from '@/components/ui/PageHeader.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import { formatSize, plural } from './requestFormat'
import './requests.css'

const route = useRoute()
const router = useRouter()
const toast = useToast()

const types = ref<RequestTypeInfo[]>([])
const maxFiles = ref(10)
const maxBytes = ref(15 * 1024 * 1024)
const loading = ref(true)
const loadError = ref('')

const selectedCode = ref('')
const selected = computed(() => types.value.find((item) => item.code === selectedCode.value) ?? null)
const typeOptions = computed<SelectOption<string>[]>(() => [
  ...(selectedCode.value ? [] : [{ value: '', label: 'Выберите вид заявки' }]),
  ...types.value.map((item) => ({ value: item.code, label: item.title })),
])

const title = ref('')
const values = reactive<Record<string, string>>({})
// Числовое поле через v-model кладёт число, а не строку — читаем всё как текст.
function text(code: string): string {
  return String(values[code] ?? '').trim()
}

interface Picked {
  key: string
  file: File
  preview: string
}
const picked = ref<Picked[]>([])
const fileInput = ref<HTMLInputElement | null>(null)
const dragDepth = ref(0)

const submitting = ref(false)
const formError = ref('')

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const response = await getRequestTypes()
    types.value = response.items
    maxFiles.value = response.max_attachments
    maxBytes.value = response.max_attachment_bytes
    // Пришли из каталога призов (`?type=prize_exchange&prize_id=3`) — сразу
    // нужная форма. Вид один — тоже сразу его форма, без выбора из одного.
    const wanted = typeof route.query.type === 'string' ? route.query.type : ''
    if (types.value.some((item) => item.code === wanted)) selectedCode.value = wanted
    else if (types.value.length === 1) selectedCode.value = types.value[0].code
  } catch (err) {
    loadError.value = err instanceof HttpError ? err.message : 'Не удалось загрузить виды заявок'
  } finally {
    loading.value = false
  }
}

onMounted(load)

watch(selected, (current) => {
  formError.value = ''
  for (const key of Object.keys(values)) delete values[key]
  for (const field of current?.fields ?? []) {
    const fromQuery = current?.code === route.query.type ? route.query[field.code] : undefined
    values[field.code] =
      typeof fromQuery === 'string' ? fromQuery
      : field.kind === 'number' && field.min_value != null ? String(field.min_value)
      : ''
  }
  clearFiles()
  if (current?.fields.some((field) => field.kind === 'prize')) void loadPrizes()
})

// --- Приз из каталога «Инициативного студента» ---
const catalog = ref<PrizeCatalog | null>(null)
const catalogError = ref('')
const prizeField = computed(() => selected.value?.fields.find((field) => field.kind === 'prize') ?? null)
const quantityField = computed(
  () => selected.value?.fields.find((field) => field.kind === 'number' && field.code === 'quantity') ?? null,
)
const prizeOptions = computed<SelectOption<string>[]>(() => [
  { value: '', label: 'Выберите приз' },
  ...(catalog.value?.items ?? [])
    .filter((item) => item.in_stock || String(item.id) === values[prizeField.value?.code ?? ''])
    .map((item) => ({
      value: String(item.id),
      label: `${item.title} — ${item.price} б.${item.in_stock ? '' : ' (нет в наличии)'}`,
    })),
])
const chosenPrize = computed(() => {
  const code = prizeField.value ? text(prizeField.value.code) : ''
  return catalog.value?.items.find((item) => String(item.id) === code) ?? null
})
const exchangeCost = computed(() => {
  if (!chosenPrize.value) return 0
  const quantity = Number(quantityField.value ? text(quantityField.value.code) : 1) || 1
  return chosenPrize.value.price * quantity
})
const notEnoughPoints = computed(
  () => catalog.value?.available != null && exchangeCost.value > catalog.value.available,
)

async function loadPrizes() {
  catalogError.value = ''
  try {
    catalog.value = await getPrizeCatalog()
  } catch (err) {
    catalogError.value = err instanceof HttpError ? err.message : 'Не удалось загрузить каталог призов'
  }
}

const acceptAttr = computed(() => selected.value?.attachments.content_types.join(',') ?? '')
const maxMb = computed(() => Math.round(maxBytes.value / (1024 * 1024)))

function addFiles(list: FileList | File[] | null) {
  if (!list || !selected.value) return
  const allowed = selected.value.attachments.content_types
  const rejected: string[] = []
  for (const file of Array.from(list)) {
    if (picked.value.length >= maxFiles.value) {
      toast.error(`Не больше ${maxFiles.value} ${plural(maxFiles.value, 'файла', 'файлов', 'файлов')} в заявке`)
      break
    }
    if (!allowed.includes(file.type)) {
      rejected.push(`«${file.name}»: подходят только JPEG и PNG`)
      continue
    }
    if (file.size > maxBytes.value) {
      rejected.push(`«${file.name}» больше ${maxMb.value} МБ`)
      continue
    }
    picked.value.push({
      key: `${file.name}-${file.size}-${file.lastModified}-${Math.random()}`,
      file,
      preview: URL.createObjectURL(file),
    })
  }
  if (rejected.length) toast.error(rejected.join('\n'))
}

function onPick(event: Event) {
  const input = event.target as HTMLInputElement
  addFiles(input.files)
  input.value = ''
}

function onDrop(event: DragEvent) {
  dragDepth.value = 0
  addFiles(event.dataTransfer?.files ?? null)
}

function removeFile(key: string) {
  const index = picked.value.findIndex((item) => item.key === key)
  if (index < 0) return
  URL.revokeObjectURL(picked.value[index].preview)
  picked.value.splice(index, 1)
}

function clearFiles() {
  for (const item of picked.value) URL.revokeObjectURL(item.preview)
  picked.value = []
}

onBeforeUnmount(clearFiles)

const totalSize = computed(() => picked.value.reduce((sum, item) => sum + item.file.size, 0))

function validate(): string {
  const current = selected.value
  if (!current) return 'Выберите вид заявки'
  if (!current.auto_title && !title.value.trim()) return `Заполните поле «${current.title_label}»`
  for (const field of current.fields) {
    if (field.required && !text(field.code)) return `Заполните поле «${field.title}»`
    if (field.kind === 'number' && text(field.code)) {
      const number = Number(text(field.code))
      if (!Number.isInteger(number)) return `«${field.title}» — целое число`
      if (field.min_value != null && number < field.min_value) return `«${field.title}» — не меньше ${field.min_value}`
      if (field.max_value != null && number > field.max_value) return `«${field.title}» — не больше ${field.max_value}`
    }
  }
  if (notEnoughPoints.value) return 'Не хватает баллов на этот обмен'
  if (current.attachments.required && !picked.value.length) {
    return `Приложите файлы: «${current.attachments.title}»`
  }
  return ''
}

async function submit() {
  if (submitting.value || !selected.value) return
  formError.value = validate()
  if (formError.value) return
  submitting.value = true
  try {
    const created = await createRequest(
      selected.value.code,
      title.value.trim(),
      Object.fromEntries(Object.keys(values).map((code) => [code, text(code)])),
      picked.value.map((item) => item.file),
    )
    toast.success(`Заявка № ${created.id} подана`)
    clearFiles()
    await router.replace({ name: 'request-detail', params: { id: created.id } })
  } catch (err) {
    formError.value = err instanceof HttpError ? err.message : 'Не удалось подать заявку'
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div class="page">
    <PageHeader
      title="Новая заявка"
      description="Номер заявки и решение по ней придут в MAX или Telegram."
    />

    <ErrorBanner v-if="loadError" :message="loadError" @retry="load" />

    <div v-if="loading" class="rq-card rq-muted">Загружаем виды заявок…</div>

    <form v-else-if="types.length" class="rq-card rq-form" novalidate @submit.prevent="submit">
      <section class="rq-form-section">
        <label class="field">
          <span class="field-label">Вид заявки <span class="rq-required">*</span></span>
          <SelectMenu v-model="selectedCode" :options="typeOptions" aria-label="Вид заявки" />
        </label>
        <p v-if="selected" class="rq-type-note">
          <Icon name="megaphone" :size="16" />
          <span>{{ selected.description }}</span>
        </p>
      </section>

      <template v-if="selected">
        <section class="rq-form-section">
          <label v-if="!selected.auto_title" class="field">
            <span class="field-label">{{ selected.title_label }} <span class="rq-required">*</span></span>
            <input
              v-model="title"
              class="input"
              type="text"
              :maxlength="selected.title_max_length"
              :placeholder="`Например: «День открытых дверей института»`"
              required
            />
          </label>

          <label v-for="field in selected.fields" :key="field.code" class="field">
            <span class="field-label">
              {{ field.title }} <span v-if="field.required" class="rq-required">*</span>
            </span>
            <SelectMenu v-if="field.kind === 'select'" v-model="values[field.code]"
              :options="field.options ?? []" :aria-label="field.title" />
            <template v-else-if="field.kind === 'prize'">
              <SelectMenu v-model="values[field.code]" :options="prizeOptions" :aria-label="field.title" />
              <span v-if="catalogError" class="rq-counter rq-text-danger">{{ catalogError }}</span>
              <span v-else-if="catalog && !catalog.items.length" class="rq-counter">В каталоге пока нет призов</span>
            </template>
            <input
              v-else-if="field.kind === 'number'"
              v-model="values[field.code]"
              class="input rq-number"
              type="number"
              inputmode="numeric"
              :min="field.min_value"
              :max="field.max_value"
              step="1"
              :required="field.required"
            />
            <textarea
              v-else-if="field.kind === 'textarea'"
              v-model="values[field.code]"
              class="textarea"
              rows="10"
              :maxlength="field.max_length || undefined"
              :required="field.required"
            />
            <input
              v-else
              v-model="values[field.code]"
              class="input"
              type="text"
              :maxlength="field.max_length || undefined"
              :required="field.required"
            />
            <span v-if="field.max_length && field.kind === 'textarea'" class="rq-counter">
              {{ (values[field.code] ?? '').length }} / {{ field.max_length }}
            </span>
          </label>
        </section>

        <section v-if="selected.reserves_points" class="rq-form-section">
          <div class="rq-points" :class="{ 'rq-points-short': notEnoughPoints }" aria-live="polite">
            <div>
              <span class="rq-muted rq-small">Стоимость</span>
              <strong>{{ exchangeCost }} б.</strong>
            </div>
            <div>
              <span class="rq-muted rq-small">Доступно</span>
              <strong>{{ catalog?.available ?? '—' }} б.</strong>
            </div>
            <p class="rq-small">
              <template v-if="notEnoughPoints">Баллов пока не хватает — выберите приз подешевле или меньшее количество.</template>
              <template v-else>Баллы зарезервируются сразу и спишутся, когда приз выдадут. При отмене заявки они вернутся.</template>
            </p>
          </div>
        </section>

        <section v-if="selected.attachments.allowed" class="rq-form-section">
          <div class="rq-section-head">
            <span class="field-label">
              {{ selected.attachments.title }}
              <span v-if="selected.attachments.required" class="rq-required">*</span>
            </span>
            <span v-if="picked.length" class="rq-muted rq-small">
              {{ picked.length }} из {{ maxFiles }} · {{ formatSize(totalSize) }}
            </span>
          </div>

          <!-- Вся область — одна кнопка: и щелчок, и перетаскивание. -->
          <label
            v-if="picked.length < maxFiles"
            class="rq-drop"
            :class="{ 'rq-drop-active': dragDepth > 0 }"
            @dragenter.prevent="dragDepth++"
            @dragover.prevent
            @dragleave.prevent="dragDepth = Math.max(0, dragDepth - 1)"
            @drop.prevent="onDrop"
          >
            <span class="rq-drop-icon"><Icon name="upload" :size="20" /></span>
            <span class="rq-drop-title">
              <span class="rq-drop-link">Выберите фото</span> или перетащите их сюда
            </span>
            <span class="rq-drop-hint">JPEG или PNG, до {{ maxMb }} МБ каждое, не больше {{ maxFiles }} штук</span>
            <input
              ref="fileInput"
              type="file"
              class="sr-only"
              multiple
              :accept="acceptAttr"
              @change="onPick"
            />
          </label>

          <ul v-if="picked.length" class="rq-previews">
            <li v-for="item in picked" :key="item.key" class="rq-preview">
              <img :src="item.preview" :alt="item.file.name" />
              <button
                type="button"
                class="rq-preview-remove"
                :aria-label="`Убрать ${item.file.name}`"
                @click="removeFile(item.key)"
              >
                <Icon name="x" :size="14" />
              </button>
              <span class="rq-preview-name" :title="item.file.name">{{ item.file.name }}</span>
            </li>
          </ul>
        </section>

        <div v-if="formError" class="rq-notice rq-notice-danger" role="alert">
          <Icon name="alert" :size="16" /> <span>{{ formError }}</span>
        </div>

        <div class="rq-form-actions">
          <RouterLink :to="{ name: 'requests' }" class="btn btn-secondary">Отмена</RouterLink>
          <button type="submit" class="btn btn-primary" :disabled="submitting">
            {{ submitting ? 'Отправляем…' : 'Подать заявку' }}
          </button>
        </div>
      </template>
    </form>
  </div>
</template>
