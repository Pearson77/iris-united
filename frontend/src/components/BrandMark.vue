<script setup lang="ts">
// Знак ИРИС — монограмма «И». Два варианта из брендбука:
//   tile   (1A) — скруглённая плашка, глиф вывернут в --on-accent. Шапка,
//                 экран входа, фавикон.
//   circle (1B) — кольцо, глиф акцентный. Зарезервирован под аватарку бота в
//                 MAX и Telegram: круг — родная форма аватара, ничего не режется.
//
// Рисуется инлайновым SVG, а не картинкой: знак должен следовать за темой и за
// выбранной цветовой схемой (см. useScheme), а внешний файл этого не умеет.
withDefaults(
  defineProps<{
    variant?: 'tile' | 'circle'
    size?: number
  }>(),
  {
    variant: 'tile',
    size: 32,
  },
)

// Геометрия глифа в системе координат 32×32: две стойки и диагональ снизу
// вверх направо. Диагональ — параллелограмм со сдвигом по вертикали, поэтому
// её торцы стыкуются со стойками без зазора.
const STEM_LEFT = 'M7 8h4.6v16H7z'
const STEM_RIGHT = 'M20.4 8H25v16h-4.6z'
const DIAGONAL = 'M11.6 24v-8L20.4 8v8L11.6 24z'
</script>

<template>
  <svg
    class="brand-glyph"
    :class="`brand-glyph-${variant}`"
    :width="size"
    :height="size"
    viewBox="0 0 32 32"
    role="img"
    aria-label="ИРИС"
  >
    <rect v-if="variant === 'tile'" class="brand-glyph-bg" x="0" y="0" width="32" height="32" rx="9" />
    <circle v-else class="brand-glyph-ring" cx="16" cy="16" r="14.6" fill="none" stroke-width="2.8" />
    <g class="brand-glyph-glyph">
      <path :d="STEM_LEFT" />
      <path :d="DIAGONAL" />
      <path :d="STEM_RIGHT" />
    </g>
  </svg>
</template>

<style scoped>
.brand-glyph {
  display: block;
  flex-shrink: 0;
}
.brand-glyph-bg {
  fill: var(--accent);
}
.brand-glyph-ring {
  stroke: var(--accent);
}
.brand-glyph-tile .brand-glyph-glyph {
  fill: var(--on-accent);
}
.brand-glyph-circle .brand-glyph-glyph {
  fill: var(--accent);
}
</style>
