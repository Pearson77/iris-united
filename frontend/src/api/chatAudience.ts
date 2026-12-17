import { postForm } from './client'
import type { CustomPlaceholderColumn } from '../types'

export type ChatAudienceImportStatus =
  | 'matched'
  | 'unmatched'
  | 'ambiguous'
  | 'unavailable'
  | 'duplicate'

export interface ChatAudienceImportConversation {
  id: number
  name: string
  study_group_title: string
  channel?: 'max' | 'telegram'
}

export interface ChatAudienceImportRow {
  row_number: number
  source_group: string
  status: ChatAudienceImportStatus
  values: Record<string, string>
  conversation?: ChatAudienceImportConversation
  conversations?: ChatAudienceImportConversation[]
  unavailable_conversations?: ChatAudienceImportConversation[]
  candidates?: Array<{ id: number; name: string }>
}

export interface ChatAudienceImportResult {
  filename: string
  group_column: string
  columns: CustomPlaceholderColumn[]
  rows: ChatAudienceImportRow[]
  summary: Record<ChatAudienceImportStatus | 'total', number> & {
    repeated_rows?: number
    deliveries?: number
    unavailable_chats?: number
  }
}

export async function importChatAudience(file: File): Promise<ChatAudienceImportResult> {
  const form = new FormData()
  form.append('file', file)
  return postForm('/api/sender/broadcasts/import-chat-audience', form)
}
