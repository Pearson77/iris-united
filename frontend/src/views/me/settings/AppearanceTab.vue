<script setup lang="ts">
import { useTheme, type ThemeMode } from '@/composables/useTheme'
import { useScheme, type SchemeMode } from '@/composables/useScheme'
import Icon from '@/components/Icon.vue'

// Вкладка «Тема»: два независимых выбора — светлое/тёмное оформление и цветовая
// схема бренда. Оба хранятся в localStorage этого браузера — это настройки
// устройства, а не профиля, поэтому на другом компьютере они свои.
const { mode, isDark, setMode } = useTheme()
const { scheme, setScheme } = useScheme()

const options: { value: ThemeMode; label: string; hint: string; icon: string }[] = [
  { value: 'light', label: 'Светлая', hint: 'Всегда светлое оформление', icon: 'sun' },
  { value: 'dark', label: 'Тёмная', hint: 'Всегда тёмное оформление', icon: 'moon' },
  { value: 'system', label: 'Системная', hint: 'Как в настройках устройства', icon: 'monitor' },
]

const schemeOptions: { value: SchemeMode; label: string; hint: string }[] = [
  { value: 'violet', label: 'Фиолетовый', hint: 'Новое оформление ИРИС' },
  { value: 'green', label: 'Зелёный', hint: 'Прежняя цветовая гамма' },
]
</script>

<template>
  <section class="panel settings-card">
    <div class="settings-copy">
      <h3 class="settings-title">Тема оформления</h3>
      <p class="table-note">
        Выбор сохраняется в этом браузере.
      </p>
    </div>

    <div class="theme-options" role="radiogroup" aria-label="Тема оформления">
      <button
        v-for="option in options"
        :key="option.value"
        class="theme-option"
        :class="{ 'theme-option-active': mode === option.value }"
        type="button"
        role="radio"
        :aria-checked="mode === option.value"
        @click="setMode(option.value)"
      >
        <span class="theme-preview" :data-preview="option.value" aria-hidden="true">
          <span class="theme-preview-bar" />
          <span class="theme-preview-line" />
          <span class="theme-preview-line theme-preview-line-short" />
        </span>
        <span class="theme-option-copy">
          <span class="theme-option-label">
            <Icon :name="option.icon" :size="16" />
            <span>{{ option.label }}</span>
          </span>
          <span class="table-note">{{ option.hint }}</span>
        </span>
        <Icon v-if="mode === option.value" name="check" :size="16" class="theme-option-check" />
      </button>
    </div>

    <p class="table-note">
      Сейчас применено: {{ isDark ? 'тёмное' : 'светлое' }} оформление.
    </p>
  </section>

  <section class="panel settings-card">
    <div class="settings-copy">
      <h3 class="settings-title">Цветовая тема интерфейса</h3>
      <p class="table-note">
        Акцентный цвет приложения.
      </p>
    </div>

    <div class="theme-options" role="radiogroup" aria-label="Цветовая тема интерфейса">
      <button
        v-for="option in schemeOptions"
        :key="option.value"
        class="theme-option"
        :class="{ 'theme-option-active': scheme === option.value }"
        type="button"
        role="radio"
        :aria-checked="scheme === option.value"
        @click="setScheme(option.value)"
      >
        <span class="theme-option-copy">
          <span class="theme-option-label">{{ option.label }}</span>
          <span class="scheme-swatches" :data-scheme-preview="option.value" aria-hidden="true">
            <span class="scheme-swatch scheme-swatch-accent" />
            <span class="scheme-swatch scheme-swatch-soft" />
            <span class="scheme-swatch scheme-swatch-success" />
          </span>
          <span class="table-note">{{ option.hint }}</span>
        </span>
        <Icon v-if="scheme === option.value" name="check" :size="16" class="theme-option-check" />
      </button>
    </div>
  </section>
</template>

<style scoped>
.settings-card {
  display: grid;
  gap: 16px;
}
.settings-title {
  margin: 0;
  color: var(--heading);
  font-size: 1.02rem;
}
.settings-copy {
  min-width: 0;
  display: grid;
  gap: 2px;
}
.theme-options {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  gap: 12px;
}
.theme-option {
  position: relative;
  display: grid;
  gap: 10px;
  padding: 12px;
  text-align: left;
  border: 1px solid var(--border);
  border-radius: 12px;
  background: var(--surface);
  color: inherit;
  cursor: pointer;
}
.theme-option:hover {
  border-color: var(--accent-text);
}
.theme-option-active {
  border-color: var(--accent-text);
  box-shadow: 0 0 0 1px var(--accent-text) inset;
}
.theme-option-check {
  position: absolute;
  top: 12px;
  right: 12px;
  color: var(--accent-text);
}
.theme-option-copy {
  display: grid;
  gap: 2px;
}
.theme-option-label {
  display: flex;
  align-items: center;
  gap: 8px;
  font-weight: 600;
  color: var(--heading);
}

/* Свотчи цветовой схемы. Литералы, а не токены: карточка «Зелёный» должна
   показывать зелёный, даже когда применена фиолетовая схема, и наоборот.
   Третий свотч — зелёный статус успеха, одинаковый в обеих схемах: он
   показывает, что статусные цвета от выбора не зависят. */
.scheme-swatches {
  display: flex;
  gap: 6px;
  margin: 2px 0 4px;
}
.scheme-swatch {
  width: 22px;
  height: 22px;
  border-radius: 6px;
}
/* design-token-exempt: свотчи и мини-макеты ниже показывают, как выглядит НЕ
   выбранная сейчас тема/схема, поэтому обязаны быть литералами — через var()
   они бы все окрасились в текущее оформление и превью потеряло бы смысл.
   При правке палитры в :root эти значения нужно править вручную. */
/* Значения = --success светлой темы и --accent светлой/тёмной темы каждой
   схемы. Свотч успеха раньше показывал #4fae2e — старый зелёный акцент, а не
   цвет успеха, из-за чего «статус не зависит от схемы» иллюстрировалось как
   раз цветом схемы. */
.scheme-swatch-success { background: #247b35; }
[data-scheme-preview='violet'] .scheme-swatch-accent { background: #5d4bd8; }
[data-scheme-preview='violet'] .scheme-swatch-soft { background: #8b7bf5; }
[data-scheme-preview='green'] .scheme-swatch-accent { background: #49a02a; }
[data-scheme-preview='green'] .scheme-swatch-soft { background: #6fcf43; }

/* Мини-макет страницы: полоса шапки и две строки текста в цветах режима. */
.theme-preview {
  display: grid;
  gap: 6px;
  padding: 10px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: #ffffff;
}
.theme-preview-bar {
  height: 10px;
  border-radius: 3px;
  background: #c9d3e3;
}
.theme-preview-line {
  height: 6px;
  border-radius: 3px;
  background: #e2e8f2;
}
.theme-preview-line-short {
  width: 60%;
}
.theme-preview[data-preview='dark'] {
  background: #121926;
}
.theme-preview[data-preview='dark'] .theme-preview-bar {
  background: #33415a;
}
.theme-preview[data-preview='dark'] .theme-preview-line {
  background: #1f2a3c;
}
/* «Системная»: половина светлая, половина тёмная. */
.theme-preview[data-preview='system'] {
  background: linear-gradient(to right, #ffffff 50%, #121926 50%);
}
.theme-preview[data-preview='system'] .theme-preview-bar {
  background: linear-gradient(to right, #c9d3e3 50%, #33415a 50%);
}
.theme-preview[data-preview='system'] .theme-preview-line {
  background: linear-gradient(to right, #e2e8f2 50%, #1f2a3c 50%);
}
</style>
