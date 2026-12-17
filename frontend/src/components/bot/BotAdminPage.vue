<script setup lang="ts">
import BotProfileCard from '@/components/bot/BotProfileCard.vue'
import BotWebhookCard from '@/components/bot/BotWebhookCard.vue'
import { CHANNEL_LABELS, type BotChannel } from '@/api/webhooks'

const props = defineProps<{ channel: BotChannel }>()
</script>

<template>
  <section class="stack">
    <header class="section-head">
      <h2>{{ CHANNEL_LABELS[props.channel] }}-бот</h2>
    </header>
    <BotProfileCard :channel="channel" />
    <BotWebhookCard :channel="channel" />
  </section>
</template>
