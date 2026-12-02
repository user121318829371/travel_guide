/**
 * 导出专用稿（开发文档 10.2）。
 *
 * 固定 750px 宽的白底文档，与交互界面解耦：
 * 地图使用后端 static-map（避免 AMap Canvas 截图空白），其余为纯文本/表格。
 * 每个 block 可被 html2canvas 单独截取，供 PNG 分块拼接与 PDF 分页贴图。
 */
<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'

import { staticMapUrl } from '@/api/itinerary'
import { formatDayDate } from '@/utils/datetime'
import type { Itinerary, ItineraryItem } from '@/types/models'

const props = defineProps<{ itinerary: Itinerary }>()

const { t, locale } = useI18n()

function typeLabel(type: string): string {
  return ['attraction', 'food', 'hotel', 'transit'].includes(type)
    ? t(`common.type.${type}`)
    : type
}

function modeLabel(mode: string): string {
  return ['walk', 'transit', 'driving', 'taxi', 'mixed'].includes(mode)
    ? t(`common.mode.${mode}`)
    : mode
}

function paceLabel(key?: string | null): string {
  if (!key) return t('export.unset')
  return ['relaxed', 'normal', 'intense'].includes(key) ? t(`common.pace.${key}`) : key
}

function budgetLabel(key?: string | null): string {
  if (!key) return t('export.unset')
  return ['economy', 'comfort', 'luxury'].includes(key) ? t(`common.budgetLevel.${key}`) : key
}

const mapSrc = computed(() =>
  staticMapUrl(props.itinerary.id, { w: 750, h: 420, version: props.itinerary.version }),
)

const budgetRows = computed(() => {
  const budget = props.itinerary.budget
  const rows = [
    { label: t('budget.tickets'), value: budget.tickets },
    { label: t('budget.hotels'), value: budget.hotels },
    { label: t('budget.food'), value: budget.food },
    { label: t('budget.localTransport'), value: budget.local_transport },
  ]
  if (Number(budget.intercity_transport ?? 0) > 0) {
    rows.push({ label: t('budget.intercity'), value: budget.intercity_transport ?? '0' })
  }
  return rows
})

function formatDate(iso: string): string {
  return formatDayDate(iso, locale.value)
}

function formatTime(value?: string | null): string {
  return value ? value.slice(0, 5) : ''
}

function timeRange(item: ItineraryItem): string {
  if (!item.start_time) return '—'
  const start = formatTime(item.start_time)
  const end = formatTime(item.end_time)
  return end ? `${start}-${end}` : start
}

function money(value?: string | null): string {
  return `¥${Number(value ?? 0).toFixed(0)}`
}

function costLabel(item: ItineraryItem): string {
  if (item.type === 'attraction') {
    return Number(item.cost ?? 0) > 0
      ? t('common.cost.ticket', { value: money(item.cost) })
      : t('common.free')
  }
  if (item.type === 'food') return t('common.cost.perPerson', { value: money(item.cost) })
  if (item.type === 'hotel') return t('common.cost.room', { value: money(item.cost) })
  return money(item.cost)
}

function legLabel(item: ItineraryItem): string {
  const leg = item.route_from_prev
  if (!leg) return ''
  const distance = leg.distance_m >= 1000 ? `${(leg.distance_m / 1000).toFixed(1)}km` : `${leg.distance_m}m`
  return `${modeLabel(leg.mode)} · ${distance} · ${t('common.minutes', { n: leg.duration_min })}`
}

const generatedAt = computed(() =>
  new Intl.DateTimeFormat(locale.value === 'zh-CN' ? 'zh-CN' : 'en-US', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  }).format(new Date()),
)

// ---------------------------------------------------------------------------
// 供导出逻辑调用的截图句柄
// ---------------------------------------------------------------------------

const headerEl = ref<HTMLElement | null>(null)
const dayEls = ref<HTMLElement[]>([])
const budgetEl = ref<HTMLElement | null>(null)
const mapImg = ref<HTMLImageElement | null>(null)

function waitForImage(): Promise<void> {
  const img = mapImg.value
  if (!img) return Promise.resolve()
  if (img.complete) return Promise.resolve()
  return new Promise<void>((resolve) => {
    const done = () => resolve()
    img.addEventListener('load', done, { once: true })
    img.addEventListener('error', done, { once: true })
    // 兜底：底图异常时也不阻塞导出
    setTimeout(done, 3000)
  })
}

async function whenReady(): Promise<void> {
  await waitForImage()
  if (document.fonts?.ready) {
    await document.fonts.ready
  }
  // 等一帧，确保图片尺寸已回填
  await new Promise((resolve) => requestAnimationFrame(() => resolve(null)))
}

function getBlocks(): HTMLElement[] {
  return [headerEl.value, ...dayEls.value, budgetEl.value].filter(
    (block): block is HTMLElement => block !== null,
  )
}

defineExpose({ getBlocks, whenReady })
</script>

<template>
  <div class="export-sheet" aria-hidden="true">
    <section ref="headerEl" class="sheet-block export-header">
      <div class="export-brand">{{ t('common.brand') }}</div>
      <h1>{{ itinerary.title }}</h1>
      <p class="export-meta">
        <span>{{ itinerary.request.destination }}</span>
        <span>
          {{ itinerary.request.start_date }} {{ t('common.dateTo') }} {{ itinerary.request.end_date }}
        </span>
        <span>{{ t('common.travelers', { n: itinerary.request.travelers }) }}</span>
        <span>{{ t('export.budgetTier', { level: budgetLabel(itinerary.request.budget_level) }) }}</span>
        <span>{{ t('export.paceTier', { pace: paceLabel(itinerary.request.pace) }) }}</span>
        <span>{{ t('export.totalDays', { n: itinerary.days.length }) }}</span>
      </p>
      <img
        ref="mapImg"
        class="export-map"
        :src="mapSrc"
        :alt="t('export.mapAlt')"
        crossorigin="anonymous"
      />
      <p class="export-map-hint">{{ t('export.mapHint') }}</p>
    </section>

    <section
      v-for="(day, index) in itinerary.days"
      :key="day.date"
      ref="dayEls"
      class="sheet-block export-day"
    >
      <header class="export-day-head">
        <span class="export-day-badge">D{{ index + 1 }}</span>
        <span class="export-day-date">{{ formatDate(day.date) }}</span>
        <span v-if="day.summary" class="export-day-summary">{{ day.summary }}</span>
      </header>

      <ol class="export-items">
        <li v-for="(item, itemIndex) in day.items" :key="item.item_id" class="export-item">
          <span class="export-index">{{ itemIndex + 1 }}</span>
          <span class="export-time">{{ timeRange(item) }}</span>
          <div class="export-item-main">
            <div class="export-item-top">
              <span class="export-type">{{ typeLabel(item.type) }}</span>
              <span class="export-title">{{ item.title }}</span>
              <span class="export-cost">{{ costLabel(item) }}</span>
            </div>
            <div v-if="item.route_from_prev" class="export-route">↑ {{ legLabel(item) }}</div>
            <div v-if="item.note" class="export-note">{{ item.note }}</div>
          </div>
        </li>
      </ol>
    </section>

    <section ref="budgetEl" class="sheet-block export-budget">
      <h2>{{ t('budget.title') }}</h2>
      <table class="export-table">
        <tbody>
          <tr v-for="row in budgetRows" :key="row.label">
            <th>{{ row.label }}</th>
            <td>{{ money(row.value) }}</td>
          </tr>
          <tr class="export-total">
            <th>{{ t('export.total') }}</th>
            <td>{{ money(itinerary.budget.total) }}</td>
          </tr>
          <tr class="export-total">
            <th>{{ t('export.perPerson') }}</th>
            <td>{{ money(itinerary.budget.per_person) }}</td>
          </tr>
        </tbody>
      </table>

      <div v-if="itinerary.budget.assumptions?.length" class="export-assumptions">
        <p class="export-subtitle">{{ t('plan.assumptions') }}</p>
        <ul>
          <li v-for="(line, index) in itinerary.budget.assumptions ?? []" :key="index">{{ line }}</li>
        </ul>
      </div>

      <div v-if="itinerary.tips?.length" class="export-assumptions">
        <p class="export-subtitle">{{ t('plan.tips') }}</p>
        <ul>
          <li v-for="(tip, index) in itinerary.tips ?? []" :key="index">{{ tip }}</li>
        </ul>
      </div>

      <p class="export-foot">{{ t('export.foot', { time: generatedAt }) }}</p>
    </section>
  </div>
</template>

<style scoped>
.export-sheet {
  width: 750px;
  background: #ffffff;
  color: #0f172a;
  font-family: 'PingFang SC', 'Microsoft YaHei', system-ui, -apple-system, sans-serif;
  font-size: 13px;
  line-height: 1.6;
}

.sheet-block {
  padding: 22px 32px;
  background: #ffffff;
}

.export-brand {
  font-size: 11px;
  letter-spacing: 2px;
  color: #94a3b8;
}

.export-header h1 {
  margin: 6px 0 10px;
  font-size: 26px;
  line-height: 1.3;
  color: #1e1b4b;
}

.export-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 18px;
  margin: 0 0 14px;
  font-size: 12px;
  color: #475569;
}

.export-map {
  display: block;
  width: 100%;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #f8fafc;
}

.export-map-hint {
  margin: 6px 0 0;
  font-size: 11px;
  color: #94a3b8;
}

.export-day-head {
  display: flex;
  align-items: center;
  gap: 10px;
  padding-bottom: 8px;
  border-bottom: 2px solid #eef2ff;
}

.export-day-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  border-radius: 50%;
  background: #4f46e5;
  color: #ffffff;
  font-weight: 600;
  font-size: 13px;
}

.export-day-date {
  font-weight: 600;
  font-size: 15px;
}

.export-day-summary {
  font-size: 11px;
  color: #64748b;
}

.export-items {
  list-style: none;
  margin: 10px 0 0;
  padding: 0;
}

.export-item {
  display: grid;
  grid-template-columns: 22px 86px minmax(0, 1fr);
  gap: 8px;
  padding: 8px 0;
  border-bottom: 1px dashed #e2e8f0;
}

.export-item:last-child {
  border-bottom: none;
}

.export-index {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  border: 1px solid #c7d2fe;
  color: #4f46e5;
  font-size: 11px;
  font-weight: 600;
  align-self: start;
  margin-top: 2px;
}

.export-time {
  font-size: 12px;
  color: #475569;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.export-item-main {
  min-width: 0;
}

.export-item-top {
  display: flex;
  align-items: baseline;
  gap: 8px;
}

.export-type {
  flex: none;
  padding: 0 6px;
  border: 1px solid #e2e8f0;
  border-radius: 4px;
  font-size: 10px;
  color: #64748b;
}

.export-title {
  font-weight: 600;
  font-size: 13px;
}

.export-cost {
  margin-left: auto;
  font-size: 11px;
  color: #64748b;
  white-space: nowrap;
}

.export-route,
.export-note {
  margin-top: 3px;
  font-size: 11px;
  color: #64748b;
}

.export-budget h2 {
  margin: 0 0 10px;
  font-size: 16px;
  color: #1e1b4b;
}

.export-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.export-table th,
.export-table td {
  padding: 6px 10px;
  border-bottom: 1px solid #eef2f7;
  text-align: left;
  font-weight: 400;
}

.export-table td {
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.export-table .export-total th,
.export-table .export-total td {
  font-weight: 600;
  color: #1e1b4b;
}

.export-assumptions {
  margin-top: 14px;
}

.export-subtitle {
  margin: 0 0 4px;
  font-size: 12px;
  font-weight: 600;
  color: #475569;
}

.export-assumptions ul {
  margin: 0;
  padding-left: 18px;
  font-size: 11px;
  color: #64748b;
}

.export-foot {
  margin: 16px 0 0;
  padding-top: 10px;
  border-top: 1px solid #eef2f7;
  font-size: 10px;
  color: #94a3b8;
}
</style>
