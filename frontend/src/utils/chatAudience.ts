import type { ChatAudienceImportRow } from '../api/chatAudience'
import type { AudienceTargetItem } from '../types'

export function importedChats(row: ChatAudienceImportRow) {
  return row.conversations ?? (row.conversation ? [row.conversation] : [])
}

export function chatImportTargets(
  rows: ChatAudienceImportRow[],
  excludedRows: ReadonlySet<number>,
): AudienceTargetItem[] {
  return rows
    .filter((row) => row.status === 'matched' && !excludedRows.has(row.row_number))
    .flatMap((row) => importedChats(row).map((chat) => ({
      type: 'conversation',
      ids: [chat.id],
      source_row_number: row.row_number,
      recipient_variables: { ...row.values },
    })))
}
