<script setup lang="ts">
import { RouterView } from 'vue-router'
import { useTheme } from '@/composables/useTheme'
import { useScheme } from '@/composables/useScheme'
import ToastHost from '@/components/ui/ToastHost.vue'
import ConfirmDialog from '@/components/ui/ConfirmDialog.vue'

// App.vue — постоянный корень приложения. Оболочки (PortalLayout /
// ManagementLayout) и страница логина рендерятся как маршруты. Тема и цветовая
// схема ставятся здесь один раз, до первой отрисовки страницы, чтобы не было
// мигания (сам первый кадр закрывает инлайновый скрипт в index.html).
// Глобальные toast-уведомления и confirm-диалог живут здесь, поверх всего.
const { initTheme } = useTheme()
const { initScheme } = useScheme()
initTheme()
initScheme()
</script>

<template>
  <RouterView />
  <ToastHost />
  <ConfirmDialog />
</template>
