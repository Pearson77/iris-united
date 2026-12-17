<script setup lang="ts">
import { ref } from 'vue'
import { useAuthStore } from '@/stores/auth'
import type { PublicationList } from '@/api/science'
import PageHeader from '@/components/ui/PageHeader.vue'
import PublicationsBrowser from './PublicationsBrowser.vue'
import '../requests/requests.css'
import './science.css'

// «Все статьи»: статьи сотрудников своей области — подразделения у руководства
// кафедры или лаборатории, всего института у дирекции. От новых к старым.
const auth = useAuthStore()
const total = ref<number | null>(null)
const description = auth.can('science.publications.view.global')
  ? 'Все подтверждённые статьи сотрудников института, от новых к старым.'
  : 'Подтверждённые статьи сотрудников ваших подразделений, от новых к старым.'

function onLoaded(list: PublicationList) {
  total.value = list.total
}
</script>

<template>
  <div class="page">
    <PageHeader title="Все статьи" :description="description">
      <template #title-tag>
        <span v-if="total" class="badge-inactive">{{ total }}</span>
      </template>
    </PageHeader>

    <PublicationsBrowser
      mode="all"
      empty-message="Подтверждённых статей пока нет. Запустите «Поиск статей» или дождитесь, пока сотрудники добавят свои."
      @loaded="onLoaded"
    />
  </div>
</template>
