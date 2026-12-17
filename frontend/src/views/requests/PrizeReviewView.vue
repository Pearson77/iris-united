<script setup lang="ts">
import RequestsList from './RequestsList.vue'
</script>

<template>
  <RequestsList
    mode="review"
    review-type="prize_exchange"
    title="Обмен баллов на призы"
    description="Заявки студентов на призы «Инициативного студента». Баллы уже зарезервированы: выдайте приз и закройте заявку — баллы спишутся; при отмене они вернутся студенту."
  />
</template>
