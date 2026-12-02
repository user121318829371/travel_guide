<script setup lang="ts">
/** 天切换 Tab（开发文档 6.2）：点击切换、拖拽行程项到 Tab 可跨天移动。 */
import { useI18n } from 'vue-i18n'
import type { DayPlan } from '@/types/models'
import { formatDayTab } from '@/utils/datetime'

const props = defineProps<{
  days: DayPlan[]
  activeDay: number
  saving: boolean
}>()

const emit = defineEmits<{
  (e: 'update:activeDay', value: number): void
  (e: 'drop-day', dayIndex: number): void
}>()

const { t, locale } = useI18n()

function label(day: DayPlan): string {
  return formatDayTab(day.date, locale.value)
}

function onDrop(event: DragEvent, index: number) {
  event.preventDefault()
  if (props.saving) return
  emit('drop-day', index)
}

function onDragOver(event: DragEvent) {
  if (props.saving) return
  event.preventDefault()
  if (event.dataTransfer) event.dataTransfer.dropEffect = 'move'
}
</script>

<template>
  <nav class="day-tabs" :aria-label="t('common.dayTabsAria')">
    <button
      v-for="(day, index) in days"
      :key="day.day_index"
      type="button"
      class="day-tab"
      :class="{ active: index === activeDay }"
      @click="emit('update:activeDay', index)"
      @dragover="onDragOver"
      @drop="onDrop($event, index)"
    >
      <span class="badge">D{{ index + 1 }}</span>
      <span class="date">{{ label(day) }}</span>
      <span class="count">{{ t('common.poiCount', { n: day.items.filter((item) => item.poi).length }) }}</span>
    </button>
  </nav>
</template>

<style scoped>
.day-tabs {
  display: flex;
  gap: 8px;
  overflow-x: auto;
  padding-bottom: 2px;
}

.day-tab {
  flex: none;
  display: grid;
  grid-template-columns: auto 1fr;
  align-items: center;
  gap: 2px 8px;
  padding: 8px 14px;
  border: 1px solid var(--color-border);
  border-radius: 10px;
  background: var(--color-surface);
  color: var(--color-text);
  cursor: pointer;
  text-align: left;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

.day-tab:hover {
  border-color: var(--color-primary);
}

.day-tab.active {
  border-color: var(--color-primary);
  box-shadow: 0 0 0 2px rgba(79, 70, 229, 0.12);
}

.day-tab.active .badge {
  background: var(--color-primary);
  color: #fff;
}

.badge {
  grid-row: span 2;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  border-radius: 8px;
  background: rgba(79, 70, 229, 0.1);
  color: var(--color-primary);
  font-weight: 600;
  font-size: 12px;
}

.date {
  font-size: 13px;
  font-weight: 500;
}

.count {
  font-size: 11px;
  color: var(--color-text-secondary);
}
</style>
