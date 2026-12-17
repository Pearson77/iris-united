import { ref } from 'vue'
import { sendMaxProfileLink } from '@/api/dialogs'
import { useToast } from '@/composables/useToast'

export function useMaxProfileLink() {
  const toast = useToast()
  const sendingProfileId = ref<number | null>(null)

  async function deliver(profileId: number): Promise<void> {
    if (sendingProfileId.value !== null) return
    sendingProfileId.value = profileId
    try {
      await sendMaxProfileLink(profileId)
      toast.success('Ссылка на профиль отправлена вам в MAX')
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Не удалось отправить ссылку в MAX')
    } finally {
      sendingProfileId.value = null
    }
  }

  return { deliver, sendingProfileId }
}
