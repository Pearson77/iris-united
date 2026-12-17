<script setup lang="ts">
import type { AcademicMethodology } from '@/api/academicStatistics'
defineProps<{ methodology: AcademicMethodology }>()
</script>

<template>
  <details class="table-note academic-methodology">
    <summary>Как считаются показатели</summary>
    <p><strong>Посещаемость:</strong> {{ methodology.attendance_percent }}</p>
    <p><strong>Баллы за посещение:</strong> {{ methodology.attendance_points }}</p>
    <p><strong>Средний БРС:</strong> {{ methodology.average_brs }}</p>
    <p>«Нет данных» означает, что показатель отсутствует в источнике. Числовой ноль учитывается как ноль.</p>
    <p>Бонусы за инициативность показаны за всё время и не входят в БРС.</p>
  </details>
</template>

<style scoped>
.academic-methodology { margin-top: 16px; }
summary { cursor: pointer; }
p { margin: 8px 0 0; }
</style>
