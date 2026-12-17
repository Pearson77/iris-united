<script setup lang="ts">
import { onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
const route = useRoute()
const router = useRouter()
onMounted(() => router.replace({ path: `/structure/students/${route.params.id}`, query: { ...route.query, tab: 'initiative' } }))
</script>
<template><p>Открываем профиль студента…</p></template>
