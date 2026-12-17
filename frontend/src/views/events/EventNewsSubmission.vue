<script setup lang="ts">
import { computed, onActivated, onBeforeUnmount, onDeactivated, ref, watch } from 'vue'
import { useAuthStore } from '@/stores/auth'
import { useConfirm } from '@/composables/useConfirm'
import Icon from '@/components/Icon.vue'
import { getEventNews, submitEventNews, retryEventNews, newsPhotosError, type EventNewsState } from '@/api/eventNews'

const props = withDefaults(defineProps<{ eventId: number; canSubmit?: boolean; disabled?: boolean }>(), { canSubmit: true, disabled: false })
const emit = defineEmits<{ published: [url: string] }>()
const auth = useAuthStore()
const { confirm } = useConfirm()
const studentRoles = new Set(['student', 'student_curator', 'applicant', 'alumni'])
const staff = computed(() => auth.isSuperuser || auth.roles.some(role => !studentRoles.has(role)))
const title = ref(''), text = ref(''), photos = ref<File[]>([])
const snapshot = ref<EventNewsState | null>(null), error = ref(''), loading = ref(false), busy = ref(false)
const requestId = ref('')
const pending = new Set(['uploading', 'queued', 'checking', 'ready', 'sending', 'sent', 'unknown', 'cleanup'])
const processing = computed(() => pending.has(snapshot.value?.status || ''))
const editing = computed(() => staff.value && props.canSubmit && !processing.value && snapshot.value?.status !== 'published')
const locked = computed(() => props.disabled || busy.value || loading.value || !editing.value)
const retryMatchesSaved = computed(() => !!snapshot.value && title.value.trim() === (snapshot.value.title || '').trim() && text.value.trim() === (snapshot.value.text || '').trim() && photos.value.length === 0)
const photosSize = computed(() => (photos.value.reduce((sum, file) => sum + file.size, 0) / 1024 / 1024).toLocaleString('ru-RU', { maximumFractionDigits: 2 }))
const valid = computed(() => title.value.trim().length >= 5 && title.value.trim().length <= 300 && text.value.trim().length >= 20 && text.value.trim().length <= 20000 && !newsPhotosError(photos.value))
const publishedUrl = computed(() => {
  try {
    const url = new URL(snapshot.value?.published_url || '')
    return url.protocol === 'https:' && ['mirea.ru', 'www.mirea.ru'].includes(url.hostname) && !url.username && !url.password && (!url.port || url.port === '443') && /^\/news\/[A-Za-z0-9_%~-]+\/?$/.test(url.pathname) ? url.href : ''
  } catch { return '' }
})

const statusLabel = computed(() => ({ uploading: 'Загружаются материалы…', queued: 'Материалы ожидают проверки', checking: 'Проверяется текст новости…', ready: 'Материалы подготовлены к передаче', sending: 'Материалы передаются на публикацию…', sent: 'Передано на публикацию. Ожидается решение редактора.', unknown: 'Уточняется статус передачи материалов', cleanup: 'Обновляется карточка мероприятия…', published: publishedUrl.value ? 'Новость опубликована' : 'Ожидается ссылка на опубликованную новость', error: 'Не удалось завершить подготовку материалов' } as Record<string, string>)[snapshot.value?.status || ''] || 'Проверяется статус материалов')
function publicError(message: string) {
  return /@|smtp|timeweb|\bAI\b|(?<![\p{L}])ИИ(?![\p{L}])/iu.test(message)
    ? 'Не удалось завершить подготовку материалов. Проверьте статус или повторите попытку.' : message
}

let active = true, generation = 0, readVersion = 0, timer: ReturnType<typeof setTimeout> | undefined
let lastPublished = ''
const principal = () => `${auth.userId}:${auth.profileId}`
function cancelPoll() { clearTimeout(timer); timer = undefined }
function current(id: number, version: number, identity: string) { return active && id === props.eventId && version === generation && identity === principal() && staff.value }
function schedule(delay?: number) {
  cancelPoll()
  if (!active || !staff.value || snapshot.value?.status === 'published' || snapshot.value?.status === 'empty' || snapshot.value?.status === 'error') return
  const slow = ['sent', 'unknown'].includes(snapshot.value?.status || '')
  timer = setTimeout(() => { void refresh() }, delay ?? (slow ? 60000 : 4000))
}
function apply(value: EventNewsState, fillDraft = false) {
  snapshot.value = value
  if (fillDraft && !title.value && !text.value) { title.value = value.title || ''; text.value = value.text || '' }
  if (publishedUrl.value && publishedUrl.value !== lastPublished) { lastPublished = publishedUrl.value; emit('published', publishedUrl.value) }
}
async function refresh() {
  if (!active || !staff.value || !Number.isInteger(props.eventId) || props.eventId <= 0) return
  if (busy.value) { schedule(4000); return }
  const id = props.eventId, version = generation, identity = principal(), request = ++readVersion
  loading.value = snapshot.value === null
  try {
    const value = await getEventNews(id)
    if (!current(id, version, identity) || request !== readVersion) return
    error.value = ''; apply(value, true); schedule()
  } catch (cause) {
    if (current(id, version, identity) && request === readVersion) { error.value = cause instanceof Error ? cause.message : 'Не удалось проверить статус новости.'; schedule(30000) }
  } finally { if (current(id, version, identity) && request === readVersion) loading.value = false }
}
function choosePhotos(event: Event) {
  const input = event.target as HTMLInputElement
  const chosen = Array.from(input.files || []); input.value = ''
  const issue = newsPhotosError(chosen)
  if (issue) { error.value = issue; return }
  photos.value = chosen; error.value = ''
}
watch([title, text, photos], () => { requestId.value = '' }, { flush: 'sync' })
async function submit() {
  if (locked.value || !valid.value) return
  const id = props.eventId, version = generation, identity = principal()
  const accepted = await confirm({ title: 'Передать на публикацию?', message: 'Проверьте орфографию, пунктуацию и стиль. Новость с ошибками не будет опубликована. Материалы будут переданы на публикацию. После публикации ссылка появится в карточке мероприятия.', confirmLabel: 'Передать на публикацию' })
  if (!accepted || !current(id, version, identity) || locked.value || !valid.value) return
  const issue = newsPhotosError(photos.value)
  if (issue) { error.value = issue; return }
  requestId.value ||= crypto.randomUUID()
  const value = { title: title.value.trim(), text: text.value.trim(), photos: [...photos.value], confirmed: true, requestId: requestId.value }
  busy.value = true; error.value = ''; cancelPoll(); readVersion++
  try {
    const result = await submitEventNews(id, value)
    if (current(id, version, identity)) { readVersion++; apply(result); photos.value = []; schedule() }
  } catch (cause) {
    if (current(id, version, identity)) { error.value = cause instanceof Error ? cause.message : 'Не удалось отправить материалы.'; schedule(4000) }
  } finally { if (current(id, version, identity)) busy.value = false }
}
async function retry() {
  if (!staff.value || !props.canSubmit || busy.value || props.disabled || snapshot.value?.status !== 'error' || snapshot.value.can_retry === false || !retryMatchesSaved.value) return
  const id = props.eventId, version = generation, identity = principal()
  busy.value = true; error.value = ''; readVersion++
  try { const value = await retryEventNews(id); if (current(id, version, identity)) { apply(value); schedule() } }
  catch (cause) { if (current(id, version, identity)) error.value = cause instanceof Error ? cause.message : 'Не удалось повторить проверку. При неполной загрузке выберите фотографии и отправьте форму заново.' }
  finally { if (current(id, version, identity)) busy.value = false }
}
function reset() {
  generation++; readVersion++; cancelPoll(); snapshot.value = null; title.value = ''; text.value = ''; photos.value = []; requestId.value = ''; error.value = ''; loading.value = false; busy.value = false; lastPublished = ''
  if (active && staff.value) void refresh()
}
watch(() => [props.eventId, auth.userId, auth.profileId, staff.value], reset, { immediate: true })
onDeactivated(() => { active = false; generation++; readVersion++; cancelPoll(); loading.value = false; busy.value = false })
onActivated(() => { if (!active) { active = true; void refresh() } })
onBeforeUnmount(() => { active = false; generation++; readVersion++; cancelPoll() })
</script>

<template>
  <section v-if="staff" class="event-news-submission" aria-label="Подготовка новости">
    <h3>Отправить новость для публикации</h3>
    <p class="note">Введите заголовок с упоминанием ИРИП и текст новости и приложите фотографии. Материалы будут переданы на публикацию.</p>
    <p v-if="loading" role="status">Проверяем статус новости…</p>
    <div v-if="snapshot && snapshot.status !== 'empty'" class="news-state" role="status">
      <strong>{{ statusLabel }}</strong>
      <p v-if="snapshot.error">{{ publicError(snapshot.error) }}</p>
      <p v-if="snapshot.status === 'unknown'">Повторная отправка остановлена, чтобы не создать повторную отправку материалов. Статус проверяется автоматически.</p>
      <p v-if="snapshot.photo_optimization">{{ snapshot.photo_optimization }}</p>
      <ul v-if="snapshot.photos?.length"><li v-for="(photo, index) in snapshot.photos" :key="`${index}:${photo.name}`">{{ photo.name }}</li></ul>
      <a v-if="publishedUrl" :href="publishedUrl" class="table-link" target="_blank" rel="noopener noreferrer">Открыть опубликованную новость</a>
    </div>
    <details v-if="snapshot?.corrected_title || snapshot?.corrected_text" class="news-corrections">
      <summary>Проверенный текст и исправления</summary>
      <h4>{{ snapshot.corrected_title }}</h4>
      <p class="news-text">{{ snapshot.corrected_text }}</p>
      <ul v-if="snapshot.changes?.length"><li v-for="(change, index) in snapshot.changes" :key="index">{{ change }}</li></ul>
    </details>
    <form v-if="editing" class="news-form" lang="ru" @submit.prevent="submit">
      <label>Заголовок новости<input v-model="title" type="text" class="input" minlength="5" maxlength="300" required lang="ru" spellcheck="true" autocomplete="off" placeholder="Студенты ИРИП…" :disabled="locked" /></label>
      <label>Текст новости<textarea v-model="text" class="input news-editor" minlength="20" maxlength="20000" required lang="ru" spellcheck="true" :disabled="locked" /></label>
      <div class="news-photos"><span>Фотографии</span><label class="btn btn-secondary btn-sm news-photo-pick" :class="{ 'is-disabled': locked }"><Icon name="upload" :size="16" /> Выбрать фотографии<input type="file" class="sr-only" accept="image/*,.heic,.heif,.avif,.tif,.tiff,.cr3" multiple :disabled="locked" @change="choosePhotos" /></label></div>
      <p class="note">До 10 фотографий, суммарно не более 50 МиБ. Выбрано: {{ photos.length }}, {{ photosSize }} МиБ.</p>
      <ul v-if="photos.length"><li v-for="(photo, index) in photos" :key="`${index}:${photo.name}`">{{ photo.name }}</li></ul>
      <p v-if="snapshot?.status === 'error' && snapshot.photos?.length" class="note">Для новой отправки формы фотографии нужно выбрать заново. Кнопка повторной проверки использует ранее загруженные материалы.</p>
      <p v-if="snapshot?.status === 'error' && !retryMatchesSaved" class="note">Текст или фотографии изменены. Отправьте новую форму; повторная проверка использует сохранённую версию.</p>
      <button type="submit" class="btn btn-primary btn-sm" :disabled="locked || !valid">{{ busy ? 'Отправка материалов…' : 'Отправить для публикации' }}</button>
    </form>
    <p v-if="error" class="news-error" role="alert">{{ publicError(error) }}</p>
    <div class="news-actions">
      <button v-if="canSubmit && snapshot?.status === 'error' && snapshot.can_retry !== false" type="button" class="btn btn-secondary btn-sm" :disabled="busy || disabled || !retryMatchesSaved" @click="retry">Повторить проверку</button>
      <button v-if="error || processing" type="button" class="btn btn-ghost btn-sm" :disabled="busy || loading" @click="refresh">Проверить статус</button>
    </div>
  </section>
</template>

<style scoped>
.event-news-submission { margin: 16px 0; padding-top: 14px; border-top: 1px solid var(--border); }
.event-news-submission h3 { margin: 0 0 8px; font-size: 1rem; }
.news-form { display: grid; gap: 12px; margin-top: 12px; }
.news-form > label { display: grid; gap: 6px; }
.news-editor { min-height: 180px; resize: vertical; }
.news-photos { display: grid; gap: 6px; justify-items: start; }
.news-photo-pick { position: relative; cursor: pointer; }
.news-photo-pick:focus-within { box-shadow: var(--focus-ring); }
.news-photo-pick.is-disabled { opacity: 0.55; cursor: not-allowed; }
.news-form .news-confirm { display: flex; gap: 8px; align-items: flex-start; }
.news-confirm input { margin-top: 3px; }
.note { color: var(--text-muted); font-size: .85rem; margin: 6px 0; }
.news-state { margin: 12px 0; padding: 10px; background: var(--card-bg); border: 1px solid var(--border); border-radius: 6px; }
.news-corrections { margin: 12px 0; }
.news-corrections summary { cursor: pointer; }
.news-text { white-space: pre-wrap; overflow-wrap: anywhere; }
.news-error { color: var(--danger); }
.news-actions { display: flex; flex-wrap: wrap; gap: 8px; }
.event-news-submission li { overflow-wrap: anywhere; }
</style>
