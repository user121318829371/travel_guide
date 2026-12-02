<script setup lang="ts">
/**
 * 只读分享页（M4 / 开发文档 10.2）。
 *
 * 展示分享快照的完整行程（地图、时间轴、预算、提示），
 * 不渲染任何编辑入口；数据来自 `GET /api/v1/shares/{share_id}`。
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

import DayTabs from '@/components/itinerary/DayTabs.vue'
import MapView from '@/components/map/MapView.vue'
import { fetchConfig, fetchSharedItinerary } from '@/api/itinerary'
import { formatDayDate } from '@/utils/datetime'
import type { ApiError } from '@/api/client'
import type { ConfigResponse, Itinerary, ItineraryItem } from '@/types/models'

const props = defineProps<{ shareId: string }>()
const { t, locale } = useI18n()

const itinerary = ref<Itinerary | null>(null)
const activeDay = ref(0)
const selectedItemId = ref<string | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)
const config = ref<ConfigResponse | null>(null)

const days = computed(() => itinerary.value?.days ?? [])
const activeDayPlan = computed(() => days.value[activeDay.value] ?? null)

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

function formatDate(iso: string): string {
  return formatDayDate(iso, locale.value)
}

function formatTime(value?: string | null): string {
  return value ? value.slice(0, 5) : ''
}

function timeRange(item: ItineraryItem): string {
  if (!item.start_time) return ''
  const start = formatTime(item.start_time)
  const end = formatTime(item.end_time)
  return end ? `${start} - ${end}` : start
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

const budgetRows = computed(() => {
  if (!itinerary.value) return []
  const budget = itinerary.value.budget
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

function onMapSelect(payload: { itemId: string; dayIndex: number }) {
  selectedItemId.value = payload.itemId
  activeDay.value = payload.dayIndex
}

async function load() {
  loading.value = true
  error.value = null
  try {
    itinerary.value = await fetchSharedItinerary(props.shareId)
    activeDay.value = Math.min(activeDay.value, Math.max(days.value.length - 1, 0))
  } catch (err) {
    const apiError = err as ApiError
    error.value = apiError.code === 'HTTP_404' ? t('share.notFound') : apiError.message
  } finally {
    loading.value = false
  }
}

async function loadConfig() {
  try {
    config.value = await fetchConfig()
  } catch {
    config.value = null
  }
}

onMounted(() => {
  void loadConfig()
  void load()
})
watch(() => props.shareId, load)
</script>

<template>
  <section class="share">
    <header class="share-head">
      <RouterLink to="/" class="back">← {{ t('common.brand') }}</RouterLink>
      <template v-if="itinerary">
        <el-tag size="small" type="success" effect="plain" class="readonly-tag">
          {{ t('share.readonlyTag') }}
        </el-tag>
        <h1>{{ itinerary.title }}</h1>
        <p class="meta">
          <span>{{ itinerary.request.destination }}</span>
          <span>
            {{ itinerary.request.start_date }} {{ t('common.dateTo') }} {{ itinerary.request.end_date }}
          </span>
          <span>{{ t('common.travelers', { n: itinerary.request.travelers }) }}</span>
          <span>{{ t('common.days', { n: itinerary.days.length }) }}</span>
          <el-tag size="small" effect="plain" type="info">v{{ itinerary.version }}</el-tag>
        </p>
      </template>
    </header>

    <el-skeleton v-if="loading" :rows="6" animated />

    <el-empty v-else-if="error" :description="error">
      <RouterLink to="/">
        <el-button type="primary">{{ t('share.ctaEmpty') }}</el-button>
      </RouterLink>
    </el-empty>

    <template v-else-if="itinerary">
      <el-alert
        v-if="itinerary.degrade_reason"
        type="warning"
        :closable="false"
        show-icon
        :title="itinerary.degrade_reason"
        class="degrade"
      />

      <div class="share-body">
        <div class="timeline-col">
          <DayTabs v-model:active-day="activeDay" :days="days" :saving="false" />

          <article v-if="activeDayPlan" class="day-card">
            <header class="day-head">
              <span class="day-badge">D{{ activeDay + 1 }}</span>
              <div>
                <div class="day-date">{{ formatDate(activeDayPlan.date) }}</div>
                <div class="day-summary">{{ activeDayPlan.summary }}</div>
              </div>
            </header>

            <ol v-if="activeDayPlan.items.length" class="items">
              <li
                v-for="item in activeDayPlan.items"
                :key="item.item_id"
                class="item"
                :class="{ selected: item.item_id === selectedItemId }"
                @click="selectedItemId = item.item_id"
              >
                <span class="index">{{ item.poi ? '•' : '·' }}</span>
                <span class="time">{{ timeRange(item) || '—' }}</span>
                <div class="item-main">
                  <div class="item-top">
                    <el-tag
                      size="small"
                      :type="item.type === 'attraction' ? 'primary' : item.type === 'food' ? 'success' : 'info'"
                      effect="plain"
                    >
                      {{ typeLabel(item.type) }}
                    </el-tag>
                    <span class="item-title">{{ item.title }}</span>
                    <span class="item-cost">{{ costLabel(item) }}</span>
                  </div>
                  <div v-if="item.note" class="item-note">{{ item.note }}</div>
                  <div v-if="item.route_from_prev" class="item-route">↑ {{ legLabel(item) }}</div>

                  <a
                    v-if="item.poi?.photo_url"
                    class="item-photo"
                    :href="item.poi.photo_credit_link || item.poi.photo_url"
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    <img :src="item.poi.photo_url" :alt="item.title" loading="lazy" />
                    <span v-if="item.poi.photo_credit" class="photo-credit">
                      {{ item.poi.photo_credit }}
                    </span>
                  </a>
                </div>
              </li>
            </ol>

            <el-empty v-else :description="t('plan.emptyDay')" :image-size="64" />
          </article>
        </div>

        <div class="map-col">
          <MapView
            :days="days"
            :active-day="activeDay"
            :selected-item-id="selectedItemId"
            :amap-key="config?.amap_js_key ?? ''"
            :security-code="config?.amap_security_code ?? ''"
            :only-active-day="false"
            @select="onMapSelect"
            @clear="selectedItemId = null"
          />
          <p class="map-hint">{{ t('map.hintShare') }}</p>
        </div>

        <aside class="side">
          <section class="budget-card">
            <header class="budget-head">
              <span class="budget-title">{{ t('budget.title') }}</span>
              <span class="budget-total">{{ money(itinerary.budget.total) }}</span>
            </header>
            <p class="budget-sub">
              {{ t('plan.perPerson', { value: money(itinerary.budget.per_person) }) }}
            </p>

            <ul class="budget-rows">
              <li v-for="row in budgetRows" :key="row.label">
                <span>{{ row.label }}</span>
                <span>{{ money(row.value) }}</span>
              </li>
            </ul>

            <div class="budget-total-row">
              <span>{{ t('plan.total') }}</span>
              <span>{{ money(itinerary.budget.total) }}</span>
            </div>

            <div v-if="itinerary.budget.assumptions?.length" class="assumptions">
              <p class="assumptions-title">{{ t('plan.assumptions') }}</p>
              <ul>
                <li v-for="(line, index) in itinerary.budget.assumptions ?? []" :key="index">
                  {{ line }}
                </li>
              </ul>
            </div>
          </section>

          <section v-if="itinerary.tips?.length" class="tips-card">
            <p class="tips-title">{{ t('plan.tips') }}</p>
            <ul>
              <li v-for="(tip, index) in itinerary.tips ?? []" :key="index">{{ tip }}</li>
            </ul>
          </section>

          <RouterLink to="/" class="cta">
            <el-button type="primary" class="cta-button">{{ t('share.cta') }}</el-button>
          </RouterLink>
        </aside>
      </div>
    </template>
  </section>
</template>

<style scoped>
.share {
  max-width: 1280px;
  margin: 0 auto;
  padding: 32px 24px 72px;
}

.share-head {
  margin-bottom: 20px;
}

.back {
  font-size: 13px;
  color: var(--color-text-secondary);
  text-decoration: none;
}

.back:hover {
  color: var(--color-primary);
}

.readonly-tag {
  margin-top: 10px;
}

h1 {
  margin: 8px 0;
  font-size: 24px;
}

.meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 16px;
  margin: 0;
  font-size: 13px;
  color: var(--color-text-secondary);
}

.degrade {
  margin-bottom: 16px;
}

.share-body {
  display: grid;
  grid-template-columns: 360px minmax(0, 1fr) 300px;
  gap: 16px;
  align-items: start;
}

.timeline-col {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}

.map-col {
  position: sticky;
  top: 16px;
  height: calc(100vh - 140px);
  min-height: 460px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.map-col :deep(.map-shell) {
  flex: 1;
  min-height: 0;
}

.map-hint {
  margin: 0;
  font-size: 12px;
  color: var(--color-text-secondary);
}

.side {
  position: sticky;
  top: 16px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.day-card {
  padding: 16px 18px;
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
}

.day-head {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 14px;
}

.day-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 32px;
  height: 32px;
  border-radius: 50%;
  background: rgba(79, 70, 229, 0.1);
  color: var(--color-primary);
  font-weight: 600;
}

.day-date {
  font-weight: 600;
  font-size: 14px;
}

.day-summary {
  margin-top: 2px;
  font-size: 12px;
  color: var(--color-text-secondary);
}

.items {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.item {
  display: grid;
  grid-template-columns: 14px 78px minmax(0, 1fr);
  gap: 8px;
  padding: 10px;
  border: 1px solid transparent;
  border-top: 1px dashed var(--color-border);
  border-radius: 10px;
  cursor: pointer;
  transition: background 0.15s ease, border-color 0.15s ease;
}

.item:first-child {
  border-top: none;
}

.item:hover {
  background: rgba(79, 70, 229, 0.04);
}

.item.selected {
  border-color: var(--color-primary);
  background: rgba(79, 70, 229, 0.07);
}

.index {
  align-self: center;
  color: var(--color-text-secondary);
  font-size: 12px;
}

.time {
  display: flex;
  align-items: center;
  font-size: 12px;
  color: var(--color-text-secondary);
  font-variant-numeric: tabular-nums;
}

.item-main {
  min-width: 0;
}

.item-top {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.item-title {
  font-weight: 500;
}

.item-cost {
  margin-left: auto;
  font-size: 12px;
  color: var(--color-text-secondary);
}

.item-note,
.item-route {
  margin-top: 4px;
  font-size: 12px;
  color: var(--color-text-secondary);
}

.item-photo {
  position: relative;
  display: block;
  margin-top: 8px;
  border-radius: 6px;
  overflow: hidden;
  line-height: 0;
}

.item-photo img {
  width: 100%;
  height: 112px;
  object-fit: cover;
  display: block;
  background: var(--color-border);
}

.photo-credit {
  position: absolute;
  right: 0;
  bottom: 0;
  padding: 2px 6px;
  font-size: 10px;
  line-height: 1.4;
  color: #fff;
  background: rgba(0, 0, 0, 0.45);
  border-top-left-radius: 4px;
}

.budget-card,
.tips-card {
  padding: 18px 20px;
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
}

.budget-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
}

.budget-title {
  font-weight: 600;
}

.budget-total {
  font-size: 20px;
  font-weight: 600;
  color: var(--color-primary);
}

.budget-sub {
  margin: 4px 0 14px;
  font-size: 12px;
  color: var(--color-text-secondary);
}

.budget-rows {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 13px;
}

.budget-rows li,
.budget-total-row {
  display: flex;
  justify-content: space-between;
}

.budget-total-row {
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px solid var(--color-border);
  font-weight: 600;
}

.assumptions {
  margin-top: 16px;
  padding-top: 12px;
  border-top: 1px dashed var(--color-border);
}

.assumptions-title,
.tips-title {
  margin: 0 0 8px;
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-secondary);
}

.assumptions ul,
.tips-card ul {
  margin: 0;
  padding-left: 16px;
  font-size: 12px;
  line-height: 1.7;
  color: var(--color-text-secondary);
}

.cta {
  text-decoration: none;
}

.cta-button {
  width: 100%;
}

@media (max-width: 1180px) {
  .share-body {
    grid-template-columns: 320px minmax(0, 1fr);
  }

  .side {
    grid-column: 1 / -1;
    position: static;
    flex-direction: row;
    flex-wrap: wrap;
  }

  .side > section,
  .side > .cta {
    flex: 1 1 280px;
  }
}

@media (max-width: 860px) {
  .share {
    padding: 24px 16px 56px;
  }

  .share-body {
    grid-template-columns: minmax(0, 1fr);
  }

  .map-col {
    position: static;
    height: 380px;
    order: -1;
  }

  .side {
    flex-direction: column;
  }

  .item {
    grid-template-columns: 14px 64px minmax(0, 1fr);
  }
}
</style>
