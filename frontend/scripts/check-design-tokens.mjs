// Проверка дисциплины токенов оформления.
//
// Единственный источник цветов — переменные в src/style.css. Обход этого
// правила ломается тихо: зашитый hex не меняется при смене темы, а ссылка на
// несуществующую переменную молча падает в свой fallback. Ни то, ни другое не
// видно на ревью и не видно в светлой теме — вылезает только у пользователя.
//
// Запуск: npm run check:tokens
//
// Правила:
//   1. Голый hex-цвет в компоненте (в <style> или в inline-style) — ошибка.
//   2. var(--token, fallback) — ошибка: fallback прячет опечатку в имени
//      токена и живёт своей жизнью при правке палитры.
//   3. Ссылка на необъявленный токен — ошибка.
//   4. Голый hex в style.css вне блоков объявления токенов — ошибка.
//
// Осознанные исключения перечислены в ALLOWED ниже — с причиной и с точным
// списком значений, чтобы новый случайный hex в том же файле всё равно упал.

import { readFileSync, readdirSync, statSync } from "node:fs"
import { join, relative, sep } from "node:path"
import { fileURLToPath } from "node:url"

const ROOT = join(fileURLToPath(new URL(".", import.meta.url)), "..")
const SRC = join(ROOT, "src")
const STYLE = join(SRC, "style.css")

// Блоки, в которых токенам и положено быть литералами.
const TOKEN_BLOCKS = [
  ":root",
  '[data-theme="dark"]',
  '[data-scheme="green"]',
  '[data-theme="dark"][data-scheme="green"]',
]

const ALLOWED = {
  "views/me/settings/AppearanceTab.vue": {
    reason:
      "превью тем и схем: свотчи показывают НЕ выбранное сейчас оформление, " +
      "через var() они окрасились бы в текущее и потеряли смысл",
    values: [
      "#247b35", "#5d4bd8", "#8b7bf5", "#49a02a", "#6fcf43",
      "#ffffff", "#c9d3e3", "#e2e8f2", "#121926", "#33415a", "#1f2a3c",
    ],
  },
  "components/ui/AvatarEditor.vue": {
    reason: "затемняющая шторка поверх фотографии обязана быть тёмной и в светлой теме",
    values: ["#fff"],
  },
  "components/MessageEditor.vue": {
    reason: "образец рендера <mark> в мессенджере: цвета фиксированы на стороне получателя",
    values: ["#fde68a", "#1f2937"],
  },
}

// (?<!&) — чтобы HTML-мнемоники вроде &#8220; не считались цветом.
const HEX = /(?<!&)#[0-9a-fA-F]{3,8}\b/g
const VAR_WITH_FALLBACK = /var\(\s*(--[a-z0-9-]+)\s*,[^)]*\)/g
const VAR_REF = /var\(\s*(--[a-z0-9-]+)\s*\)/g

// Комментарии — не код: упоминание старого цвета в пояснении «раньше здесь
// было #4fae2e» не должно считаться нарушением. Содержимое заменяем пробелами,
// чтобы не сбить нумерацию строк.
function stripComments(text) {
  return text.replace(/\/\*[\s\S]*?\*\/|<!--[\s\S]*?-->/g, (m) =>
    m.replace(/[^\n]/g, " "),
  )
}

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const full = join(dir, name)
    if (statSync(full).isDirectory()) walk(full, out)
    else if (name.endsWith(".vue") || name.endsWith(".css")) out.push(full)
  }
  return out
}

// Имена токенов, объявленных в блоках оформления style.css.
function declaredTokens(css) {
  const names = new Set()
  const stack = []
  for (const raw of css.split("\n")) {
    const line = raw.trim()
    // Однострочное правило целиком: `:root { --header-h: 56px; }`.
    const oneLine = line.match(/^([^{}]+)\{(.*)\}$/)
    if (oneLine && TOKEN_BLOCKS.includes(oneLine[1].trim())) {
      for (const decl of oneLine[2].split(";")) {
        const m = decl.trim().match(/^(--[a-z0-9-]+)\s*:/)
        if (m) names.add(m[1])
      }
      continue
    }
    if (line.endsWith("{")) {
      stack.push(line.slice(0, -1).trim())
      continue
    }
    if (line === "}") {
      stack.pop()
      continue
    }
    if (stack.length === 1 && TOKEN_BLOCKS.includes(stack[0])) {
      const m = line.match(/^(--[a-z0-9-]+)\s*:/)
      if (m) names.add(m[1])
    }
  }
  return names
}

// Строки style.css, попадающие внутрь блоков объявления токенов.
function tokenBlockLines(css) {
  const inside = new Set()
  const stack = []
  css.split("\n").forEach((raw, i) => {
    const line = raw.trim()
    const isTokenBlock = stack.length > 0 && TOKEN_BLOCKS.includes(stack[0])
    if (isTokenBlock) inside.add(i + 1)
    if (line.endsWith("{")) stack.push(line.slice(0, -1).trim())
    else if (line === "}") stack.pop()
  })
  return inside
}

const css = readFileSync(STYLE, "utf8")
const tokens = declaredTokens(css)
const tokenLines = tokenBlockLines(css)

const problems = []
function report(file, line, rule, text) {
  problems.push({ file, line, rule, text })
}

for (const full of walk(SRC)) {
  const rel = relative(SRC, full).split(sep).join("/")
  const isStyleSheet = rel === "style.css"
  const allow = ALLOWED[rel]
  const lines = stripComments(readFileSync(full, "utf8")).split("\n")

  lines.forEach((line, idx) => {
    const no = idx + 1
    // data:image/svg+xml с цветом в URL — стрелка <select>; она рисуется в
    // фоне, var() внутри data-URI не раскрывается.
    const scannable = line.includes("svg+xml") ? "" : line

    for (const m of scannable.matchAll(HEX)) {
      if (isStyleSheet && tokenLines.has(no)) continue
      if (allow && allow.values.includes(m[0].toLowerCase())) continue
      report(rel, no, "hex", `голый цвет ${m[0]} — используйте переменную из style.css`)
    }

    for (const m of line.matchAll(VAR_WITH_FALLBACK)) {
      report(
        rel,
        no,
        "fallback",
        `var(${m[1]}, …) с запасным значением — уберите fallback, иначе опечатка в имени токена не заметна`,
      )
    }

    for (const m of [...line.matchAll(VAR_REF), ...line.matchAll(VAR_WITH_FALLBACK)]) {
      if (!tokens.has(m[1])) {
        report(rel, no, "unknown-token", `токен ${m[1]} не объявлен в style.css`)
      }
    }
  })
}

if (problems.length === 0) {
  console.log(`Токены оформления: чисто (${tokens.size} переменных объявлено в src/style.css).`)
  process.exit(0)
}

const byRule = {}
for (const p of problems) (byRule[p.rule] ??= []).push(p)
for (const [rule, list] of Object.entries(byRule)) {
  console.error(`\n[${rule}] ${list.length}`)
  for (const p of list) console.error(`  src/${p.file}:${p.line}  ${p.text}`)
}
console.error(
  `\nВсего нарушений: ${problems.length}. ` +
    `Если литерал здесь осознан — внесите его в ALLOWED в scripts/check-design-tokens.mjs с причиной.`,
)
process.exit(1)
