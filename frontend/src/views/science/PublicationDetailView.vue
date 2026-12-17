<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { deletePublication, getPublication, type Publication } from '@/api/science'
import { HttpError } from '@/api/errors'
import { useAuthStore } from '@/stores/auth'
import { useConfirm } from '@/composables/useConfirm'
import { useToast } from '@/composables/useToast'
import PageHeader from '@/components/ui/PageHeader.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import { doiUrl, formatDate, pages } from './scienceFormat'
import '../requests/requests.css'
import './science.css'

// Карточка статьи (бывш. окно PublicationDetailDialog портала).
const route = useRoute()
const router = useRouter()
const auth = useAuthStore()
const { confirm } = useConfirm()
const toast = useToast()

const pub = ref<Publication | null>(null)
const error = ref('')
const deleting = ref(false)

const id = computed(() => Number(route.params.id))
const isAuthor = computed(() => pub.value?.staff_authors.some((a) => a.profile_id === auth.profileId) ?? false)
const coAuthored = computed(() => isAuthor.value && (pub.value?.staff_authors.length ?? 0) > 1)

async function load() {
  error.value = ''
  try {
    pub.value = await getPublication(id.value)
  } catch (err) {
    error.value = err instanceof HttpError ? err.message : 'Не удалось загрузить статью'
  }
}
onMounted(load)
watch(id, load)

async function remove() {
  if (!pub.value) return
  const ok = await confirm({
    title: coAuthored.value ? 'Убрать себя из авторов?' : 'Удалить статью?',
    message: coAuthored.value
      ? 'Статья останется у соавторов-сотрудников, но пропадёт из ваших статей.'
      : 'Статья пропадёт из «Моих статей» и «Всех статей».',
    confirmLabel: coAuthored.value ? 'Убрать' : 'Удалить',
    danger: true,
  })
  if (!ok) return
  deleting.value = true
  try {
    await deletePublication(pub.value.id)
    toast.success(coAuthored.value ? 'Вы убраны из авторов' : 'Статья удалена')
    router.push({ name: route.name === 'science-all-publication' ? 'science-all' : 'science-mine' })
  } catch (err) {
    toast.error(err instanceof HttpError ? err.message : 'Не удалось удалить статью')
  } finally {
    deleting.value = false
  }
}
</script>

<template>
  <div class="page">
    <PageHeader :title="pub?.title ?? 'Статья'">
      <template #actions>
        <button v-if="pub?.can_delete" type="button" class="btn btn-danger" :disabled="deleting" @click="remove">
          <Icon name="trash" :size="16" /> {{ coAuthored ? 'Убрать себя из авторов' : 'Удалить' }}
        </button>
      </template>
    </PageHeader>

    <ErrorBanner v-if="error" :message="error" @retry="load" />

    <section v-if="pub" class="rq-card">
      <div v-if="pub.indexing.length || pub.needs_review" class="sc-pills" style="margin: 0 0 14px">
        <span v-for="idx in pub.indexing" :key="idx.code" class="sc-pill">{{ idx.title }}</span>
        <span v-if="pub.needs_review" class="sc-warning"><Icon name="alert" :size="14" /> требует уточнения</span>
      </div>
      <dl class="sc-facts">
        <template v-if="pub.title_en"><dt>Название (англ.)</dt><dd>{{ pub.title_en }}</dd></template>
        <dt>Авторы</dt><dd>{{ pub.authors || '—' }}</dd>
        <dt>Сотрудники института</dt>
        <dd>
          <template v-for="(a, index) in pub.staff_authors" :key="a.profile_id">
            <span v-if="index">, </span>{{ a.full_name }}
          </template>
          <template v-if="!pub.staff_authors.length">—</template>
        </dd>
        <dt>Тип</dt><dd>{{ pub.publication_type_title }}</dd>
        <dt>Год</dt><dd>{{ pub.year ?? '—' }}</dd>
        <template v-if="pub.journal"><dt>Журнал / источник</dt><dd>{{ pub.journal }}</dd></template>
        <template v-if="pub.volume || pub.issue || pages(pub)">
          <dt>Выходные данные</dt>
          <dd>
            <span v-if="pub.volume">Т. {{ pub.volume }}</span><span v-if="pub.issue">, № {{ pub.issue }}</span><span v-if="pages(pub)">, с. {{ pages(pub) }}</span>
          </dd>
        </template>
        <template v-if="pub.publisher"><dt>Издатель</dt><dd>{{ pub.publisher }}</dd></template>
        <template v-if="pub.doi">
          <dt>DOI</dt>
          <dd><a class="sc-doi" :href="doiUrl(pub.doi)" target="_blank" rel="noopener noreferrer">{{ pub.doi }}</a></dd>
        </template>
        <template v-if="pub.issn"><dt>ISSN</dt><dd class="sc-mono">{{ pub.issn }}</dd></template>
        <template v-if="pub.isbn"><dt>ISBN</dt><dd class="sc-mono">{{ pub.isbn }}</dd></template>
        <template v-if="pub.full_citation"><dt>Библиографическая ссылка</dt><dd>{{ pub.full_citation }}</dd></template>
        <template v-if="pub.annotation"><dt>Подробности</dt><dd style="white-space: pre-wrap">{{ pub.annotation }}</dd></template>
        <dt>Источник</dt><dd>{{ pub.data_source_title }}</dd>
        <dt>Добавлена</dt><dd>{{ formatDate(pub.created_at) }}</dd>
      </dl>
    </section>
  </div>
</template>
