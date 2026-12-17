<script setup lang="ts">
import StatusPage from '@/components/ui/StatusPage.vue'
</script>

<template>
  <StatusPage
    :code="502"
    title="Сервер временно недоступен, ведутся технические работы"
    description="Мы уже знаем о проблеме. Попробуйте обновить страницу через несколько минут."
    action="reload"
  />
</template>
