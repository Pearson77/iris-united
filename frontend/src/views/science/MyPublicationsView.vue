<script setup lang="ts">
import { onActivated, onMounted, ref } from 'vue'
import { listFound, type Identifiers, type PublicationList } from '@/api/science'
import PageHeader from '@/components/ui/PageHeader.vue'
import Icon from '@/components/Icon.vue'
import PublicationsBrowser from './PublicationsBrowser.vue'
import MyIdentifiersCard from './MyIdentifiersCard.vue'
import { plural } from './scienceFormat'
import '../requests/requests.css'
import './science.css'

// «Мои статьи»: статьи, где сотрудник среди авторов. Кнопка «Добавить статью»
// ведёт на отдельную страницу (в портале это было модальное окно).
const pending = ref(0)
const identifiersOpen = ref(false)
const total = ref<number | null>(null)
// Поиск работает и по ФИО; ORCID даёт более точное сопоставление.
const missingIds = ref(false)

async function loadPending() {
  try {
    pending.value = (await listFound({ mine: true, page_size: 1 })).total
  } catch {
    pending.value = 0
  }
}
onMounted(loadPending)
let activatedOnce = false
onActivated(() => {
  if (!activatedOnce) {
    activatedOnce = true
    return
  }
  void loadPending()
})

function onPublications(data: PublicationList) {
  total.value = data.total
}

function onIdentifiers(ids: Identifiers) {
  missingIds.value = !ids.orcid
}
</script>

<template>
  <div class="page">
    <PageHeader
      title="Мои статьи"
      description="Статьи, в которых вы среди авторов. Найденные поиском появятся здесь после вашего подтверждения."
    >
      <template #title-tag>
        <span v-if="total" class="badge-inactive">{{ total }}</span>
      </template>
      <template #actions>
        <RouterLink :to="{ name: 'science-add' }" class="btn btn-primary">
          <Icon name="plus" :size="16" /> Добавить статью
        </RouterLink>
      </template>
    </PageHeader>

    <RouterLink v-if="pending" :to="{ name: 'science-found' }" class="rq-notice rq-notice-success">
      <Icon name="check-circle" :size="16" />
      <span>
        {{ pending }} {{ plural(pending, 'найденная статья ждёт', 'найденные статьи ждут', 'найденных статей ждут') }}
        вашего подтверждения — перейти к «Найденным статьям»
      </span>
    </RouterLink>

    <section class="rq-card sc-identifiers-card">
      <details class="sc-identifiers" :open="identifiersOpen" @toggle="identifiersOpen = ($event.target as HTMLDetailsElement).open">
        <summary class="sc-identifiers-summary">
          <span class="sc-identifiers-heading">
            <Icon name="chevron-down" :size="18" class="sc-identifiers-chevron" />
            <span>Мои научные идентификаторы</span>
          </span>
          <span v-if="missingIds" class="sc-muted sc-small">ORCID не указан</span>
        </summary>
        <MyIdentifiersCard @loaded="onIdentifiers" />
      </details>
    </section>

    <PublicationsBrowser
      mode="mine"
      @loaded="onPublications"
      empty-message="Статей пока нет. Добавьте статью или укажите ORCID — поиск найдёт ваши работы."
    />
  </div>
</template>
