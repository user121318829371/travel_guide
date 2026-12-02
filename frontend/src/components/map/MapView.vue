<script setup lang="ts">
/**
 * 地图视图（开发文档 6.4）。
 *
 * - 有高德 JS Key：动态加载 AMap JSAPI 2.0，渲染 Marker / Polyline / 信息窗；
 * - 无 Key 或加载失败：内置 SVG 示意地图，保证离线开发与验收可用。
 *
 * 两种模式的数据口径一致：点位 = 行程项的 POI，路线 = 每项 route_from_prev 折线，
 * 编号 = 当天顺序，颜色 = 日期区分 + 类型区分。
 */
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import type { DayPlan, ItineraryItem, POI } from '@/types/models'

const { t } = useI18n()

const props = defineProps<{
  days: DayPlan[]
  activeDay: number
  selectedItemId: string | null
  amapKey?: string
  securityCode?: string
  onlyActiveDay: boolean
}>()

const emit = defineEmits<{
  (e: 'select', payload: { itemId: string; dayIndex: number }): void
  (e: 'clear'): void
}>()

const DAY_COLORS = ['#4f46e5', '#0891b2', '#ea580c', '#16a34a', '#db2777', '#7c3aed', '#0d9488']
const TYPE_COLORS: Record<string, string> = {
  attraction: '#2563eb',
  food: '#ea580c',
  hotel: '#7c3aed',
  transit: '#64748b',
}

interface MarkerPoint {
  itemId: string
  dayIndex: number
  order: number
  item: ItineraryItem
  poi: POI
  color: string
  dimmed: boolean
  selected: boolean
}

const container = ref<HTMLElement | null>(null)
const amapReady = ref(false)
const amapFailed = ref(false)

const points = computed<MarkerPoint[]>(() => {
  const result: MarkerPoint[] = []
  props.days.forEach((day, dayIndex) => {
    let order = 0
    day.items.forEach((item) => {
      if (!item.poi) return
      order += 1
      result.push({
        itemId: item.item_id,
        dayIndex,
        order,
        item,
        poi: item.poi,
        color: TYPE_COLORS[item.type] ?? TYPE_COLORS.attraction,
        dimmed: props.onlyActiveDay ? dayIndex !== props.activeDay : dayIndex !== props.activeDay,
        selected: item.item_id === props.selectedItemId,
      })
    })
  })
  return result
})

interface Bounds {
  minLng: number
  maxLng: number
  minLat: number
  maxLat: number
}

const VIEW_W = 1000
const VIEW_H = 640
const PADDING = 64

const bounds = computed<Bounds>(() => {
  const lngs = points.value.map((p) => p.poi.lng)
  const lats = points.value.map((p) => p.poi.lat)
  if (!lngs.length) return { minLng: 104.0, maxLng: 104.15, minLat: 30.6, maxLat: 30.72 }
  const minLng = Math.min(...lngs)
  const maxLng = Math.max(...lngs)
  const minLat = Math.min(...lats)
  const maxLat = Math.max(...lats)
  // 单点或极小范围时给出最小视野，避免放大到失真
  const spanLng = Math.max(maxLng - minLng, 0.012)
  const spanLat = Math.max(maxLat - minLat, 0.009)
  return {
    minLng: (minLng + maxLng) / 2 - spanLng / 2,
    maxLng: (minLng + maxLng) / 2 + spanLng / 2,
    minLat: (minLat + maxLat) / 2 - spanLat / 2,
    maxLat: (minLat + maxLat) / 2 + spanLat / 2,
  }
})

function project(lng: number, lat: number): [number, number] {
  const b = bounds.value
  const spanLng = Math.max(b.maxLng - b.minLng, 1e-6)
  const spanLat = Math.max(b.maxLat - b.minLat, 1e-6)
  const scale = Math.min((VIEW_W - PADDING * 2) / spanLng, (VIEW_H - PADDING * 2) / spanLat)
  const offsetX = (VIEW_W - spanLng * scale) / 2
  const offsetY = (VIEW_H - spanLat * scale) / 2
  return [
    offsetX + (lng - b.minLng) * scale,
    VIEW_H - (offsetY + (lat - b.minLat) * scale),
  ]
}

interface RoutePath {
  dayIndex: number
  path: string
  coords: [number, number][]
  color: string
  dimmed: boolean
}

const routePaths = computed<RoutePath[]>(() => {
  const paths: RoutePath[] = []
  props.days.forEach((day, dayIndex) => {
    const dimmed = dayIndex !== props.activeDay
    const color = DAY_COLORS[dayIndex % DAY_COLORS.length]
    let prev: [number, number] | null = null
    day.items.forEach((item) => {
      if (!item.poi) return
      const leg = item.route_from_prev
      let coords: [number, number][] = []
      if (leg && leg.polyline && leg.polyline.length >= 2) {
        coords = leg.polyline.map(([lng, lat]) => [lng, lat] as [number, number])
      } else if (prev) {
        coords = [prev, [item.poi.lng, item.poi.lat]]
      }
      if (coords.length >= 2) {
        const projected = coords.map(([lng, lat]) => project(lng, lat))
        paths.push({
          dayIndex,
          coords,
          path: projected
            .map(([x, y], i) => `${i === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`)
            .join(' '),
          color,
          dimmed,
        })
      }
      prev = [item.poi.lng, item.poi.lat]
    })
  })
  return paths
})

const selectedPoint = computed(() => points.value.find((p) => p.selected) ?? null)

// ---------------------------------------------------------------------------
// AMap 模式
// ---------------------------------------------------------------------------

let map: any = null
let amap: any = null
const markers: any[] = []
let infoWindow: any = null
let lastFitSignature = ''

function markerHtml(point: MarkerPoint): string {
  const border = point.selected ? '#ffffff' : 'rgba(255,255,255,0.7)'
  const scale = point.selected ? 1.22 : 1
  const opacity = point.dimmed ? 0.35 : 1
  const size = point.selected ? 30 : 26
  return `<div style="width:${size}px;height:${size}px;border-radius:50%;background:${point.color};color:#fff;font:600 12px/1 system-ui,-apple-system,sans-serif;display:flex;align-items:center;justify-content:center;border:2px solid ${border};box-shadow:0 2px 8px rgba(15,23,42,.28);opacity:${opacity};transform:scale(${scale});cursor:pointer;">${point.order}</div>`
}

function clearAmap() {
  markers.splice(0).forEach((marker) => marker.remove())
  if (map) map.clearMap()
}

function renderAmap() {
  if (!map || !amap) return
  clearAmap()

  points.value.forEach((point) => {
    if (props.onlyActiveDay && point.dayIndex !== props.activeDay) return
    const marker = new amap.Marker({
      position: [point.poi.lng, point.poi.lat],
      content: markerHtml(point),
      anchor: 'center',
      zIndex: point.selected ? 200 : 100,
      title: point.item.title,
    })
    marker.on('click', () => emit('select', { itemId: point.itemId, dayIndex: point.dayIndex }))
    marker.setMap(map)
    markers.push(marker)
  })

  routePaths.value.forEach((route) => {
    if (props.onlyActiveDay && route.dayIndex !== props.activeDay) return
    const polyline = new amap.Polyline({
      path: route.coords,
      strokeColor: route.color,
      strokeWeight: route.dayIndex === props.activeDay ? 5 : 2,
      strokeOpacity: route.dimmed ? 0.3 : 0.85,
      showDir: true,
      zIndex: 50,
    })
    polyline.setMap(map)
  })

  const signature = points.value.map((p) => p.itemId).join('|')
  if (signature !== lastFitSignature && markers.length) {
    map.setFitView(markers, false, [60, 60, 60, 60])
    lastFitSignature = signature
  }

  if (selectedPoint.value && infoWindow) {
    infoWindow.setContent(
      `<div style="padding:6px 10px;font:13px/1.5 system-ui,sans-serif;color:#0f172a;">` +
        `<b>${selectedPoint.value.item.title}</b>` +
        `${selectedPoint.value.item.start_time ? `<div style="color:#64748b;font-size:12px;margin-top:2px;">${selectedPoint.value.item.start_time.slice(0, 5)}</div>` : ''}` +
        `</div>`,
    )
    infoWindow.open(map, [selectedPoint.value.poi.lng, selectedPoint.value.poi.lat])
  } else if (infoWindow) {
    infoWindow.close()
  }
}

async function initAmap() {
  if (!props.amapKey) return
  try {
    const loaderModule = await import('@amap/amap-jsapi-loader')
    const AMapLoader = loaderModule.default
    ;(window as any)._AMapSecurityConfig = { securityJsCode: props.securityCode ?? '' }
    amap = await AMapLoader.load({
      key: props.amapKey,
      version: '2.0',
      plugins: [
        'AMap.Marker',
        'AMap.Polyline',
        'AMap.ToolBar',
        'AMap.Scale',
        'AMap.InfoWindow',
      ],
    })
    if (!container.value) return
    map = new amap.Map(container.value, {
      zoom: 12,
      viewMode: '2D',
      mapStyle: 'amap://styles/whitesmoke',
    })
    map.addControl(new amap.ToolBar({ position: 'RB' }))
    map.addControl(new amap.Scale())
    infoWindow = new amap.InfoWindow({
      isCustom: false,
      offset: new amap.Pixel(0, -18),
      content: '',
    })
    amapReady.value = true
    renderAmap()
  } catch (error) {
    console.warn('[MapView] 高德 JSAPI 加载失败，降级为 SVG 地图', error)
    amapFailed.value = true
    amapReady.value = false
  }
}

watch(
  () => [props.days, props.activeDay, props.selectedItemId, props.onlyActiveDay],
  () => {
    if (amapReady.value) renderAmap()
  },
  { deep: true },
)

onMounted(initAmap)

onBeforeUnmount(() => {
  clearAmap()
  if (map) {
    map.destroy()
    map = null
  }
})
</script>

<template>
  <div class="map-shell">
    <div ref="container" class="amap-container" />

    <svg
      v-if="!amapReady"
      class="svg-map"
      :viewBox="`0 0 ${VIEW_W} ${VIEW_H}`"
      preserveAspectRatio="xMidYMid meet"
      role="img"
      :aria-label="t('map.ariaLabel')"
      @click="emit('clear')"
    >
      <defs>
        <linearGradient id="map-bg" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#f8fafc" />
          <stop offset="100%" stop-color="#eef2f7" />
        </linearGradient>
        <pattern id="map-grid" width="50" height="50" patternUnits="userSpaceOnUse">
          <path d="M50 0H0V50" fill="none" stroke="#e2e8f0" stroke-width="1" />
        </pattern>
      </defs>

      <rect width="100%" height="100%" fill="url(#map-bg)" />
      <rect width="100%" height="100%" fill="url(#map-grid)" opacity="0.8" />

      <path
        v-for="(route, index) in routePaths"
        :key="`route-${index}`"
        :d="route.path"
        :stroke="route.color"
        :stroke-width="route.dayIndex === activeDay ? 5 : 2.5"
        :stroke-opacity="route.dimmed ? 0.28 : 0.8"
        fill="none"
        stroke-linecap="round"
      />

      <g
        v-for="point in points"
        :key="point.itemId"
        class="marker"
        :style="{ opacity: point.dimmed && onlyActiveDay ? 0.35 : 1 }"
        @click.stop="emit('select', { itemId: point.itemId, dayIndex: point.dayIndex })"
      >
        <circle
          :cx="project(point.poi.lng, point.poi.lat)[0]"
          :cy="project(point.poi.lng, point.poi.lat)[1]"
          :r="point.selected ? 19 : 15"
          :fill="point.color"
          :stroke="point.selected ? '#ffffff' : 'rgba(255,255,255,0.7)'"
          :stroke-width="point.selected ? 3 : 2"
        />
        <text
          :x="project(point.poi.lng, point.poi.lat)[0]"
          :y="project(point.poi.lng, point.poi.lat)[1] + 4"
          text-anchor="middle"
          fill="#ffffff"
          font-size="13"
          font-weight="600"
        >
          {{ point.order }}
        </text>
      </g>
    </svg>

    <div class="map-legend">
      <span class="legend-item"><i class="dot attraction" />{{ t('common.type.attraction') }}</span>
      <span class="legend-item"><i class="dot food" />{{ t('common.type.food') }}</span>
      <span class="legend-item"><i class="dot hotel" />{{ t('common.type.hotel') }}</span>
      <span class="legend-sep" />
      <span v-for="(day, index) in days" :key="day.day_index" class="legend-item line">
        <i class="line-mark" :style="{ background: DAY_COLORS[index % DAY_COLORS.length] }" />
        D{{ index + 1 }}
      </span>
    </div>

    <span v-if="!amapReady" class="map-badge">
      {{ amapFailed ? t('map.badgeFailed') : t('map.badgeNoKey') }}
    </span>
  </div>
</template>

<style scoped>
.map-shell {
  position: relative;
  width: 100%;
  height: 100%;
  min-height: 360px;
  border-radius: var(--radius-md);
  border: 1px solid var(--color-border);
  background: #f8fafc;
  overflow: hidden;
}

.amap-container {
  position: absolute;
  inset: 0;
  z-index: 0;
}

.svg-map {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  display: block;
  z-index: 1;
  cursor: default;
}

.marker {
  cursor: pointer;
}

.map-legend {
  position: absolute;
  left: 12px;
  bottom: 12px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  padding: 8px 10px;
  background: rgba(255, 255, 255, 0.92);
  border: 1px solid var(--color-border);
  border-radius: 8px;
  font-size: 12px;
  color: var(--color-text-secondary);
  backdrop-filter: blur(4px);
}

.legend-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  display: inline-block;
}

.dot.attraction {
  background: #2563eb;
}

.dot.food {
  background: #ea580c;
}

.dot.hotel {
  background: #7c3aed;
}

.legend-sep {
  width: 1px;
  height: 14px;
  background: var(--color-border);
}

.line-mark {
  width: 16px;
  height: 3px;
  border-radius: 2px;
  display: inline-block;
}

.map-badge {
  position: absolute;
  top: 12px;
  left: 12px;
  padding: 5px 10px;
  border-radius: 999px;
  background: rgba(15, 23, 42, 0.72);
  color: #f8fafc;
  font-size: 11px;
  letter-spacing: 0.02em;
}
</style>
