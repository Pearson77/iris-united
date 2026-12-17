<script setup lang="ts">
import { computed, nextTick, onActivated, onBeforeUnmount, onDeactivated, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useStructureStore } from '@/stores/structure'
import { subdivisionTypeLabel, SUBDIVISION_TYPE_LABELS, type Subdivision, type SubdivisionType } from '@/api/subdivisions'
import ErrorBanner from '@/components/ErrorBanner.vue'
import Icon from '@/components/Icon.vue'

// Карта подразделений — полноэкранный холст в духе Miro, а не обычная
// страница: окно поверх приложения, по холсту двигаются перетаскиванием,
// масштаб — колесом мыши вокруг курсора, щипком на тач-экране или кнопками.
//
// Раскладка — классическое дерево сверху вниз: подчинённые стоят в ряд под
// своим подразделением, ветка шириной в сумму своих подветок, связи — S-кривые
// (вертикальный выход, изгиб в промежутке, вертикальный вход). Переносов нет:
// на бесконечном холсте ширина не ограничена.

const router = useRouter()
const store = useStructureStore()
const error = ref('')
const loading = computed(() => store.subdivisionsLoading && !store.hasLoadedSubdivisions)

const NODE_W = 240
const NODE_H = 124
const GAP_X = 32
const GAP_Y = 88
const ROOT_GAP = 72

interface MapNode {
  sub: Subdivision
  x: number
  y: number
}
interface MapEdge {
  key: string
  d: string
}

function sCurve(x1: number, y1: number, x2: number, y2: number): string {
  const mid = (y1 + y2) / 2
  return `M ${x1} ${y1} C ${x1} ${mid}, ${x2} ${mid}, ${x2} ${y2}`
}

const layout = computed(() => {
  const items = store.subdivisions
  const known = new Set(items.map((s) => s.id))
  const children = new Map<number, Subdivision[]>()
  const roots: Subdivision[] = []
  // Порядок store.subdivisions уже «администрация, кафедры, остальные» — его и
  // держим среди братьев. Вышестоящее вне области видимости — значит, корень.
  for (const s of items) {
    if (s.parent_id != null && known.has(s.parent_id) && s.parent_id !== s.id) {
      const list = children.get(s.parent_id) ?? []
      list.push(s)
      children.set(s.parent_id, list)
    } else {
      roots.push(s)
    }
  }

  // Подстраховка от цикла в данных: бэкенд его не допускает, но карта не
  // должна зависнуть, если он всё же появится.
  const width = new Map<number, number>()
  const seen = new Set<number>()
  const kidsOf = (s: Subdivision) => (children.get(s.id) ?? []).filter((k) => width.has(k.id))
  function measure(s: Subdivision): number {
    seen.add(s.id)
    const kids = (children.get(s.id) ?? []).filter((k) => !seen.has(k.id))
    const kidsWidth = kids.reduce((sum, k, i) => sum + measure(k) + (i ? GAP_X : 0), 0)
    const w = Math.max(NODE_W, kidsWidth)
    width.set(s.id, w)
    return w
  }

  const nodes: MapNode[] = []
  const edges: MapEdge[] = []
  const placed = new Set<number>()
  let bottom = 0

  function place(s: Subdivision, left: number, top: number) {
    if (placed.has(s.id)) return
    placed.add(s.id)
    const w = width.get(s.id) ?? NODE_W
    const x = left + (w - NODE_W) / 2
    nodes.push({ sub: s, x, y: top })
    bottom = Math.max(bottom, top + NODE_H)
    const kids = kidsOf(s)
    const kidsWidth = kids.reduce((sum, k, i) => sum + (width.get(k.id) ?? NODE_W) + (i ? GAP_X : 0), 0)
    const childTop = top + NODE_H + GAP_Y
    let cursor = left + (w - kidsWidth) / 2
    for (const k of kids) {
      const kw = width.get(k.id) ?? NODE_W
      edges.push({ key: `${s.id}-${k.id}`, d: sCurve(x + NODE_W / 2, top + NODE_H, cursor + kw / 2, childTop) })
      place(k, cursor, childTop)
      cursor += kw + GAP_X
    }
  }

  let left = 0
  for (const r of roots) {
    const w = measure(r)
    place(r, left, 0)
    left += w + ROOT_GAP
  }
  return { nodes, edges, width: Math.max(left - ROOT_GAP, NODE_W), height: Math.max(bottom, NODE_H) }
})

// --- Камера ---------------------------------------------------------------------
// Точка холста (wx, wy) видна на экране в (x + wx * scale, y + wy * scale).
const stage = ref<HTMLDivElement | null>(null)
const view = ref({ x: 0, y: 0, scale: 1 })
// Плавность только для кнопок и клавиш: при перетаскивании и колесе она
// давала бы отставание от руки.
const animated = ref(false)
let animTimer: number | undefined

// Чёткость текста. Пока холст движется, слой карты держим отдельной
// GPU-текстурой (`will-change: transform`) — так перетаскивание и масштаб
// плавные. Но такую текстуру браузер растеризует один раз и дальше просто
// растягивает: после приближения текст оставался размытым, пока наведение не
// заставляло перерисовать карточку. Поэтому подсказку снимаем, как только
// движение стихло, — браузер перерисовывает слой в итоговом масштабе.
const moving = ref(false)
let settleTimer: number | undefined
const SETTLE_MS = 160

function markMoving(extraMs = 0) {
  moving.value = true
  window.clearTimeout(settleTimer)
  settleTimer = window.setTimeout(() => (moving.value = false), SETTLE_MS + extraMs)
}

const MIN_SCALE = 0.15
const MAX_SCALE = 2.5
const clampScale = (s: number) => Math.min(MAX_SCALE, Math.max(MIN_SCALE, s))

function stageSize() {
  const el = stage.value
  return { w: el?.clientWidth ?? window.innerWidth, h: el?.clientHeight ?? window.innerHeight }
}

function setView(next: { x: number; y: number; scale: number }, animate = false) {
  window.clearTimeout(animTimer)
  animated.value = animate
  if (animate) animTimer = window.setTimeout(() => (animated.value = false), 260)
  // Анимация кнопок идёт 250 мс — текстуру держим, пока она не закончится.
  markMoving(animate ? 260 : 0)
  view.value = next
}

/** Масштаб вокруг точки экрана: то, что под курсором, остаётся под курсором. */
function zoomAt(nextScale: number, cx: number, cy: number, animate = false) {
  const { x, y, scale } = view.value
  const s = clampScale(nextScale)
  const k = s / scale
  setView({ x: cx - (cx - x) * k, y: cy - (cy - y) * k, scale: s }, animate)
}

function zoomBy(factor: number) {
  const { w, h } = stageSize()
  zoomAt(view.value.scale * factor, w / 2, h / 2, true)
}

// Поля вокруг карты при «вписать»: сверху — под панель заголовка (на телефоне
// под ней ещё легенда), снизу — под панель управления.
function fitPad() {
  const phone = stageSize().w < 640
  return { top: phone ? 144 : 88, bottom: 88, side: phone ? 16 : 40 }
}

function fitScale() {
  const { w, h } = stageSize()
  const L = layout.value
  const pad = fitPad()
  return Math.min(1, (w - pad.side * 2) / L.width, (h - pad.top - pad.bottom) / L.height)
}

function fitAll(animate = true) {
  const { w, h } = stageSize()
  const L = layout.value
  const pad = fitPad()
  const s = clampScale(fitScale())
  setView(
    {
      scale: s,
      x: (w - L.width * s) / 2,
      y: pad.top + Math.max(0, (h - pad.top - pad.bottom - L.height * s) / 2),
    },
    animate,
  )
}

/** Первый вид: вся карта, если она читается; иначе — верх иерархии крупно. */
function initialView() {
  const L = layout.value
  if (fitScale() >= 0.6 || !L.nodes.length) {
    fitAll(false)
    return
  }
  const { w } = stageSize()
  const s = w < 640 ? 0.8 : 0.9
  const top = L.nodes.reduce((a, b) => (b.y < a.y || (b.y === a.y && b.x < a.x) ? b : a))
  // Центрируем по верхнему блоку, если вся ширина не влезает.
  const anchorX = L.width * s <= w ? L.width / 2 : top.x + NODE_W / 2
  setView({ scale: s, x: w / 2 - anchorX * s, y: fitPad().top })
}

function resetZoom() {
  const { w, h } = stageSize()
  zoomAt(1, w / 2, h / 2, true)
}

// --- Мышь, тач, колесо ---------------------------------------------------------
// Перетаскивание начинается с любого места, в том числе с блока: клик по блоку
// открывает подразделение, только если холст не сдвинулся. Захват указателя —
// лишь после начала перетаскивания: захваченный сразу, он увёл бы `click` с
// ссылки на холст, и блоки перестали бы открываться.
const pointers = new Map<number, { x: number; y: number }>()
let panStart: { px: number; py: number; x: number; y: number } | null = null
let pinchStart: { dist: number; scale: number; cx: number; cy: number; x: number; y: number } | null = null
let moved = false
const dragging = ref(false)

function localPoint(e: { clientX: number; clientY: number }) {
  const r = stage.value!.getBoundingClientRect()
  return { x: e.clientX - r.left, y: e.clientY - r.top }
}

function startPinch() {
  const [a, b] = [...pointers.values()]
  const { x, y, scale } = view.value
  pinchStart = {
    dist: Math.hypot(a.x - b.x, a.y - b.y) || 1,
    scale,
    cx: (a.x + b.x) / 2,
    cy: (a.y + b.y) / 2,
    x,
    y,
  }
  panStart = null
}

function onPointerDown(e: PointerEvent) {
  if (e.pointerType === 'mouse' && e.button !== 0) return
  if ((e.target as HTMLElement).closest('.map-ui')) return
  const p = localPoint(e)
  pointers.set(e.pointerId, p)
  moved = false
  if (pointers.size === 2) startPinch()
  else if (pointers.size === 1) panStart = { px: p.x, py: p.y, x: view.value.x, y: view.value.y }
}

function onPointerMove(e: PointerEvent) {
  if (!pointers.has(e.pointerId)) return
  const p = localPoint(e)
  pointers.set(e.pointerId, p)
  if (pinchStart && pointers.size >= 2) {
    const [a, b] = [...pointers.values()]
    const s = clampScale(pinchStart.scale * (Math.hypot(a.x - b.x, a.y - b.y) / pinchStart.dist))
    const k = s / pinchStart.scale
    const cx = (a.x + b.x) / 2
    const cy = (a.y + b.y) / 2
    // Щипок и масштабирует вокруг центра пальцев, и двигает холст за ними.
    setView({ scale: s, x: cx - (pinchStart.cx - pinchStart.x) * k, y: cy - (pinchStart.cy - pinchStart.y) * k })
    moved = true
    return
  }
  if (!panStart) return
  const dx = p.x - panStart.px
  const dy = p.y - panStart.py
  if (!moved && Math.hypot(dx, dy) < 4) return
  if (!moved) {
    moved = true
    dragging.value = true
    stage.value?.setPointerCapture(e.pointerId)
  }
  setView({ scale: view.value.scale, x: panStart.x + dx, y: panStart.y + dy })
}

function onPointerUp(e: PointerEvent) {
  pointers.delete(e.pointerId)
  if (pointers.size < 2) pinchStart = null
  if (pointers.size === 1) {
    // Второй палец убран — продолжаем двигать оставшимся, без рывка.
    const [p] = [...pointers.values()]
    panStart = { px: p.x, py: p.y, x: view.value.x, y: view.value.y }
  } else if (pointers.size === 0) {
    panStart = null
    dragging.value = false
  }
}

// Клик после перетаскивания гасим на фазе захвата у холста: обработчик
// RouterLink срабатывает раньше обработчика на самой ссылке и успел бы открыть
// подразделение до preventDefault.
function onClickCapture(e: MouseEvent) {
  if (!moved) return
  moved = false
  e.preventDefault()
  e.stopPropagation()
}

function onWheel(e: WheelEvent) {
  e.preventDefault()
  // Строки и страницы (Firefox, некоторые мыши) — к пикселям.
  const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? stageSize().h : 1
  const p = localPoint(e)
  // Щипок на тачпаде приходит колесом с ctrlKey и мелкими шагами — ему нужен
  // более чувствительный коэффициент.
  const k = e.ctrlKey ? 0.01 : 0.0015
  zoomAt(view.value.scale * Math.exp(-e.deltaY * unit * k), p.x, p.y)
}

function onKeydown(e: KeyboardEvent) {
  const target = e.target as HTMLElement | null
  if (target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)) return
  const step = 80
  const { x, y, scale } = view.value
  switch (e.key) {
    case '+':
    case '=':
      zoomBy(1.25)
      break
    case '-':
    case '_':
      zoomBy(0.8)
      break
    case '0':
      resetZoom()
      break
    case '1':
      fitAll()
      break
    case 'ArrowLeft':
      setView({ scale, x: x + step, y }, true)
      break
    case 'ArrowRight':
      setView({ scale, x: x - step, y }, true)
      break
    case 'ArrowUp':
      setView({ scale, x, y: y + step }, true)
      break
    case 'ArrowDown':
      setView({ scale, x, y: y - step }, true)
      break
    default:
      return
  }
  e.preventDefault()
}

// Точечная сетка холста двигается и масштабируется вместе с картой.
const gridStyle = computed(() => {
  const size = 24 * view.value.scale
  return {
    backgroundSize: `${size}px ${size}px`,
    backgroundPosition: `${view.value.x}px ${view.value.y}px`,
  }
})

const TYPE_KEYS = Object.keys(SUBDIVISION_TYPE_LABELS) as SubdivisionType[]

function staffLabel(n: number): string {
  const mod10 = n % 10
  const mod100 = n % 100
  if (mod10 === 1 && mod100 !== 11) return `${n} сотрудник`
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return `${n} сотрудника`
  return `${n} сотрудников`
}

function goBack() {
  router.push('/structure/subdivisions')
}

async function load(force = false) {
  error.value = ''
  try {
    await store.ensureSubdivisionsLoaded(force)
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Не удалось загрузить подразделения'
  }
}

// Первый вид ставим, когда есть и размеры окна, и данные.
let initialized = false
watch(
  () => layout.value.nodes.length,
  async (count) => {
    if (initialized || !count) return
    await nextTick()
    initialized = true
    initialView()
  },
  { immediate: true },
)

// Страницы приложения живут в KeepAlive (AppLayout): уходя с карты, компонент
// не размонтируется, а деактивируется. Холст телепортирован в body и сам не
// исчезнет — поэтому его показ, блокировку прокрутки страницы и клавиши
// включаем и выключаем по активации, а не по монтированию.
const active = ref(false)
let prevOverflow = ''

function enter() {
  if (active.value) return
  active.value = true
  prevOverflow = document.documentElement.style.overflow
  document.documentElement.style.overflow = 'hidden'
  window.addEventListener('keydown', onKeydown)
  nextTick(() => stage.value?.focus({ preventScroll: true }))
}
function leave() {
  if (!active.value) return
  active.value = false
  document.documentElement.style.overflow = prevOverflow
  window.removeEventListener('keydown', onKeydown)
  pointers.clear()
  panStart = null
  pinchStart = null
  dragging.value = false
}

// Колесо вешаем вручную: без `passive: false` нельзя погасить прокрутку
// страницы, а Vue по умолчанию такого слушателя не ставит.
onMounted(() => {
  stage.value?.addEventListener('wheel', onWheel, { passive: false })
  enter()
  load(true)
})
// Первую активацию KeepAlive присылает сразу после монтирования — enter()
// идемпотентен; при возврате на карту данные освежаем, вид сохраняется.
onActivated(() => {
  if (active.value) return
  enter()
  load(true)
})
onDeactivated(leave)
onBeforeUnmount(() => {
  leave()
  stage.value?.removeEventListener('wheel', onWheel)
  window.clearTimeout(animTimer)
  window.clearTimeout(settleTimer)
})
</script>

<template>
  <Teleport to="body">
    <div
      v-show="active"
      ref="stage"
      class="map-stage"
      :class="{ 'is-dragging': dragging }"
      :style="gridStyle"
      tabindex="-1"
      role="application"
      aria-label="Карта подразделений. Перетаскивайте холст, колесо мыши — масштаб."
      @pointerdown="onPointerDown"
      @pointermove="onPointerMove"
      @pointerup="onPointerUp"
      @pointercancel="onPointerUp"
      @click.capture="onClickCapture"
    >
      <div
        class="map-world"
        :class="{ 'is-animated': animated, 'is-moving': moving }"
        :style="{ transform: `translate(${view.x}px, ${view.y}px) scale(${view.scale})` }"
      >
        <svg
          class="map-edges"
          :width="layout.width"
          :height="layout.height"
          :style="{ width: `${layout.width}px`, height: `${layout.height}px` }"
          aria-hidden="true"
        >
          <!-- Прозрачность — на группе: у соседних связей общие участки у выхода из
               блока, и полупрозрачные линии, наложившись, дали бы яркие пятна. -->
          <g class="map-edge-group">
            <path v-for="edge in layout.edges" :key="edge.key" :d="edge.d" />
          </g>
        </svg>
        <RouterLink
          v-for="node in layout.nodes"
          :key="node.sub.id"
          :to="`/structure/subdivisions/${node.sub.id}`"
          class="map-node"
          :class="`type-${node.sub.type}`"
          :style="{ left: `${node.x}px`, top: `${node.y}px` }"
          draggable="false"
        >
          <span class="map-node-type">{{ subdivisionTypeLabel(node.sub.type) }}</span>
          <span class="map-node-name" :title="node.sub.name">{{ node.sub.name }}</span>
          <span class="map-node-meta">
            <span class="map-node-head">{{ node.sub.head?.full_name ?? 'Руководитель не назначен' }}</span>
            <span>{{ staffLabel(node.sub.staff_count) }}</span>
          </span>
        </RouterLink>
      </div>

      <!-- Панели поверх холста -->
      <header class="map-ui map-topbar">
        <button class="btn btn-secondary btn-sm" type="button" aria-label="К подразделениям" @click="goBack">
          <Icon name="arrow-left" :size="16" /><span class="map-back-label">К подразделениям</span>
        </button>
        <h1 class="map-title">Карта подразделений</h1>
      </header>

      <div v-if="loading || error || !layout.nodes.length" class="map-ui map-status">
        <ErrorBanner v-if="error" :message="error" @retry="() => load(true)" />
        <p v-else-if="loading">Загрузка подразделений…</p>
        <p v-else>Подразделения не найдены</p>
      </div>

      <ul class="map-ui map-legend" aria-label="Типы подразделений">
        <li v-for="t in TYPE_KEYS" :key="t" :class="`type-${t}`">{{ SUBDIVISION_TYPE_LABELS[t] }}</li>
      </ul>

      <div class="map-ui map-controls" role="toolbar" aria-label="Управление картой">
        <button class="icon-btn" type="button" title="Уменьшить (−)" aria-label="Уменьшить" @click="zoomBy(0.8)">
          <Icon name="minus" :size="16" />
        </button>
        <button class="map-zoom-value" type="button" title="Масштаб 100% (0)" @click="resetZoom">
          {{ Math.round(view.scale * 100) }}%
        </button>
        <button class="icon-btn" type="button" title="Увеличить (+)" aria-label="Увеличить" @click="zoomBy(1.25)">
          <Icon name="plus" :size="16" />
        </button>
        <span class="map-controls-sep" aria-hidden="true" />
        <button class="btn btn-ghost btn-sm" type="button" title="Показать всю карту (1)" @click="fitAll()">
          Вся карта
        </button>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
/* Над шапкой и нижней навигацией приложения (до 60), под модалками (100) и
   тостами (1000). */
.map-stage {
  position: fixed;
  inset: 0;
  z-index: 90;
  overflow: hidden;
  background-color: var(--bg);
  background-image: radial-gradient(circle, var(--border-strong) 1px, transparent 1.2px);
  cursor: grab;
  touch-action: none;
  user-select: none;
  outline: none;
}
.map-stage.is-dragging {
  cursor: grabbing;
}

.map-world {
  position: absolute;
  top: 0;
  left: 0;
  transform-origin: 0 0;
}
/* Только на время движения — см. `moving` в скрипте. */
.map-world.is-moving {
  will-change: transform;
}
.map-world.is-animated {
  transition: transform 0.25s ease;
}
/* Размер задан явно и без max-width: у «мира» нулевые размеры, и глобальное
   ограничение svg шириной родителя схлопнуло бы слой связей в ноль. */
.map-edges {
  position: absolute;
  top: 0;
  left: 0;
  max-width: none;
  overflow: visible;
}
.map-edge-group {
  opacity: 0.5;
}
.map-edges path {
  fill: none;
  stroke: var(--muted);
  stroke-width: 1.5;
}

.map-node {
  position: absolute;
  display: flex;
  flex-direction: column;
  gap: 4px;
  box-sizing: border-box;
  width: 240px;
  height: 124px;
  padding: 10px 12px 10px 14px;
  border: 1px solid var(--border);
  border-left-width: 4px;
  border-radius: 12px;
  background: var(--surface-solid);
  box-shadow: var(--shadow);
  color: var(--text);
  text-decoration: none;
  overflow: hidden;
  cursor: inherit;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}
.map-stage:not(.is-dragging) .map-node {
  cursor: pointer;
}
.map-node:hover,
.map-node:focus-visible {
  box-shadow: var(--shadow-strong);
}
.map-node:focus-visible {
  outline: 2px solid var(--accent-ring);
  outline-offset: 2px;
}
.map-node-type {
  font-size: 0.72rem;
  font-weight: 600;
  letter-spacing: 0.04em;
  text-transform: uppercase;
}
.map-node-name {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  color: var(--heading);
  font-weight: 600;
  line-height: 1.25;
}
.map-node-meta {
  display: flex;
  flex-direction: column;
  margin-top: auto;
  color: var(--text-muted);
  font-size: 0.8rem;
  line-height: 1.3;
}
.map-node-head {
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

/* Цвет типа: полоса блока, подпись типа, маркер легенды, рамка при наведении.
   Линтер токенов не пускает локальные custom properties — поэтому по правилу
   на тип. */
.map-node.type-administration {
  border-left-color: var(--accent);
}
.map-node.type-administration .map-node-type {
  color: var(--accent-text);
}
.map-node.type-department {
  border-left-color: var(--success);
}
.map-node.type-department .map-node-type {
  color: var(--success);
}
.map-node.type-unit {
  border-left-color: var(--warning);
}
.map-node.type-unit .map-node-type {
  color: var(--warning);
}
.map-node.type-administration:hover,
.map-node.type-administration:focus-visible {
  border-color: var(--accent);
}
.map-node.type-department:hover,
.map-node.type-department:focus-visible {
  border-color: var(--success);
}
.map-node.type-unit:hover,
.map-node.type-unit:focus-visible {
  border-color: var(--warning);
}
.map-legend .type-administration::before {
  background-color: var(--accent);
}
.map-legend .type-department::before {
  background-color: var(--success);
}
.map-legend .type-unit::before {
  background-color: var(--warning);
}

/* --- Панели интерфейса поверх холста --- */
.map-ui {
  position: absolute;
  cursor: default;
  border: 1px solid var(--border);
  border-radius: 12px;
  background: var(--surface-solid);
  box-shadow: var(--shadow-strong);
}

.map-topbar {
  top: calc(12px + var(--safe-top));
  left: calc(12px + var(--safe-left));
  display: flex;
  align-items: center;
  gap: 14px;
  max-width: calc(100% - 24px);
  padding: 8px 16px 8px 8px;
}
.map-title {
  min-width: 0;
  margin: 0;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  color: var(--heading);
  font-size: 1rem;
  line-height: 1.3;
}

.map-status {
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  padding: 16px 20px;
  color: var(--text-muted);
}
.map-status p {
  margin: 0;
}

.map-legend {
  bottom: calc(12px + var(--safe-bottom));
  left: calc(12px + var(--safe-left));
  display: flex;
  flex-wrap: wrap;
  gap: 6px 16px;
  margin: 0;
  padding: 10px 14px;
  list-style: none;
  color: var(--text-muted);
  font-size: 0.85rem;
}
.map-legend li {
  display: flex;
  align-items: center;
  gap: 6px;
}
.map-legend li::before {
  content: '';
  width: 10px;
  height: 10px;
  border-radius: 3px;
}

.map-controls {
  right: calc(12px + var(--safe-right));
  bottom: calc(12px + var(--safe-bottom));
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 6px;
}
.map-zoom-value {
  min-width: 56px;
  padding: 6px 4px;
  border: 0;
  border-radius: 8px;
  background: transparent;
  color: var(--text);
  font: inherit;
  font-variant-numeric: tabular-nums;
  cursor: pointer;
}
.map-zoom-value:hover {
  background: var(--accent-ghost);
}
.map-controls-sep {
  width: 1px;
  height: 22px;
  margin: 0 4px;
  background: var(--border);
}

/* На телефоне легенда уходит наверх под заголовок, чтобы не спорить с
   панелью масштаба за нижний край. */
@media (max-width: 640px) {
  .map-back-label {
    display: none;
  }
  .map-legend {
    top: calc(78px + var(--safe-top));
    bottom: auto;
    font-size: 0.8rem;
  }
  .map-controls {
    left: calc(12px + var(--safe-left));
    right: calc(12px + var(--safe-right));
    justify-content: center;
  }
}
</style>
