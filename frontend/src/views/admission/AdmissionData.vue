<script setup lang="ts">
import { ref } from 'vue'
import { useQuerySync } from '@/composables/useQuerySync'
import TabNav from '@/components/ui/TabNav.vue'
import SourcesView from '@/views/stats/SourcesView.vue'
import SiteUpdatesView from '@/views/stats/SiteUpdatesView.vue'

// Раздел «Данные» объединяет состояние источников и историю обновлений
// (раньше это были отдельные пункты меню). Выбранная вкладка хранится в URL.
const tab = ref('sources')
useQuerySync({ tab })

// Вкладки — общий TabNav приложения. Раньше здесь была своя разметка
// `.segment-tabs`, из-за которой раздел приёмной кампании переключался не так,
// как остальные страницы.
const TABS = [
  { key: 'sources', label: 'Состояние источников' },
  { key: 'updates', label: 'История обновлений' },
]
</script>

<template>
  <div class="page">
    <TabNav v-model="tab" :tabs="TABS" />

    <KeepAlive>
      <SourcesView v-if="tab === 'sources'" />
      <SiteUpdatesView v-else />
    </KeepAlive>
  </div>
</template>
