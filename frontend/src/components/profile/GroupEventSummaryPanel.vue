<script setup lang="ts">
import { computed } from 'vue'
import type { GroupEventSummary } from '@/api/eventActivity'
import { formatDate } from '@/utils/datetime'
const props = defineProps<{ summary: GroupEventSummary }>()
const newsLink = computed(() => {
  try { const url = new URL(props.summary.news_url); return ['https:', 'http:'].includes(url.protocol) ? url.href : '' } catch { return '' }
})
function reportLink(value: string) {
  try { const url = new URL(value); return url.protocol === 'https:' && url.hostname === 'cloud.mirea.ru' && !url.username && !url.password ? url.href : '' } catch { return '' }
}
</script>
<template>
  <section class="panel">
    <p class="table-note">Сведения, участники и подтверждения кураторской работы для этой учебной группы.</p>
    <h1>{{ summary.title }}</h1>
    <p>{{ formatDate(summary.date) }} · {{ summary.event_type }} · {{ summary.level_title }}</p>
    <p><RouterLink :to="`/structure/groups/${summary.group_id}`" class="table-link">{{ summary.group_title }}</RouterLink> · Участников: {{ summary.participant_count }} / {{ summary.group_total }}</p>
    <p v-if="summary.venue">Место: {{ summary.venue }}</p>
    <p v-if="summary.responsible_name">Ответственный: {{ summary.responsible_name }}</p>
    <p v-if="newsLink" class="news-reference">Краткая характеристика проведённого мероприятия приведена в новости на сайте РТУ МИРЭА — <a :href="newsLink" target="_blank" rel="noopener noreferrer" class="table-link">{{ summary.news_url }}</a></p>
    <section v-if="summary.confirmations?.length" class="confirmations">
      <h2>Подтверждения по пункту 6.2.6</h2>
      <template v-for="report in summary.confirmations" :key="`${report.curator_id}:${report.url}`">
        <a v-if="reportLink(report.url)" :href="reportLink(report.url)" target="_blank" rel="noopener noreferrer" class="table-link" :title="report.filename">Скачать служебную записку</a>
      </template>
    </section>
    <h2>Участники из группы {{ summary.group_title }}</h2>
    <ul v-if="summary.participants.length"><li v-for="student in summary.participants" :key="student.profile_id ?? student.full_name"><RouterLink v-if="student.profile_id" :to="`/structure/students/${student.profile_id}`" class="table-link">{{ student.full_name }}</RouterLink><span v-else>{{ student.full_name }}</span></li></ul>
    <p v-else class="table-note">Участники этой группы не указаны.</p>
  </section>
</template>
<style scoped>
h1, .news-reference, .table-link { overflow-wrap: anywhere; }
.confirmations { display: flex; flex-direction: column; align-items: flex-start; gap: 8px; margin: 20px 0; }
.confirmations h2 { margin: 0 0 4px; }
</style>
