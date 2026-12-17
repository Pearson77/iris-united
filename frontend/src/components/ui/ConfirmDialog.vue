<script setup lang="ts">
import { useConfirmHost } from '@/composables/useConfirm'

const { state, accept, cancel } = useConfirmHost()
</script>

<template>
  <Teleport to="body">
    <div v-if="state.open" class="modal-overlay confirm-overlay" @click.self="cancel">
      <section
        class="modal-panel confirm-panel"
        role="alertdialog"
        aria-modal="true"
        :aria-label="state.title"
      >
        <h3 class="modal-title">{{ state.title }}</h3>
        <p class="confirm-message">{{ state.message }}</p>
        <div class="action-row confirm-actions">
          <button class="btn btn-secondary" type="button" @click="cancel">{{ state.cancelLabel }}</button>
          <button
            class="btn"
            :class="state.danger ? 'btn-danger' : 'btn-primary'"
            type="button"
            autofocus
            @click="accept"
          >
            {{ state.confirmLabel }}
          </button>
        </div>
      </section>
    </div>
  </Teleport>
</template>
