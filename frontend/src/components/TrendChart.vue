<template>
  <section class="trend-panel" :class="{ panel: !embedded }">
    <header class="section-head">
      <h2>{{ title }}</h2>
      <span class="trend-meta">{{ subtitle }}</span>
    </header>
    <p v-if="summary" class="trend-summary">
      <span class="trend-summary-value">{{ formatNum(summary.value) }}</span>
      <MetricDelta v-if="summary.delta != null" :tone="deltaTone">{{ deltaText }}</MetricDelta>
    </p>
    <div v-if="!points.length" class="trend-empty">
      Пока нет данных.
    </div>
    <div v-else class="trend-chart-wrap" @pointerleave="hoverIndex = null">
      <svg
        class="trend-chart"
        viewBox="0 0 800 280"
        role="img"
        :aria-label="title"
        preserveAspectRatio="none"
      >
        <defs>
          <!-- Заливка основного ряда выводится из --accent, а не задана литералом:
               иначе она не следует ни за темой, ни за выбранной цветовой схемой.
               stop-color задан в CSS, а не атрибутом: var() в presentation-
               атрибутах SVG не раскрывается. -->
          <linearGradient id="trend-fill" x1="0" x2="0" y1="0" y2="1">
            <stop offset="0%" class="trend-fill-top" />
            <stop offset="100%" class="trend-fill-bottom" />
          </linearGradient>
          <linearGradient id="trend-fill-sec" x1="0" x2="0" y1="0" y2="1">
            <stop offset="0%" class="trend-fill-sec-top" />
            <stop offset="100%" class="trend-fill-sec-bottom" />
          </linearGradient>
        </defs>
        <g v-for="gridY in gridLines" :key="gridY" class="trend-grid">
          <line x1="40" :y1="gridY" x2="780" :y2="gridY" />
        </g>
        <path v-if="hasSecondary" :d="secondaryArea" class="trend-area-sec" />
        <path v-if="hasSecondary" :d="secondaryLine" class="trend-line-sec" />
        <path :d="areaPath" class="trend-area" />
        <path :d="linePath" class="trend-line" />
        <!-- Вертикальная направляющая к активной точке -->
        <line
          v-if="activePoint"
          class="trend-guide"
          :x1="activePoint.x"
          :y1="top"
          :x2="activePoint.x"
          :y2="top + chartHeight"
        />
        <g v-for="point in plottedPoints" :key="point.label">
          <circle :cx="point.x" :cy="point.y" r="4" class="trend-dot" />
          <text v-if="point.showLabel" :x="point.x" y="254" text-anchor="middle" class="trend-label">{{ point.label }}</text>
        </g>
        <g v-if="hasSecondary">
          <g v-for="point in secondaryPlotted" :key="'s' + point.label">
            <circle :cx="point.x" :cy="point.y" r="3" class="trend-dot-sec" />
          </g>
        </g>
        <!-- Подсветка активных точек -->
        <circle v-if="activeSecondary" class="trend-dot-active-sec" :cx="activeSecondary.x" :cy="activeSecondary.y" r="5" />
        <circle v-if="activePoint" class="trend-dot-active" :cx="activePoint.x" :cy="activePoint.y" r="6" />
        <text x="16" y="32" class="trend-axis">{{ maxValue }}</text>
        <text x="16" y="248" class="trend-axis">0</text>
        <!-- Прозрачные зоны наведения: наведение в любом месте столбца
             подсвечивает ближайшую точку и показывает подсказку. -->
        <rect
          v-for="band in hitBands"
          :key="'h' + band.index"
          class="trend-hit"
          :x="band.x"
          y="0"
          :width="band.width"
          height="280"
          @pointerenter="hoverIndex = band.index"
          @pointerdown="hoverIndex = band.index"
        />
      </svg>
      <!-- HTML-подсказка поверх SVG: позиционируется в процентах, т.к.
           preserveAspectRatio="none" отображает координаты viewBox линейно. -->
      <div v-if="hoverInfo" class="trend-tooltip" :style="tooltipStyle">
        <div class="trend-tooltip-date">{{ hoverInfo.label }}</div>
        <div class="trend-tooltip-row">
          <span class="trend-tooltip-swatch primary"></span>
          <span class="trend-tooltip-name">{{ valueLabel }}</span>
          <b class="trend-tooltip-val">{{ formatNum(hoverInfo.value) }}</b>
        </div>
        <div v-if="hoverInfo.secondaryValue !== null" class="trend-tooltip-row">
          <span class="trend-tooltip-swatch secondary"></span>
          <span class="trend-tooltip-name">{{ secondaryLabel }}</span>
          <b class="trend-tooltip-val">{{ formatNum(hoverInfo.secondaryValue) }}</b>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue'
import MetricDelta from '@/components/MetricDelta.vue'

type TrendPoint = {
  label: string
  value: number
}

/** Сводка над графиком: текущее значение и его изменение за период. */
export type TrendSummary = {
  value: number
  /** Изменение в долях (0.042 → «4,2%»). Без значения бейдж не показывается. */
  delta?: number | null
  /** За какой период посчитана дельта, например «за неделю». */
  deltaLabel?: string
}

const props = withDefaults(
  defineProps<{
    title: string
    subtitle?: string
    points: TrendPoint[]
    secondary?: TrendPoint[]
    valueLabel?: string
    secondaryLabel?: string
    /** Встраивание в уже оформленную карточку без второй рамки и фона. */
    embedded?: boolean
    /** Крупное число рядом с графиком: сам график показывает форму, но не величину. */
    summary?: TrendSummary | null
  }>(),
  {
    valueLabel: 'Заявления',
    secondaryLabel: 'Доп. ряд',
    embedded: false,
    summary: null,
  },
)

const deltaTone = computed<'positive' | 'negative' | 'neutral'>(() => {
  const d = props.summary?.delta
  if (d == null || d === 0) return 'neutral'
  return d > 0 ? 'positive' : 'negative'
})

const deltaText = computed(() => {
  const d = props.summary?.delta
  if (d == null) return ''
  const pct = Math.abs(d * 100).toLocaleString('ru-RU', { maximumFractionDigits: 1 })
  // Знак несёт стрелка бейджа, поэтому в тексте только модуль; для нуля стрелки
  // нет и знак не нужен тем более. Подпись периода склеивается здесь, а не в
  // шаблоне: Vue схлопывает ведущий пробел в содержимом тега.
  const label = props.summary?.deltaLabel
  return label ? `${pct}% ${label}` : `${pct}%`
})

const hasSecondary = computed(() => props.secondary && props.secondary.length > 0)

const allValues = computed(() => {
  const vals = props.points.map((p) => p.value)
  if (hasSecondary.value) {
    vals.push(...(props.secondary || []).map((p) => p.value))
  }
  return vals
})

const maxValue = computed(() => Math.max(0, ...allValues.value))
const usableMax = computed(() => (maxValue.value > 0 ? maxValue.value : 1))
const chartWidth = 740
const chartHeight = 200
const top = 36
const left = 40

// При большом числе точек показываем каждую N-ю подпись, а также первую и последнюю.
const MAX_LABELS = 10

function plotPoints(points: TrendPoint[], withLabels: boolean) {
  const step = withLabels ? Math.max(1, Math.ceil(points.length / MAX_LABELS)) : 0
  return points.map((point, index) => {
    const x = points.length === 1 ? left + chartWidth / 2 : left + (index * chartWidth) / (points.length - 1)
    const y = top + chartHeight - (point.value / usableMax.value) * chartHeight
    const showLabel = withLabels && (index % step === 0 || index === points.length - 1)
    return { ...point, x, y, showLabel }
  })
}

const plottedPoints = computed(() => plotPoints(props.points, true))
const secondaryPlotted = computed(() => hasSecondary.value ? plotPoints(props.secondary || [], false) : [])

function makePath(pts: Array<{ x: number; y: number }>) {
  if (!pts.length) return ''
  return pts.map((p, i) => `${i === 0 ? 'M' : 'L'} ${p.x} ${p.y}`).join(' ')
}

function makeArea(pts: Array<{ x: number; y: number }>) {
  if (!pts.length) return ''
  const first = pts[0]
  const last = pts[pts.length - 1]
  return `${makePath(pts)} L ${last.x} ${top + chartHeight} L ${first.x} ${top + chartHeight} Z`
}

const linePath = computed(() => makePath(plottedPoints.value))
const areaPath = computed(() => makeArea(plottedPoints.value))
const secondaryLine = computed(() => makePath(secondaryPlotted.value))
const secondaryArea = computed(() => makeArea(secondaryPlotted.value))

const gridLines = computed(() => [36, 86, 136, 186, 236])

// --- Интерактивные подсказки ---
const hoverIndex = ref<number | null>(null)

// Прозрачные зоны наведения по столбцам: каждая тянется до середины между
// соседними точками, покрывая всю ширину графика, чтобы навести можно было
// не строго в точку, а куда угодно рядом.
const hitBands = computed(() => {
  const pts = plottedPoints.value
  return pts.map((p, i) => {
    const prev = pts[i - 1]
    const next = pts[i + 1]
    const x0 = prev ? (prev.x + p.x) / 2 : 0
    const x1 = next ? (p.x + next.x) / 2 : 800
    return { index: i, x: x0, width: Math.max(0, x1 - x0) }
  })
})

const activePoint = computed(() =>
  hoverIndex.value === null ? null : plottedPoints.value[hoverIndex.value] ?? null,
)
const activeSecondary = computed(() =>
  hoverIndex.value === null || !hasSecondary.value ? null : secondaryPlotted.value[hoverIndex.value] ?? null,
)

// MM-DD (из snapshot_date) -> DD.MM для подписи в подсказке.
function formatLabel(label: string) {
  const parts = label.split('-')
  return parts.length === 2 ? `${parts[1]}.${parts[0]}` : label
}

function formatNum(n: number) {
  return n.toLocaleString('ru-RU')
}

const hoverInfo = computed(() => {
  const p = activePoint.value
  if (!p) return null
  const sec = activeSecondary.value
  return {
    label: formatLabel(p.label),
    value: p.value,
    secondaryValue: sec ? sec.value : null,
    leftPct: (p.x / 800) * 100,
    topPct: (p.y / 280) * 100,
  }
})

const tooltipStyle = computed(() => {
  const info = hoverInfo.value
  if (!info) return {}
  // У краёв прижимаем подсказку, чтобы она не выходила за границы графика.
  const translateX = info.leftPct <= 16 ? '0%' : info.leftPct >= 84 ? '-100%' : '-50%'
  // Для точек у верхнего края разворачиваем подсказку вниз.
  const translateY = info.topPct < 26 ? 'calc(14px)' : 'calc(-100% - 14px)'
  return {
    left: `${info.leftPct}%`,
    top: `${info.topPct}%`,
    transform: `translate(${translateX}, ${translateY})`,
  }
})
</script>

<style scoped>
.trend-summary {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin: 4px 0 8px;
}
.trend-summary-value {
  font-size: 1.75rem;
  font-weight: 800;
  line-height: 1.1;
  letter-spacing: -0.02em;
  font-variant-numeric: tabular-nums;
  color: var(--heading);
}

.trend-chart-wrap {
  position: relative;
}
/* display:block убирает инлайновый зазор под SVG, чтобы высота обёртки точно
   совпадала с высотой графика — иначе процентное позиционирование подсказки
   по вертикали слегка «уезжает». */
.trend-chart-wrap .trend-chart {
  display: block;
}

/* primary-заливка использует градиент из <defs>; без этого правила SVG
   заливает область под кривой дефолтным чёрным. */
.trend-area {
  fill: url(#trend-fill);
}
.trend-fill-top {
  stop-color: color-mix(in srgb, var(--chart-series-1) 28%, transparent);
}
.trend-fill-bottom {
  stop-color: color-mix(in srgb, var(--chart-series-1) 2%, transparent);
}
.trend-fill-sec-top {
  stop-color: color-mix(in srgb, var(--chart-series-2) 22%, transparent);
}
.trend-fill-sec-bottom {
  stop-color: color-mix(in srgb, var(--chart-series-2) 2%, transparent);
}
.trend-line-sec {
  fill: none;
  stroke: var(--chart-series-2);
  stroke-width: 3;
  stroke-linecap: round;
  stroke-linejoin: round;
  stroke-dasharray: 6 3;
}
.trend-area-sec {
  fill: url(#trend-fill-sec);
}
.trend-dot-sec {
  fill: var(--chart-series-2);
}

.trend-guide {
  stroke: var(--accent);
  stroke-width: 1;
  stroke-dasharray: 4 4;
  opacity: 0.5;
}
.trend-dot-active {
  fill: var(--chart-series-1);
  stroke: var(--surface);
  stroke-width: 2;
}
.trend-dot-active-sec {
  fill: var(--chart-series-2);
  stroke: var(--surface);
  stroke-width: 2;
}
.trend-hit {
  fill: transparent;
  cursor: pointer;
}

.trend-tooltip {
  position: absolute;
  z-index: 2;
  pointer-events: none;
  min-width: 108px;
  padding: 8px 10px;
  border-radius: 10px;
  border: 1px solid var(--border);
  background: var(--surface-solid);
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.18);
  font-size: 12px;
  line-height: 1.35;
}
.trend-tooltip-date {
  color: var(--muted);
  font-size: 11px;
  margin-bottom: 4px;
}
.trend-tooltip-row {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--heading);
  white-space: nowrap;
}
.trend-tooltip-row + .trend-tooltip-row {
  margin-top: 2px;
}
.trend-tooltip-swatch {
  width: 9px;
  height: 9px;
  border-radius: 50%;
  flex-shrink: 0;
}
.trend-tooltip-swatch.primary {
  background: var(--chart-series-1);
}
.trend-tooltip-swatch.secondary {
  background: var(--chart-series-2);
}
.trend-tooltip-name {
  color: var(--muted);
}
.trend-tooltip-val {
  margin-left: auto;
  color: var(--heading);
}
</style>
