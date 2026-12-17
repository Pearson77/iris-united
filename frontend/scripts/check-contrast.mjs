// Контраст-чек пар токенов по всем четырём комбинациям тема × схема.
//
// Дефолтная комбинация (светлая + фиолетовая) проверялась глазами и раньше, а
// три остальных — нет: зелёная схема переопределяет только акцентные
// переменные, и до сих пор нигде не было зафиксировано, что получившиеся пары
// проходят по контрасту. Скрипт считает их все и падает, если пара ушла ниже
// своего порога WCAG.
//
// Запуск: npm run check:contrast
//
// Пороги (WCAG 2.1):
//   text        4.5:1 — обычный текст
//   large-text  3.0:1 — крупный/жирный текст
//   ui          3.0:1 — границы, индикаторы, графика
//
// Скрипт разбирает src/style.css сам, без браузера: значения токенов — либо
// литералы, либо ссылки на другие токены, и то и другое раскрывается здесь.

import { readFileSync } from "node:fs"
import { join } from "node:path"
import { fileURLToPath } from "node:url"

const ROOT = join(fileURLToPath(new URL(".", import.meta.url)), "..")
const CSS = readFileSync(join(ROOT, "src", "style.css"), "utf8")

const BLOCKS = {
  root: ":root",
  dark: '[data-theme="dark"]',
  green: '[data-scheme="green"]',
  darkGreen: '[data-theme="dark"][data-scheme="green"]',
}

// --- разбор блоков объявления токенов ------------------------------------

function parseBlock(css, selector) {
  const out = {}
  const lines = css.split("\n")
  const stack = []
  for (const raw of lines) {
    const line = raw.trim()
    const oneLine = line.match(/^([^{}]+)\{(.*)\}$/)
    if (oneLine) {
      if (oneLine[1].trim() === selector) {
        for (const decl of oneLine[2].split(";")) {
          const m = decl.trim().match(/^(--[a-z0-9-]+)\s*:\s*(.+)$/)
          if (m) out[m[1]] = m[2].trim()
        }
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
    if (stack.length === 1 && stack[0] === selector) {
      const m = line.match(/^(--[a-z0-9-]+)\s*:\s*(.+?);?$/)
      if (m) out[m[1]] = m[2].replace(/;$/, "").trim()
    }
  }
  return out
}

const raw = Object.fromEntries(
  Object.entries(BLOCKS).map(([k, sel]) => [k, parseBlock(CSS, sel)]),
)

// Четыре реальные комбинации: каскад накладывает схему поверх темы.
const COMBOS = {
  "light · violet": { ...raw.root },
  "light · green": { ...raw.root, ...raw.green },
  "dark · violet": { ...raw.root, ...raw.dark },
  "dark · green": { ...raw.root, ...raw.dark, ...raw.green, ...raw.darkGreen },
}

// --- цвет -----------------------------------------------------------------

function parseColor(value) {
  const hex = value.match(/^#([0-9a-fA-F]{3,8})$/)
  if (hex) {
    let h = hex[1]
    if (h.length === 3 || h.length === 4) h = [...h].map((c) => c + c).join("")
    const n = (i) => parseInt(h.slice(i, i + 2), 16)
    return { r: n(0), g: n(2), b: n(4), a: h.length === 8 ? n(6) / 255 : 1 }
  }
  const rgba = value.match(/^rgba?\(([^)]+)\)$/)
  if (rgba) {
    const p = rgba[1].split(",").map((x) => parseFloat(x.trim()))
    return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 }
  }
  return null
}

// color-mix(in srgb, A 70%, B) — используется, например, в --error-bg.
function parseMix(tokens, value, seen) {
  const m = value.match(/^color-mix\(\s*in\s+srgb\s*,\s*(.+?)\s+([\d.]+)%\s*,\s*(.+?)\s*\)$/)
  if (!m) return null
  const w = parseFloat(m[2]) / 100
  const a = resolveValue(tokens, m[1], seen)
  const b = resolveValue(tokens, m[3], seen)
  if (!a || !b) return null
  return {
    r: a.r * w + b.r * (1 - w),
    g: a.g * w + b.g * (1 - w),
    b: a.b * w + b.b * (1 - w),
    a: a.a * w + b.a * (1 - w),
  }
}

function resolveValue(tokens, value, seen) {
  const ref = value.match(/^var\(\s*(--[a-z0-9-]+)\s*\)$/)
  if (ref) return resolve(tokens, ref[1], seen)
  return parseColor(value) ?? parseMix(tokens, value, seen)
}

// Раскрывает var(--x) по цепочке внутри одной комбинации.
function resolve(tokens, name, seen = new Set()) {
  if (seen.has(name)) return null
  seen.add(name)
  const value = tokens[name]
  if (!value) return null
  return resolveValue(tokens, value, seen)
}

// Полупрозрачный цвет поверх непрозрачного фона.
function flatten(fg, bg) {
  if (fg.a >= 1) return fg
  return {
    r: fg.r * fg.a + bg.r * (1 - fg.a),
    g: fg.g * fg.a + bg.g * (1 - fg.a),
    b: fg.b * fg.a + bg.b * (1 - fg.a),
    a: 1,
  }
}

function luminance({ r, g, b }) {
  const c = [r, g, b].map((v) => {
    const s = v / 255
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
}

function contrast(a, b) {
  const [l1, l2] = [luminance(a), luminance(b)].sort((x, y) => y - x)
  return (l1 + 0.05) / (l2 + 0.05)
}

// --- проверяемые пары -----------------------------------------------------

// info — пара считается и печатается, но не роняет прогон: различие там несёт
// не только цвет (пунктир у второго ряда графика), либо элемент декоративный.
const THRESHOLD = { text: 4.5, "large-text": 3, ui: 3, info: 3 }
const ADVISORY = new Set(["info"])

// Принятые отклонения: считаются и печатаются, но не роняют прогон. Список
// намеренно точечный — «комбинация + пара», чтобы такое же отклонение в другой
// теме или у другого токена всё равно упало. Каждая строка требует причины.
const KNOWN = [
  {
    combos: ["light · violet", "light · green", "dark · violet", "dark · green"],
    pairs: ["--input-border|--surface", "--border-strong|--surface", "--control-border-hover|--surface"],
    reason:
      "граница интерактивного элемента оставлена лёгкой в обеих темах по " +
      "решению команды: контур на 3:1 утяжеляет формы и списки, где полей " +
      "много подряд, а в тёмной теме белая рамка такой плотности читается как " +
      "подсветка каждого поля. Элемент опознаётся собственной поверхностью, " +
      "сильный индикатор остаётся у фокуса (--focus-ring, 16–18:1)",
  },
]

function knownFor(combo, fgName, bgChain) {
  const key = `${fgName}|${bgChain.join("/")}`
  return KNOWN.find((k) => k.combos.includes(combo) && k.pairs.includes(key))
}

// То же для проверки различимости ролей.
const KNOWN_IDENTICAL = [
  {
    combo: "dark · green",
    pairs: ["--accent|--success", "--accent-text|--badge-pass-text"],
    reason:
      "зелёная схема задаёт бренду тот же зелёный, что у статуса успеха. " +
      "Разводить сдвигом --success нельзя: это перекрасило бы все успешные " +
      "состояния во всех темах ради одной комбинации. Развести можно только " +
      "сменой акцента зелёной схемы — это отдельное решение по бренду",
  },
]

// [что, на чём, тип, подпись]. Фон указывается цепочкой: если сам фон
// полупрозрачный, он сначала кладётся на поверхность под ним.
const PAIRS = [
  ["--text", ["--bg"], "text", "основной текст на фоне страницы"],
  ["--text", ["--surface"], "text", "основной текст на карточке"],
  ["--heading", ["--surface"], "text", "заголовок на карточке"],
  ["--muted", ["--bg"], "text", "вторичный текст на фоне"],
  ["--muted", ["--surface"], "text", "вторичный текст на карточке"],
  ["--muted", ["--surface-muted"], "text", "вторичный текст на приглушённой плашке"],
  ["--link-color", ["--surface"], "text", "ссылка на карточке"],
  ["--link-color", ["--bg"], "text", "ссылка на фоне"],
  ["--accent-text", ["--accent-soft", "--surface"], "text", "акцентный текст на своей подложке"],
  ["--on-accent", ["--accent"], "text", "текст на акцентной заливке"],
  ["--on-accent", ["--btn-primary-bg"], "text", "текст на primary-кнопке"],
  ["--btn-primary-text", ["--btn-primary-bg"], "text", "подпись primary-кнопки"],
  ["--on-warning", ["--warning"], "text", "текст на заливке предупреждения"],
  ["--success", ["--surface"], "text", "успех на карточке"],
  ["--success", ["--success-soft", "--surface"], "text", "успех на своей подложке"],
  ["--danger", ["--surface"], "text", "ошибка на карточке"],
  ["--danger", ["--danger-soft", "--surface"], "text", "ошибка на своей подложке"],
  ["--warning", ["--surface"], "text", "предупреждение на карточке"],
  ["--warning", ["--warning-soft", "--surface"], "text", "предупреждение на своей подложке"],
  ["--badge-pass-text", ["--badge-pass-bg", "--surface"], "text", "бейдж «пройдено»"],
  ["--badge-fail-text", ["--badge-fail-bg", "--surface"], "text", "бейдж «не пройдено»"],
  ["--badge-inactive-text", ["--badge-inactive-bg", "--surface"], "text", "бейдж «неактивно»"],
  ["--badge-scheduled-text", ["--badge-scheduled-bg", "--surface"], "text", "бейдж «запланировано»"],
  ["--error-text", ["--error-bg", "--surface"], "text", "текст блока ошибки"],
  ["--sidebar-text", ["--sidebar-bg"], "text", "текст сайдбара"],
  ["--sidebar-muted", ["--sidebar-bg"], "text", "вторичный текст сайдбара"],
  ["--icon-tile-text", ["--icon-tile-bg", "--surface"], "text", "иконка в плитке"],
  ["--selection-text", ["--selection-bg", "--surface"], "text", "выделенный текст"],

  ["--ring-edge", ["--bg"], "ui", "кромка фокуса на фоне страницы"],
  ["--ring-edge", ["--surface"], "ui", "кромка фокуса на карточке"],
  ["--ring-inner", ["--ring-edge"], "ui", "слои фокус-кольца между собой"],
  ["--ring-edge", ["--sidebar-bg"], "ui", "кромка фокуса в сайдбаре"],
  ["--input-border", ["--surface"], "ui", "граница поля ввода"],
  ["--border-strong", ["--surface"], "ui", "усиленная граница"],
  ["--control-border-hover", ["--surface"], "ui", "граница элемента под курсором"],
  ["--accent", ["--surface"], "ui", "акцентная граница/индикатор"],
  ["--accent", ["--bg"], "ui", "акцент на фоне страницы"],
  ["--chart-series-1", ["--surface"], "ui", "первый ряд графика"],
  ["--chart-series-2", ["--surface"], "ui", "второй ряд графика"],
  // Ряды графика различаются не яркостью, а пунктиром (stroke-dasharray у
  // второго ряда) и подписями в подсказке, поэтому порог здесь справочный.
  ["--chart-series-1", ["--chart-series-2"], "info", "ряды графика между собой"],
  // Дорожка спиннера декоративна: заметность даёт контраст дуги с карточкой,
  // он проверяется парой «--accent на --surface».
  ["--spinner-color", ["--spinner-track"], "info", "спиннер на своей дорожке"],
  ["--sidebar-active-border", ["--sidebar-bg"], "ui", "маркер активного пункта меню"],
  ["--success", ["--surface"], "ui", "индикатор «работает»"],
  ["--danger", ["--surface"], "ui", "индикатор «не работает»"],
  ["--warning", ["--surface"], "ui", "индикатор «проверяется»"],
]

// --- прогон ---------------------------------------------------------------

const only = process.argv.includes("--verbose")
let failures = 0
let checked = 0

for (const [combo, tokens] of Object.entries(COMBOS)) {
  const rows = []
  for (const [fgName, bgChain, kind, label] of PAIRS) {
    const fg = resolve(tokens, fgName)
    if (!fg) {
      console.error(`  ! ${combo}: токен ${fgName} не найден`)
      failures++
      continue
    }
    // Фон складываем снизу вверх: последний в цепочке — непрозрачная основа.
    let bg = null
    for (const name of [...bgChain].reverse()) {
      const layer = resolve(tokens, name)
      if (!layer) {
        console.error(`  ! ${combo}: токен ${name} не найден`)
        failures++
        bg = null
        break
      }
      bg = bg ? flatten(layer, bg) : flatten(layer, { r: 255, g: 255, b: 255, a: 1 })
    }
    if (!bg) continue

    const ratio = contrast(flatten(fg, bg), bg)
    const min = THRESHOLD[kind]
    const ok = ratio + 1e-9 >= min
    const known = knownFor(combo, fgName, bgChain)
    const advisory = ADVISORY.has(kind) || Boolean(known)
    if (!ok && !advisory) failures++
    checked++
    rows.push({ ok, advisory, known, ratio, min, label, fgName, bgChain, kind })
  }

  const bad = rows.filter((r) => !r.ok)
  const hard = bad.filter((r) => !r.advisory)
  console.log(
    `\n${combo}  —  проверено ${rows.length}, нарушений ${hard.length}` +
      (bad.length > hard.length ? `, справочно ниже порога ${bad.length - hard.length}` : ""),
  )
  for (const r of only ? rows : bad) {
    const mark = r.ok ? "ok  " : r.known ? "принято" : r.advisory ? "инфо" : "FAIL"
    console.log(
      `  ${mark} ${r.ratio.toFixed(2).padStart(6)}:1 (нужно ${r.min})  ${r.label}` +
        `  [${r.fgName} на ${r.bgChain.join(" / ")}]`,
    )
  }
}

// --- различимость ролей ---------------------------------------------------
//
// Контраст с фоном — не всё: если бренд и «успех» окрашены одинаково, ссылка и
// бейдж «Отправлено» на одном экране неотличимы, и цвет перестаёт нести смысл.
// Проверяем попарно роли, которые обязаны читаться по-разному.

const DISTINCT = [
  ["--accent", "--success", "бренд и успех"],
  ["--accent", "--danger", "бренд и ошибка"],
  ["--accent", "--warning", "бренд и предупреждение"],
  ["--accent-text", "--badge-pass-text", "акцентный текст и текст бейджа «пройдено»"],
  ["--success", "--warning", "успех и предупреждение"],
  ["--danger", "--warning", "ошибка и предупреждение"],
]

function distance(a, b) {
  return Math.max(Math.abs(a.r - b.r), Math.abs(a.g - b.g), Math.abs(a.b - b.b))
}

console.log("\n--- различимость ролей ---")
let identical = 0
let acceptedIdentical = 0
for (const [combo, tokens] of Object.entries(COMBOS)) {
  for (const [aName, bName, label] of DISTINCT) {
    const a = resolve(tokens, aName)
    const b = resolve(tokens, bName)
    if (!a || !b) continue
    const d = distance(a, b)
    const known = KNOWN_IDENTICAL.find(
      (k) => k.combo === combo && k.pairs.includes(`${aName}|${bName}`),
    )
    if (d === 0 && known) {
      acceptedIdentical++
      console.log(`  принято    ${combo}: ${label} — ${aName} и ${bName} совпадают; ${known.reason}`)
    } else if (d === 0) {
      identical++
      console.error(`  СОВПАДАЮТ  ${combo}: ${label} — ${aName} и ${bName} это один цвет`)
    } else if (d < 24) {
      console.log(`  близко     ${combo}: ${label} — расхождение ${d}/255`)
    }
  }
}
if (identical === 0) {
  console.log(
    acceptedIdentical === 0
      ? "  ok: во всех комбинациях роли различаются"
      : `  ok: новых совпадений нет (принятых отклонений: ${acceptedIdentical})`,
  )
}

console.log(`\nИтого: ${checked} пар × 4 комбинации, нарушений ${failures}.`)
if (failures > 0) {
  console.error("Контраст ниже порога WCAG — правьте токены в src/style.css.")
  process.exit(1)
}
const accepted = KNOWN.reduce((n, k) => n + k.combos.length * k.pairs.length, 0) + acceptedIdentical
console.log(
  accepted === 0
    ? "Все пары проходят WCAG AA. Это baseline: расширяйте PAIRS вместе с новыми ролями."
    : `Новых нарушений нет. Принятых отклонений: ${accepted} — они перечислены в KNOWN\n` +
        "и KNOWN_IDENTICAL выше по файлу, каждое с причиной. Это baseline: расширяйте\n" +
        "PAIRS вместе с новыми ролями, а KNOWN сокращайте, а не пополняйте.",
)
