import DOMPurify from "dompurify"

const ALLOWED_TAGS = [
  "a",
  "b",
  "blockquote",
  "br",
  "code",
  "del",
  "em",
  "h1",
  "i",
  "mark",
  "s",
  "strike",
  "strong",
  "u",
]

/** Оставляет только форматирование, которое поддерживает редактор рассылок. */
export function sanitizeMessageHtml(value: string): string {
  const sanitized = DOMPurify.sanitize(value, {
    ALLOWED_TAGS,
    ALLOWED_ATTR: ["href"],
    ALLOW_DATA_ATTR: false,
  })

  const template = document.createElement("template")
  template.innerHTML = sanitized
  for (const link of template.content.querySelectorAll("a")) {
    const rawHref = link.getAttribute("href")?.trim() ?? ""
    try {
      const url = new URL(rawHref, window.location.origin)
      if (!["http:", "https:"].includes(url.protocol)) link.removeAttribute("href")
    } catch {
      link.removeAttribute("href")
    }
    link.setAttribute("target", "_blank")
    link.setAttribute("rel", "noopener noreferrer")
  }
  return template.innerHTML
}
