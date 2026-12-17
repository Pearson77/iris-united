<script setup lang="ts">
import StatusPage from '@/components/ui/StatusPage.vue'
</script>

<template>
  <StatusPage
    :code="404"
    title="Не найдено"
    description="Адрес не существует или страница была перемещена. Проверьте ссылку."
    action="back"
  />
</template>
