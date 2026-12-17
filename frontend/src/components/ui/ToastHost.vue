<script setup lang="ts">
import { useToast } from '@/composables/useToast'
import Icon from '@/components/Icon.vue'

const { toasts, dismiss } = useToast()

const icons: Record<string, string> = {
  success: 'home',
  error: 'bell',
  info: 'list',
}
</script>

<template>
  <Teleport to="body">
    <div class="toast-host" role="status" aria-live="polite">
      <TransitionGroup name="toast">
        <div v-for="t in toasts" :key="t.id" class="toast" :class="`toast-${t.kind}`">
          <Icon :name="icons[t.kind]" :size="18" />
          <span class="toast-message">{{ t.message }}</span>
          <button class="toast-close" type="button" aria-label="Закрыть" @click="dismiss(t.id)">×</button>
        </div>
      </TransitionGroup>
    </div>
  </Teleport>
</template>
