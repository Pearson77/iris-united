<script setup lang="ts">
import { computed, ref, watch, onActivated, onDeactivated, onBeforeUnmount } from 'vue'
import { fetchWorkFolders, type WorkFolders } from '@/api/workFolders'
const props = defineProps<{ profileId: number; accountVisible: boolean; curatorFolderUrl?: string; hidePrimaryCurator?: boolean }>()
const emit = defineEmits<{ loaded: [profileId: number, value: WorkFolders] }>()
const folders = ref<WorkFolders>({ curator_folder_url: '', curator_folders: [], educational_work_folders: [] })
const legacyCuratorVisible = computed(() => !props.hidePrimaryCurator && folders.value.curator_folder_url && !folders.value.curator_folders.some(folder => folder.url === folders.value.curator_folder_url))
const visibleCuratorFolders = computed(() => folders.value.curator_folders.filter(folder => !props.hidePrimaryCurator || folder.url !== folders.value.curator_folder_url))
const failed = ref(false)
let generation = 0
let activated = false
let active = true
async function load() {
  const version = ++generation
  const id = props.profileId
  folders.value = { curator_folder_url: props.accountVisible ? props.curatorFolderUrl || '' : '', curator_folders: [], educational_work_folders: [] }
  failed.value = false
  if (!active || !props.accountVisible || !Number.isSafeInteger(id) || id <= 0) return
  try {
    const value = await fetchWorkFolders(id)
    if (version === generation && props.profileId === id && props.accountVisible) { folders.value = value; emit('loaded', id, value) }
  } catch {
    if (version === generation) failed.value = true
  }
}
watch(() => [props.profileId, props.accountVisible, props.curatorFolderUrl], () => { void load() }, { immediate: true })
onActivated(() => { active = true; if (activated) void load(); activated = true })
onDeactivated(() => { active = false; ++generation })
onBeforeUnmount(() => { active = false; ++generation })
</script>
<template>
  <template v-if="accountVisible">
    <template v-if="legacyCuratorVisible">
      <h3 class="profile-section-title">Папка куратора</h3>
      <a class="table-link" :href="folders.curator_folder_url" target="_blank" rel="noopener noreferrer">Открыть папку куратора</a>
    </template>
    <template v-for="folder in visibleCuratorFolders" :key="`curator-${folder.subdivision_id}`">
      <h3 class="profile-section-title">Папка куратора</h3>
      <a class="table-link" :href="folder.url" target="_blank" rel="noopener noreferrer">{{ folder.subdivision_name }} — открыть папку</a>
    </template>
    <template v-for="folder in folders.educational_work_folders" :key="folder.subdivision_id">
      <h3 class="profile-section-title">Папка ответственного за воспитательную работу</h3>
      <a class="table-link" :href="folder.url" target="_blank" rel="noopener noreferrer">{{ folder.subdivision_name }} — открыть папку</a>
    </template>
    <p v-if="failed" class="table-note">Не удалось загрузить рабочие папки. <button type="button" class="btn btn-secondary" @click="load">Повторить</button></p>
  </template>
</template>
