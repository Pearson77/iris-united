const MIME_TYPES: Record<string, string> = {
  png: 'image/png',
  xlsx: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
}

export type DownloadPayload = {
  file_name: string
  format: string
  content_base64: string
}

export function triggerBase64Download(payload: DownloadPayload): void {
  if (!payload?.content_base64) {
    throw new Error('Пустой ответ: файл не сформирован')
  }
  const blob = new Blob([Uint8Array.from(atob(payload.content_base64), (char) => char.charCodeAt(0))], {
    type: MIME_TYPES[payload.format] ?? 'application/octet-stream',
  })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = payload.file_name || 'download'
  // Firefox требует ссылку в DOM и отложенное освобождение объектного URL.
  link.style.display = 'none'
  document.body.appendChild(link)
  link.click()
  setTimeout(() => {
    document.body.removeChild(link)
    URL.revokeObjectURL(url)
  }, 0)
}
