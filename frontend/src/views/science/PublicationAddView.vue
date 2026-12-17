<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { createPublication, getScienceMeta, type Publication, type ScienceMeta } from '@/api/science'
import { HttpError } from '@/api/errors'
import PageHeader from '@/components/ui/PageHeader.vue'
import SelectMenu, { type SelectOption } from '@/components/ui/SelectMenu.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import '../requests/requests.css'
import './science.css'

// «Добавить статью» — отдельная страница вместо модального окна портала.
// Поля и логика те же: достаточно названия, DOI или библиографической ссылки;
// «Нет в открытых источниках» раскрывает все поля сразу. По DOI CrossRef
// потом дополнит пустые выходные данные.
const router = useRouter()

const meta = ref<ScienceMeta | null>(null)
const loadError = ref('')
const title = ref('')
const doi = ref('')
const authors = ref('')
const journal = ref('')
const year = ref('')
const publicationType = ref('')
const dbs = ref<string[]>([])
const customIdx = ref('')
const citation = ref('')
const details = ref('')
const noSource = ref(false)
const more = ref(false)
const submitting = ref(false)
const formError = ref('')
const done = ref<Publication | null>(null)

const showAll = computed(() => noSource.value || more.value)
const canSave = computed(() => Boolean(title.value.trim() || doi.value.trim() || citation.value.trim()))
const typeOptions = computed<SelectOption<string>[]>(() => [
  { value: '', label: 'Уточню позже' },
  ...(meta.value?.publication_types ?? []).map((t) => ({ value: t.code, label: t.title })),
])
const databases = computed(() => (meta.value?.indexing_databases ?? []).filter((d) => d.code !== 'WHITE_LIST'))

async function load() {
  loadError.value = ''
  try {
    meta.value = await getScienceMeta()
  } catch (err) {
    loadError.value = err instanceof HttpError ? err.message : 'Не удалось загрузить справочники'
  }
}
onMounted(load)

function toggleDb(code: string) {
  dbs.value = dbs.value.includes(code) ? dbs.value.filter((c) => c !== code) : [...dbs.value, code]
}

function onYear(event: Event) {
  year.value = (event.target as HTMLInputElement).value.replace(/\D/g, '').slice(0, 4)
}

function reset() {
  title.value = ''
  doi.value = ''
  authors.value = ''
  journal.value = ''
  year.value = ''
  publicationType.value = ''
  dbs.value = []
  customIdx.value = ''
  citation.value = ''
  details.value = ''
  noSource.value = false
  more.value = false
  formError.value = ''
  done.value = null
}

async function submit() {
  if (submitting.value) return
  formError.value = ''
  if (!canSave.value) {
    formError.value = 'Укажите хотя бы название, DOI или библиографическую ссылку.'
    return
  }
  const cleanDoi = doi.value.trim().replace(/^https?:\/\/(?:dx\.)?doi\.org\//i, '')
  if (!noSource.value && cleanDoi && !/^10\.\d{4,9}\/\S+$/i.test(cleanDoi)) {
    formError.value = 'Укажите DOI в виде 10.1234/название или ссылку https://doi.org/…'
    return
  }
  submitting.value = true
  try {
    done.value = await createPublication({
      title: title.value.trim(),
      doi: noSource.value ? '' : cleanDoi,
      authors: authors.value.trim(),
      journal: journal.value.trim(),
      year: /^\d{4}$/.test(year.value) ? Number(year.value) : null,
      publication_type: publicationType.value,
      indexing: [...dbs.value, ...(customIdx.value.trim() ? [customIdx.value.trim()] : [])],
      full_citation: citation.value.trim(),
      annotation: details.value.trim(),
    })
  } catch (err) {
    formError.value = err instanceof HttpError ? err.message : 'Не удалось сохранить статью'
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div class="page">
    <PageHeader
      title="Добавить статью"
      description="Укажите название и, если есть, DOI. Статья сразу появится в «Моих статьях»; OpenAlex, CrossRef, ORCID и CyberLeninka проверят заполненные поля и дополнят данные при точном совпадении."
    />

    <ErrorBanner v-if="loadError" :message="loadError" @retry="load" />

    <section v-if="done" class="rq-card sc-success">
      <span class="sc-success-icon"><Icon name="check-circle" :size="26" /></span>
      <h2 class="rq-card-title">Статья добавлена</h2>
      <p class="rq-hint">
        «{{ done.title }}» уже в «Моих статьях».
        <span> Фоновый поиск по заполненным полям запущен, включая CyberLeninka.</span>
      </p>
      <div class="action-row">
        <button type="button" class="btn btn-secondary" @click="reset">
          <Icon name="plus" :size="16" /> Добавить ещё
        </button>
        <RouterLink :to="{ name: 'science-publication', params: { id: done.id } }" class="btn btn-secondary">
          Открыть статью
        </RouterLink>
        <button type="button" class="btn btn-primary" @click="router.push({ name: 'science-mine' })">Готово</button>
      </div>
    </section>

    <form v-else class="rq-card rq-form" novalidate @submit.prevent="submit">
      <section class="rq-form-section">
        <label class="field">
          <span class="field-label">Название публикации</span>
          <textarea
            v-model="title"
            class="textarea"
            rows="2"
            maxlength="1000"
            placeholder="Например: Численные методы решения краевых задач…"
          />
          <span class="rq-hint">Укажите точное название: так проще найти запись в источнике.</span>
        </label>

        <label v-if="!noSource" class="field">
          <span class="field-label">DOI</span>
          <input v-model="doi" class="input sc-mono" type="text" maxlength="200" placeholder="10.32362/2500-316x-…" />
          <span class="rq-hint">Постоянный идентификатор статьи. По нему CrossRef дополнит журнал и выходные данные.</span>
        </label>

        <label class="checkbox-label">
          <input v-model="noSource" type="checkbox" />
          <span>
            <strong>Нет в открытых источниках (пока)</strong>
            <span class="rq-hint" style="display: block">Данные никто не дополнит — заполните поля ниже сами.</span>
          </span>
        </label>

        <label class="field">
          <span class="field-label">Авторы</span>
          <input v-model="authors" class="input" type="text" maxlength="500" placeholder="Иванов И.И., Петров П.П." />
          <span class="rq-hint">Оставьте пустым — подставим вас.</span>
        </label>

        <button v-if="!noSource" type="button" class="btn btn-ghost btn-sm" :aria-expanded="more" @click="more = !more">
          <Icon name="chevron-down" :size="16" /> {{ more ? 'Свернуть' : 'Подробнее (необязательно)' }}
        </button>
      </section>

      <section v-if="showAll" class="rq-form-section">
        <label v-if="noSource" class="field">
          <span class="field-label">Подробности</span>
          <textarea
            v-model="details"
            class="textarea"
            rows="3"
            maxlength="5000"
            placeholder="Кратко о работе, выходные данные, соавторы…"
          />
          <span class="rq-hint">Перенесите аннотацию и выходные данные из вашей публикации.</span>
        </label>
        <label class="field">
          <span class="field-label">Журнал / источник</span>
          <input v-model="journal" class="input" type="text" maxlength="500" placeholder="Название журнала или сборника" />
        </label>
        <div class="sc-filters">
          <label class="field">
            <span class="field-label">Год</span>
            <input :value="year" class="input" inputmode="numeric" maxlength="4" placeholder="2026" @input="onYear" />
          </label>
          <label class="field">
            <span class="field-label">Тип</span>
            <SelectMenu v-model="publicationType" :options="typeOptions" aria-label="Тип публикации" />
          </label>
        </div>
        <div class="field">
          <span class="field-label">Индексация</span>
          <div class="sc-db-toggles">
            <button
              v-for="d in databases"
              :key="d.code"
              type="button"
              class="btn btn-secondary btn-sm sc-db-toggle"
              :aria-pressed="dbs.includes(d.code)"
              @click="toggleDb(d.code)"
            >{{ d.title }}</button>
          </div>
          <input v-model="customIdx" class="input" type="text" maxlength="40" placeholder="Своя база (если нет в списке)" />
        </div>
        <label class="field">
          <span class="field-label">Библиографическая ссылка</span>
          <textarea v-model="citation" class="textarea" rows="2" maxlength="5000" placeholder="Полная ссылка по ГОСТ…" />
          <span class="rq-hint">Готовую ссылку можно сохранить здесь. Остальные поля проверьте отдельно.</span>
        </label>
      </section>

      <div v-if="formError" class="rq-notice rq-notice-danger" role="alert">
        <Icon name="alert" :size="16" /> <span>{{ formError }}</span>
      </div>

      <div class="rq-form-actions">
        <RouterLink :to="{ name: 'science-mine' }" class="btn btn-secondary">Отмена</RouterLink>
        <button type="submit" class="btn btn-primary" :disabled="submitting || !canSave">
          {{ submitting ? 'Сохраняем…' : 'Сохранить статью' }}
        </button>
      </div>
    </form>
  </div>
</template>
