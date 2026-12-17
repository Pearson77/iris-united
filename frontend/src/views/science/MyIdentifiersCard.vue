<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { getMyIdentifiers, saveMyIdentifiers, type Identifiers } from '@/api/science'
import { HttpError } from '@/api/errors'
import { useToast } from '@/composables/useToast'
import Icon from '@/components/Icon.vue'

// ORCID запускает поиск; ResearchGate ID хранит ссылку на профиль автора.
const emit = defineEmits<{ (e: 'loaded', value: Identifiers): void }>()

const FIELDS: Array<{ key: keyof Identifiers; label: string; hint: string; placeholder: string }> = [
  { key: 'orcid', label: 'ORCID', hint: 'Идентификатор из адреса профиля на orcid.org', placeholder: '0000-0000-0000-0000' },
  { key: 'researchgate_id', label: 'ResearchGate ID', hint: 'Часть адреса после researchgate.net/profile/', placeholder: 'Ivan-Ivanov-3' },
]

const toast = useToast()
const form = ref<Identifiers | null>(null)
const saving = ref(false)
const error = ref('')

async function load() {
  error.value = ''
  try {
    form.value = await getMyIdentifiers()
    emit('loaded', form.value)
  } catch (err) {
    error.value = err instanceof HttpError ? err.message : 'Не удалось загрузить идентификаторы'
  }
}
onMounted(load)

async function save() {
  if (!form.value || saving.value) return
  error.value = ''
  saving.value = true
  try {
    const body: Identifiers = {
      ...form.value,
      orcid: form.value.orcid.trim(),
      researchgate_id: form.value.researchgate_id.trim(),
    }
    const saved = await saveMyIdentifiers(body)
    form.value = saved
    emit('loaded', saved)
    toast.success(saved.search_started ? 'Идентификаторы сохранены. Поиск по ORCID запущен.' : 'Идентификаторы сохранены.')
  } catch (err) {
    error.value = err instanceof HttpError ? err.message : 'Не удалось сохранить идентификаторы'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <form v-if="form" class="sc-identifiers-form" novalidate :aria-busy="saving" @submit.prevent="save">
    <p class="rq-hint">ORCID помогает точнее сопоставлять найденные статьи. При сохранении нового ORCID поиск запустится автоматически.</p>
    <div class="sc-ids">
      <div v-for="f in FIELDS" :key="f.key" class="sc-id-field">
        <label class="field-label" :for="`science-id-${f.key}`">{{ f.label }}</label>
        <input
          :id="`science-id-${f.key}`"
          v-model="form[f.key]"
          :name="f.key"
          class="input sc-mono"
          type="text"
          maxlength="100"
          autocomplete="off"
          autocapitalize="off"
          :spellcheck="false"
          :aria-describedby="`science-id-hint-${f.key}`"
          :placeholder="f.placeholder"
        />
        <span :id="`science-id-hint-${f.key}`" class="sc-id-hint">{{ f.hint }}</span>
      </div>
    </div>
    <div v-if="error" class="rq-notice rq-notice-danger" role="alert">
      <Icon name="alert" :size="16" /> <span>{{ error }}</span>
    </div>
    <div class="sc-identifiers-actions">
      <button type="submit" class="btn btn-primary" :disabled="saving">
        {{ saving ? 'Сохраняем…' : 'Сохранить идентификаторы' }}
      </button>
    </div>
  </form>
  <div v-else-if="error" class="rq-notice rq-notice-danger" role="alert">
    <Icon name="alert" :size="16" /> <span>{{ error }}</span>
    <button type="button" class="btn btn-secondary" @click="load">Повторить</button>
  </div>
  <p v-else class="rq-hint" role="status">Загружаем идентификаторы…</p>
</template>
