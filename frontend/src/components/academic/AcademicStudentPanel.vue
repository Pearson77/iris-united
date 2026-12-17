<script setup lang="ts">
import { onUnmounted, ref, watch } from 'vue'
import { fetchStudentAcademicStatistics, type AcademicStudentStatistics } from '@/api/academicStatistics'
import { academicValue } from '@/utils/academicStatistics'
import { formatDate } from '@/utils/datetime'
import ErrorBanner from '@/components/ErrorBanner.vue'
import AcademicMethodology from './AcademicMethodology.vue'

const props = defineProps<{ profileId: number }>()
const data = ref<AcademicStudentStatistics | null>(null)
const loading = ref(false)
const error = ref('')
let request = 0
async function load() {
  const token = ++request
  const profileId = props.profileId
  data.value = null
  loading.value = true
  error.value = ''
  try {
    const result = await fetchStudentAcademicStatistics(profileId)
    if (token === request) data.value = result
  } catch (e) {
    if (token === request) error.value = e instanceof Error ? e.message : 'Не удалось загрузить успеваемость'
  } finally {
    if (token === request) loading.value = false
  }
}
watch(() => props.profileId, load, { immediate: true })
onUnmounted(() => { request++ })
</script>

<template>
  <div class="academic-student-panel">
    <h3 class="profile-section-title">Успеваемость и инициативность</h3>
    <p v-if="loading" class="table-note" role="status">Загрузка успеваемости…</p>
    <ErrorBanner v-else-if="error" :message="error" @retry="load" />
    <template v-else-if="data">
      <p class="table-note">Бонусы за инициативность за всё время: {{ academicValue(data.initiative_points) }}</p>
      <p v-if="!data.items.length" class="table-note">Нет данных об успеваемости.</p>
      <section v-for="item in data.items" :key="item.study_group_id" class="academic-study-group">
        <h4>{{ item.study_group_title }}</h4>
        <p class="table-note">Данные на {{ formatDate(item.report_date) }}</p>
        <dl class="detail-grid">
          <div><dt>Посещаемость</dt><dd>{{ academicValue(item.attendance_percent, true) }}</dd></div>
          <div><dt>Баллы за посещение</dt><dd>{{ academicValue(item.attendance_points) }}</dd></div>
          <div><dt>Средний БРС</dt><dd>{{ academicValue(item.average_brs) }}</dd></div>
        </dl>
      </section>
      <AcademicMethodology :methodology="data.methodology" />
    </template>
  </div>
</template>

<style scoped>
.academic-student-panel { margin-top: 24px; }
.academic-study-group + .academic-study-group { margin-top: 20px; }
h4 { margin: 0; }
</style>
