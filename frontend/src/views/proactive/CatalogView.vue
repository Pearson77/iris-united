<script setup lang="ts">
import { computed, onActivated, onMounted, ref } from 'vue'
import { getPrizeCatalog, getProactiveMeta, type Prize, type PrizeCatalog, type ProactiveMeta } from '@/api/proactive'
import { HttpError } from '@/api/errors'
import PageHeader from '@/components/ui/PageHeader.vue'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'
import { pointsText } from './proactiveFormat'
import '../requests/requests.css'
import './proactive.css'

// Витрина призов. Сам обмен — заявка в разделе «Заявки»: кнопка «Обменять»
// открывает её форму с уже выбранным призом.
const meta = ref<ProactiveMeta | null>(null)
const catalog = ref<PrizeCatalog | null>(null)
const loading = ref(true)
const error = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    ;[meta.value, catalog.value] = await Promise.all([getProactiveMeta(), getPrizeCatalog()])
  } catch (err) {
    error.value = err instanceof HttpError ? err.message : 'Не удалось загрузить каталог'
  } finally {
    loading.value = false
  }
}

onMounted(load)
let activatedOnce = false
onActivated(() => {
  if (!activatedOnce) {
    activatedOnce = true
    return
  }
  void load()
})

const canExchange = computed(() => Boolean(meta.value?.can_participate && catalog.value?.exchange_open))

function affordable(prize: Prize): boolean {
  return catalog.value?.available != null && catalog.value.available >= prize.price
}

function exchangeLink(prize: Prize) {
  return { name: 'request-create', query: { type: 'prize_exchange', prize_id: String(prize.id), quantity: '1' } }
}
</script>

<template>
  <div class="page">
    <PageHeader
      title="Каталог призов"
      description="При подаче заявки баллы резервируются. Их спишут после выдачи приза. Цены в каталоге демонстрационные."
    >
      <template v-if="meta?.can_manage" #actions>
        <RouterLink :to="{ name: 'proactive-settings', query: { tab: 'prizes' } }" class="btn btn-secondary">
          <Icon name="edit" :size="16" /> Редактировать каталог
        </RouterLink>
      </template>
    </PageHeader>

    <ErrorBanner v-if="error" :message="error" @retry="load" />
    <div v-if="loading && !catalog" class="rq-card rq-muted">Загружаем каталог…</div>

    <template v-else-if="catalog">
      <div v-if="meta?.can_participate" class="rq-notice">
        <span v-if="catalog.exchange_open">
          Можно потратить: <strong>{{ pointsText(catalog.available ?? 0) }}</strong>.
        </span>
        <span v-else>Сейчас нет идущего семестра — обмен баллов закрыт.</span>
      </div>

      <div v-if="!catalog.items.length" class="rq-card rq-muted">В каталоге пока нет призов.</div>

      <ul v-else class="pa-catalog">
        <li v-for="prize in catalog.items" :key="prize.id" class="pa-prize">
          <div class="pa-prize-image">
            <img v-if="prize.image_url" :src="prize.image_url" :alt="prize.title" loading="lazy" />
            <Icon v-else name="gift" :size="40" />
          </div>
          <div class="pa-prize-body">
            <div class="pa-title">{{ prize.title }}</div>
            <p v-if="prize.description">{{ prize.description }}</p>
            <span v-if="!prize.in_stock" class="badge-inactive">Нет в наличии</span>
            <span v-else-if="prize.stock != null" class="pa-muted pa-small">Осталось: {{ prize.stock }} шт.</span>
          </div>
          <div class="pa-prize-foot">
            <span class="pa-price">{{ pointsText(prize.price) }}</span>
            <RouterLink
              v-if="canExchange && prize.in_stock && affordable(prize)"
              :to="exchangeLink(prize)"
              class="btn btn-primary btn-sm"
            >Обменять</RouterLink>
            <span v-else-if="canExchange && prize.in_stock" class="pa-muted pa-small">
              Не хватает {{ prize.price - (catalog.available ?? 0) }} б.
            </span>
          </div>
        </li>
      </ul>
    </template>
  </div>
</template>
