/**
 * Копирование в буфер обмена.
 *
 * `navigator.clipboard` доступен только в защищённом контексте (https или
 * localhost), а внутренние стенды живут и по http — поэтому есть запасной путь
 * через скрытое поле и `execCommand`. Он объявлен устаревшим, но работает везде,
 * где не работает первый, и другого способа скопировать ссылку по http нет.
 */
export async function copyText(text: string): Promise<boolean> {
  if (!text) return false
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    // Пользователь запретил доступ к буферу или браузер отказал — пробуем запасной путь.
  }
  try {
    const area = document.createElement('textarea')
    area.value = text
    // Поле должно быть в документе и доступно для выделения, но не видно и не должно
    // прокручивать страницу к себе.
    area.setAttribute('readonly', '')
    area.style.position = 'fixed'
    area.style.top = '-1000px'
    area.style.opacity = '0'
    document.body.appendChild(area)
    area.select()
    const copied = document.execCommand('copy')
    document.body.removeChild(area)
    return copied
  } catch {
    return false
  }
}
