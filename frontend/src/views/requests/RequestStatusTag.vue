<script setup lang="ts">
import { computed } from 'vue'
import type { RequestStatus } from '@/api/requests'

const props = defineProps<{ status: RequestStatus; title: string }>()

// «В ожидании» — серым: заявку ещё никто не открыл. «В работе» — акцентом,
// итог — зелёным или красным.
const badgeClass = computed(
  () =>
    ({
      pending: 'badge-inactive',
      in_progress: 'badge-scheduled',
      done: 'badge-pass',
      cancelled: 'badge-fail',
    })[props.status] ?? 'badge-inactive',
)
</script>

<template>
  <span :class="badgeClass">{{ title }}</span>
</template>
