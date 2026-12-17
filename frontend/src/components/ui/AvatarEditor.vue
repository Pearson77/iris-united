<script setup lang="ts">
import { computed, ref } from 'vue'
import { httpErrorMessage } from '@/api/errors'
import Icon from '@/components/Icon.vue'
import { personInitials } from '@/utils/personName'

// Загрузка и удаление аватара. Компонент не знает, чей это профиль — вызывающая
// страница передаёт нужную пару функций: «Мой профиль» — свои ручки `/me/avatar`,
// карточка сотрудника — `/profiles/{id}/avatar`. Права проверяет бэкенд, здесь
// только видимость кнопок.
const props = withDefaults(
  defineProps<{
    hasAvatar: boolean
    upload: (file: File) => Promise<unknown>
    remove: () => Promise<unknown>
    variant?: 'actions' | 'avatar'
    avatarUrl?: string | null
    fullName?: string
    accept?: string
  }>(),
  {
    variant: 'actions',
    avatarUrl: null,
    fullName: '',
    accept: 'image/png,image/jpeg,image/webp,image/gif',
  },
)

const emit = defineEmits<{ (e: 'changed'): void }>()

const input = ref<HTMLInputElement | null>(null)
const busy = ref(false)
const error = ref('')

const uploadLabel = computed(() => (props.hasAvatar ? 'Заменить фото' : 'Загрузить фото'))
const initials = computed(() => personInitials({ full_name: props.fullName }) || '—')

async function run(action: () => Promise<unknown>) {
  busy.value = true
  error.value = ''
  try {
    await action()
    emit('changed')
  } catch (e) {
    error.value = e instanceof Error ? e.message : httpErrorMessage(undefined)
  } finally {
    busy.value = false
  }
}

function pick() {
  input.value?.click()
}

async function onFile(event: Event) {
  const target = event.target as HTMLInputElement
  const file = target.files?.[0]
  // Сбрасываем input, иначе повторный выбор того же файла не вызовет change.
  target.value = ''
  if (file) await run(() => props.upload(file))
}
</script>

<template>
  <div class="avatar-editor" :class="`avatar-editor-${variant}`">
    <input
      ref="input"
      class="sr-only"
      type="file"
      :accept="accept"
      @change="onFile"
    />

    <template v-if="variant === 'avatar'">
      <button
        class="avatar-editor-pick"
        type="button"
        :disabled="busy"
        :aria-label="uploadLabel"
        :title="uploadLabel"
        @click="pick"
      >
        <img v-if="avatarUrl" :src="avatarUrl" alt="" />
        <span v-else class="avatar-editor-initials">{{ initials }}</span>
        <span class="avatar-editor-overlay">
          <Icon name="upload" :size="26" />
          <span class="sr-only">{{ busy ? 'Загрузка…' : uploadLabel }}</span>
        </span>
      </button>
      <button
        v-if="hasAvatar"
        class="btn btn-ghost btn-sm avatar-editor-remove"
        type="button"
        :disabled="busy"
        @click="run(remove)"
      >
        <Icon name="trash" :size="16" />
        <span>Удалить фото</span>
      </button>
    </template>

    <div v-else class="action-row">
      <button class="btn btn-secondary" type="button" :disabled="busy" @click="pick">
        <Icon name="upload" :size="16" />
        <span>{{ uploadLabel }}</span>
      </button>
      <button
        v-if="hasAvatar"
        class="btn btn-secondary"
        type="button"
        :disabled="busy"
        @click="run(remove)"
      >
        <Icon name="trash" :size="16" />
        <span>Удалить фото</span>
      </button>
    </div>
    <p v-if="error" class="avatar-editor-error">{{ error }}</p>
  </div>
</template>

<style scoped>
.avatar-editor-avatar {
  align-items: center;
  width: 148px;
}

.avatar-editor-pick {
  position: relative;
  width: 132px;
  height: 132px;
  padding: 0;
  overflow: hidden;
  border: 1px solid var(--border);
  border-radius: 50%;
  background: var(--accent-soft);
  color: var(--accent-text);
  cursor: pointer;
}

/* --accent-soft — заливка с альфой 0.12, как обводка фокуса она почти не
   читалась; используем общее кольцо приложения. */
.avatar-editor-pick:focus-visible {
  outline: none;
  box-shadow: var(--focus-ring);
}

.avatar-editor-pick:disabled {
  cursor: wait;
}

.avatar-editor-pick img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.avatar-editor-initials {
  display: grid;
  place-items: center;
  width: 100%;
  height: 100%;
  font-size: 2rem;
  font-weight: 700;
}

/* design-token-exempt: затемняющая шторка поверх фотографии, а не поверхность
   темы — она обязана быть тёмной и в светлой теме, иначе подпись не читается. */
.avatar-editor-overlay {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(18, 25, 38, 0.58);
  color: #fff;
  opacity: 0;
  transition: opacity 0.15s ease;
}

.avatar-editor-pick:hover .avatar-editor-overlay,
.avatar-editor-pick:focus-visible .avatar-editor-overlay {
  opacity: 1;
}

.avatar-editor-remove {
  color: var(--danger);
}

</style>
