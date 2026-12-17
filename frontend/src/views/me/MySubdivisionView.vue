<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { fetchMyProfile, type Profile } from '@/api/profiles'
import { subdivisionTypeLabel } from '@/api/subdivisions'
import PageHeader from '@/components/ui/PageHeader.vue'
import Skeleton from '@/components/ui/Skeleton.vue'
import EmptyState from '@/components/EmptyState.vue'

const profile = ref<Profile | null>(null)
const loading = ref(true)

const subdivisions = computed(() => profile.value?.subdivisions ?? [])

async function load() {
  loading.value = true
  try {
    profile.value = await fetchMyProfile()
  } finally {
    loading.value = false
  }
}

onMounted(load)
</script>

<template>
  <div class="page">
    <PageHeader title="Моё подразделение" description="Подразделения, к которым вы относитесь." />
    <Skeleton v-if="loading" variant="table" :rows="3" />
    <EmptyState v-else-if="!subdivisions.length" message="Подразделения не назначены" />
    <div v-else class="card-grid">
      <RouterLink
        v-for="s in subdivisions"
        :key="s.id"
        :to="`/directory/directions?sub=${s.id}`"
        class="panel link-card"
      >
        <h3>{{ s.name }}</h3>
        <p class="table-note">{{ subdivisionTypeLabel(s.type) }}</p>
      </RouterLink>
    </div>
  </div>
</template>
