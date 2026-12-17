<script setup lang="ts">
import StatusPage from '@/components/ui/StatusPage.vue'
</script>

<template>
  <StatusPage
    :code="403"
    title="Доступ запрещён"
    description="У вас нет прав на просмотр этой страницы. Если доступ нужен по работе, обратитесь к администратору портала."
    action="back"
  />
</template>
