<script setup lang="ts">
/**
 * 行程结果页（M3）：Day Tabs + 时间轴编辑 + 地图联动 + 预算。
 *
 * 编辑一律提交 PATCH，由服务端重算路线/时间/预算后整树替换，
 * 前端不做本地预算推算，保证「地图与列表一致、预算可追溯」。
 */
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'

import MapView from '@/components/map/MapView.vue'
import DayTabs from '@/components/itinerary/DayTabs.vue'
import PoiPickerDrawer from '@/components/itinerary/PoiPickerDrawer.vue'
import ExportSheet from '@/components/export/ExportSheet.vue'
import {
  createCollabInvite,
  createShare,
  fetchCollaborators,
  fetchTicketPrices,
  leaveCollab,
  setFavorite,
} from '@/api/itinerary'
import { useExport, type ExportSheetHandle } from '@/composables/useExport'
import { useItineraryStore } from '@/stores/itinerary'
import { getDeviceId } from '@/utils/device'
import { formatDayDate, formatSnapshotTime } from '@/utils/datetime'
import type {
  CollaboratorEntry,
  EditOperation,
  ItineraryItem,
  POI,
  TicketPriceResponse,
} from '@/types/models'

const props = defineProps<{ id: string }>()

const { t, locale } = useI18n()
const store = useItineraryStore()

const itinerary = computed(() => store.current)
const days = computed(() => store.days)
const activeDay = computed({
  get: () => store.activeDay,
  set: (value: number) => {
    store.activeDay = value
  },
})
const activeDayPlan = computed(() => store.activeDayPlan)
const selectedItemId = computed(() => store.selectedItemId)
const saving = computed(() => store.saving)
const loading = computed(() => store.loading)
const error = computed(() => store.error)

const onlyActiveDay = ref(false)
const draggingItemId = ref<string | null>(null)
const dragOverItemId = ref<string | null>(null)

// ---------------------------------------------------------------------------
// M4 导出 / 分享
// ---------------------------------------------------------------------------

const exportSheetRef = ref<ExportSheetHandle | null>(null)
const { exporting, exportPng, exportPdf } = useExport(exportSheetRef)
const exportStatus = ref('')

const exportInfo = computed(() => ({
  destination: itinerary.value?.request.destination ?? t('plan.export'),
  startDate: itinerary.value?.request.start_date ?? '',
  endDate: itinerary.value?.request.end_date ?? '',
}))

async function handleExport(kind: 'png' | 'pdf') {
  if (!itinerary.value) return
  exportStatus.value = kind === 'png' ? t('plan.exportingPng') : t('plan.exportingPdf')
  try {
    if (kind === 'png') {
      const parts = await exportPng(exportInfo.value)
      exportStatus.value =
        parts > 1 ? t('plan.exportedPngMulti', { n: parts }) : t('plan.exportedPng')
      ElMessage.success(exportStatus.value)
    } else {
      await exportPdf(exportInfo.value)
      exportStatus.value = t('plan.exportedPdf')
      ElMessage.success(exportStatus.value)
    }
  } catch (err) {
    const message = (err as Error).message || t('plan.exportFailed')
    exportStatus.value = t('plan.exportFailedWith', { message })
    ElMessage.error(message)
  }
}

const sharing = ref(false)
const shareDialogOpen = ref(false)
const shareLink = ref('')

const favoriting = ref(false)

async function handleFavorite() {
  const current = itinerary.value
  if (!current || favoriting.value) return
  favoriting.value = true
  const next = !current.favorite
  try {
    await setFavorite(current.id, next)
    current.favorite = next
    ElMessage.success(next ? t('plan.favoriteAdd') : t('plan.favoriteRemove'))
  } catch (err) {
    ElMessage.error((err as { message?: string }).message || t('plan.favoriteFailed'))
  } finally {
    favoriting.value = false
  }
}

async function handleShare() {
  if (!itinerary.value || sharing.value) return
  sharing.value = true
  try {
    const share = await createShare(itinerary.value.id)
    shareLink.value = `${window.location.origin}${share.share_url}`
    shareDialogOpen.value = true
  } catch (err) {
    ElMessage.error((err as { message?: string }).message || t('plan.shareFailed'))
  } finally {
    sharing.value = false
  }
}

async function copyShareLink() {
  try {
    await navigator.clipboard.writeText(shareLink.value)
    ElMessage.success(t('plan.linkCopied'))
  } catch {
    ElMessage.info(t('plan.copyManually'))
  }
}

function openShareLink() {
  window.open(shareLink.value, '_blank', 'noopener')
}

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
  const value = money(item.cost)
  if (item.type === 'attraction') {
    return Number(item.cost ?? 0) > 0
      ? t('common.cost.ticket', { value })
      : t('common.free')
  }
  if (item.type === 'food') return t('common.cost.perPerson', { value })
  if (item.type === 'hotel') return t('common.cost.room', { value })
  return value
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

const targetBudget = computed(() => {
  const raw = itinerary.value?.request.total_budget
  return raw === null || raw === undefined || raw === '' ? null : Number(raw)
})

const overBudget = computed(() => {
  if (!itinerary.value || targetBudget.value === null || targetBudget.value <= 0) return null
  const perPerson = Number(itinerary.value.budget.per_person)
  const ratio = (perPerson - targetBudget.value) / targetBudget.value
  return ratio >= 0.1 ? { perPerson, ratio } : null
})

// ---------------------------------------------------------------------------
// 编辑操作
// ---------------------------------------------------------------------------

function toast(ok: boolean, success: string) {
  if (ok) {
    ElMessage.success(success)
  } else if (store.error) {
    ElMessage.error(store.error)
  }
}

function selectItem(itemId: string | null) {
  store.selectItem(itemId)
}

function dragStart(itemId: string, event: DragEvent) {
  if (saving.value) return
  draggingItemId.value = itemId
  if (event.dataTransfer) {
    event.dataTransfer.effectAllowed = 'move'
    event.dataTransfer.setData('text/plain', itemId)
  }
}

function dragEnd() {
  draggingItemId.value = null
  dragOverItemId.value = null
}

function dragOver(itemId: string, event: DragEvent) {
  if (saving.value) return
  event.preventDefault()
  if (event.dataTransfer) event.dataTransfer.dropEffect = 'move'
  dragOverItemId.value = itemId
}

async function dropOnItem(targetId: string) {
  const sourceId = draggingItemId.value
  dragOverItemId.value = null
  draggingItemId.value = null
  if (!sourceId || sourceId === targetId || saving.value) return

  const source = store.findItem(sourceId)
  const target = store.findItem(targetId)
  if (!source || !target) return

  const toIndex =
    source.dayIndex === target.dayIndex
      ? source.itemIndex > target.itemIndex
        ? target.itemIndex
        : target.itemIndex + 1
      : target.itemIndex

  const ok = await store.applyOperations([
    { op: 'move', item_id: sourceId, to_day_index: target.dayIndex, to_index: toIndex },
  ])
  toast(ok, t('plan.toast.orderUpdated'))
}

async function dropOnDay(dayIndex: number) {
  const sourceId = draggingItemId.value
  dragOverItemId.value = null
  draggingItemId.value = null
  if (!sourceId || saving.value) return
  const source = store.findItem(sourceId)
  if (!source || source.dayIndex === dayIndex) return
  const targetItems = store.days[dayIndex]?.items ?? []
  const ok = await store.applyOperations([
    {
      op: 'move',
      item_id: sourceId,
      to_day_index: dayIndex,
      to_index: targetItems.length,
    },
  ])
  toast(ok, t('plan.toast.movedToDay', { n: dayIndex + 1 }))
}

async function removeItem(item: ItineraryItem) {
  if (saving.value) return
  const found = store.findItem(item.item_id)
  if (!found) return
  const ok = await store.applyOperations([
    { op: 'remove', day_index: found.dayIndex, item_id: item.item_id },
  ])
  toast(ok, t('plan.toast.itemRemoved'))
}

async function recalculateDay() {
  if (saving.value) return
  const ok = await store.recalculate([activeDay.value])
  toast(ok, t('plan.toast.dayRecalculated', { n: activeDay.value + 1 }))
}

// ---------------------------------------------------------------------------
// 添加 / 替换点位
// ---------------------------------------------------------------------------

const pickerOpen = ref(false)
const pickerMode = ref<'add' | 'replace'>('add')
const pickerDay = ref(0)
const replacingItemId = ref<string | null>(null)

const pickerDayLabel = computed(() => {
  const day = days.value[pickerDay.value]
  return day ? `D${pickerDay.value + 1} · ${formatDate(day.date)}` : ''
})

const existingPoiIds = computed(() => {
  const ids = new Set<string>()
  for (const day of days.value) {
    for (const item of day.items) {
      if (!item.poi) continue
      if (item.item_id === replacingItemId.value) continue
      ids.add(item.poi.poi_id)
    }
  }
  return [...ids]
})

function openAdd(dayIndex: number) {
  if (saving.value) return
  pickerMode.value = 'add'
  pickerDay.value = dayIndex
  replacingItemId.value = null
  pickerOpen.value = true
}

function openReplace(item: ItineraryItem) {
  if (saving.value) return
  const found = store.findItem(item.item_id)
  if (!found) return
  pickerMode.value = 'replace'
  pickerDay.value = found.dayIndex
  replacingItemId.value = item.item_id
  pickerOpen.value = true
}

async function onPick(poi: POI) {
  let operation: EditOperation
  if (pickerMode.value === 'replace' && replacingItemId.value) {
    operation = {
      op: 'update',
      item_id: replacingItemId.value,
      patch: { poi_id: poi.poi_id },
    }
  } else {
    const day = store.days[pickerDay.value]
    operation = {
      op: 'add',
      day_index: pickerDay.value,
      after_index: day ? day.items.length - 1 : -1,
      poi_id: poi.poi_id,
    }
  }
  const ok = await store.applyOperations([operation])
  toast(ok, pickerMode.value === 'replace' ? t('plan.toast.poiReplaced') : t('plan.toast.poiAdded'))
  if (ok) {
    replacingItemId.value = null
    if (pickerMode.value === 'add') activeDay.value = pickerDay.value
  }
}

// ---------------------------------------------------------------------------
// 时间调整
// ---------------------------------------------------------------------------

const timeDialogOpen = ref(false)
const timeDraft = ref<{ itemId: string; start: string; duration: number }>({
  itemId: '',
  start: '',
  duration: 60,
})

function openTimeDialog(item: ItineraryItem) {
  if (saving.value || !canEdit.value) return
  timeDialogOpen.value = true
  timeDraft.value = {
    itemId: item.item_id,
    start: formatTime(item.start_time) || '09:00',
    duration: item.duration_min ?? 0,
  }
}

async function saveTime() {
  const ok = await store.applyOperations([
    {
      op: 'update',
      item_id: timeDraft.value.itemId,
      patch: {
        start_time: timeDraft.value.start,
        duration_min: timeDraft.value.duration,
      },
    },
  ])
  if (ok) timeDialogOpen.value = false
  toast(ok, t('plan.timeDialog.saved'))
}

// ---------------------------------------------------------------------------
// v2 门票参考价（快照 + 官方跳转，不承诺实付价）
// ---------------------------------------------------------------------------

const ticketPrices = ref<TicketPriceResponse | null>(null)
const pricesLoading = ref(false)

function formatFetchedAt(iso: string): string {
  // ISO8601 → 本地 HH:mm:ss，强调「这是快照时间」
  return formatSnapshotTime(iso, locale.value)
}

async function loadTicketPrices(refresh = false) {
  if (!itinerary.value || pricesLoading.value) return
  pricesLoading.value = true
  try {
    ticketPrices.value = await fetchTicketPrices(itinerary.value.id, refresh)
  } catch {
    ticketPrices.value = null
  } finally {
    pricesLoading.value = false
  }
}

async function refreshPrices() {
  await loadTicketPrices(true)
  if (ticketPrices.value) ElMessage.success(t('plan.pricesRefreshed'))
}

// ---------------------------------------------------------------------------
// v2 多人协作（邀请链接式；与只读分享是两条独立链路）
// ---------------------------------------------------------------------------

/** owner/editor=可编辑；anonymous=匿名行程（v1 开放编辑）；readonly=非协作者只读 */
type ViewerRole = 'owner' | 'editor' | 'anonymous' | 'readonly'
const viewerRole = ref<ViewerRole | null>(null)
const collabMembers = ref<CollaboratorEntry[]>([])
const collabDialogOpen = ref(false)
const collabLink = ref('')
const collabBusy = ref(false)
const leaving = ref(false)

const canEdit = computed(() => viewerRole.value !== 'readonly')
const isCollab = computed(
  () => viewerRole.value === 'owner' || viewerRole.value === 'editor',
)
const myDeviceId = getDeviceId()

function shortDevice(id: string): string {
  return id.length > 8 ? id.slice(0, 8) : id
}

async function loadCollabRole() {
  viewerRole.value = null
  collabMembers.value = []
  if (!itinerary.value) return
  try {
    const list = await fetchCollaborators(itinerary.value.id)
    collabMembers.value = list.members
    if (list.members.length === 0) {
      viewerRole.value = 'anonymous'
      return
    }
    const mine = list.members.find((m) => m.device_id === myDeviceId)
    viewerRole.value = mine?.role ?? 'readonly'
  } catch {
    // 403：不是所有者也不是协作者 → 只读
    viewerRole.value = 'readonly'
  }
}

async function openCollabDialog() {
  if (!itinerary.value || collabBusy.value) return
  collabDialogOpen.value = true
  collabBusy.value = true
  try {
    if (viewerRole.value === 'owner' || viewerRole.value === 'anonymous') {
      const invite = await createCollabInvite(itinerary.value.id)
      collabLink.value = `${window.location.origin}${invite.invite_url}`
    }
    const list = await fetchCollaborators(itinerary.value.id)
    collabMembers.value = list.members
  } catch (err) {
    ElMessage.error((err as { message?: string }).message || t('plan.collabDialog.fetchFailed'))
  } finally {
    collabBusy.value = false
  }
}

async function copyCollabLink() {
  try {
    await navigator.clipboard.writeText(collabLink.value)
    ElMessage.success(t('plan.collabLinkCopied'))
  } catch {
    ElMessage.info(t('plan.copyManually'))
  }
}

async function handleLeaveCollab() {
  if (!itinerary.value || leaving.value) return
  leaving.value = true
  try {
    await leaveCollab(itinerary.value.id)
    ElMessage.success(t('plan.collabDialog.left'))
    collabDialogOpen.value = false
    await loadCollabRole()
  } catch (err) {
    ElMessage.error((err as { message?: string }).message || t('plan.collabDialog.leaveFailed'))
  } finally {
    leaving.value = false
  }
}

// ---------------------------------------------------------------------------
// 联动与加载
// ---------------------------------------------------------------------------

function onMapSelect(payload: { itemId: string }) {
  store.selectItem(payload.itemId)
}

function onMapClear() {
  store.selectedItemId = null
}

watch(selectedItemId, async (itemId) => {
  if (!itemId) return
  await nextTick()
  document.getElementById(`item-${itemId}`)?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
})

async function loadAll() {
  ticketPrices.value = null
  await Promise.all([store.loadConfig(), store.load(props.id)])
  void loadTicketPrices()
  await loadCollabRole()
}

onMounted(loadAll)
watch(() => props.id, loadAll)
</script>

<template>
  <section class="plan">
    <div class="plan-head">
      <div class="head-top">
        <RouterLink to="/" class="back">{{ t('plan.back') }}</RouterLink>
        <div v-if="itinerary" class="head-actions">
          <span v-if="exportStatus" class="export-status">{{ exportStatus }}</span>
          <el-dropdown trigger="click" @command="handleExport">
            <el-button size="small" :loading="exporting !== null" :disabled="saving">
              {{ t('plan.export') }}
            </el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="png" :disabled="exporting !== null">
                  {{ t('plan.exportPng') }}
                </el-dropdown-item>
                <el-dropdown-item command="pdf" :disabled="exporting !== null">
                  {{ t('plan.exportPdf') }}
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
          <el-button
            size="small"
            class="fav-toggle"
            :class="{ active: itinerary.favorite }"
            :loading="favoriting"
            :title="itinerary.favorite ? t('common.unfavorite') : t('common.favorite')"
            @click="handleFavorite"
          >
            {{ itinerary.favorite ? t('plan.favorited') : `☆ ${t('common.favorite')}` }}
          </el-button>
          <el-button size="small" :loading="collabBusy" @click="openCollabDialog">
            <template v-if="isCollab">{{ t('plan.collabWithCount', { n: collabMembers.length }) }}</template>
            <template v-else>{{ t('plan.collab') }}</template>
          </el-button>
          <el-button size="small" type="primary" :loading="sharing" @click="handleShare">
            {{ t('plan.share') }}
          </el-button>
        </div>
      </div>
      <template v-if="itinerary">
        <h1>{{ itinerary.title }}</h1>
        <p class="meta">
          <span>{{ itinerary.request.destination }}</span>
          <span>
            {{ itinerary.request.start_date }} {{ t('common.dateTo') }} {{ itinerary.request.end_date }}
          </span>
          <span>{{ t('common.travelers', { n: itinerary.request.travelers }) }}</span>
          <el-tag size="small" effect="plain">{{ itinerary.provider }}</el-tag>
          <el-tag size="small" effect="plain" type="info">v{{ itinerary.version }}</el-tag>
          <el-tag v-if="viewerRole === 'editor'" size="small" type="success">
            {{ t('plan.editorTag') }}
          </el-tag>
          <el-tag v-else-if="viewerRole === 'owner' && collabMembers.length > 1" size="small" type="success">
            {{ t('plan.ownerCollabTag', { n: collabMembers.length }) }}
          </el-tag>
          <span v-if="saving" class="saving">{{ t('plan.saving') }}</span>
        </p>
      </template>
    </div>

    <el-skeleton v-if="loading" :rows="6" animated />

    <el-alert v-else-if="error" type="error" :closable="false" show-icon :title="error" />

    <template v-else-if="itinerary">
      <el-alert
        v-if="itinerary.degrade_reason"
        type="warning"
        :closable="false"
        show-icon
        :title="itinerary.degrade_reason"
        class="degrade"
      />
      <el-alert
        v-if="viewerRole === 'readonly'"
        type="info"
        :closable="false"
        show-icon
        :title="t('plan.readonlyAlert')"
        class="degrade"
      />

      <div class="plan-body" :class="{ busy: saving }">
        <div class="timeline-col">
          <DayTabs
            v-model:active-day="activeDay"
            :days="days"
            :saving="saving"
            @drop-day="dropOnDay"
          />

          <article v-if="activeDayPlan" class="day-card">
            <header class="day-head">
              <div class="day-title">
                <span class="day-badge">D{{ activeDay + 1 }}</span>
                <div>
                  <div class="day-date">{{ formatDate(activeDayPlan.date) }}</div>
                  <div class="day-summary">{{ activeDayPlan.summary }}</div>
                </div>
              </div>
              <div v-if="canEdit" class="day-actions">
                <el-button size="small" @click="recalculateDay">{{ t('plan.recalcDay') }}</el-button>
                <el-button size="small" type="primary" @click="openAdd(activeDay)">
                  {{ t('plan.addPoi') }}
                </el-button>
              </div>
            </header>

            <ol v-if="activeDayPlan.items.length" class="items">
              <li
                v-for="item in activeDayPlan.items"
                :id="`item-${item.item_id}`"
                :key="item.item_id"
                class="item"
                :class="{
                  selected: item.item_id === selectedItemId,
                  dragging: item.item_id === draggingItemId,
                  'drop-target': item.item_id === dragOverItemId,
                }"
                :draggable="canEdit"
                @click="selectItem(item.item_id)"
                @dragstart="dragStart(item.item_id, $event)"
                @dragend="dragEnd"
                @dragover="dragOver(item.item_id, $event)"
                @drop.prevent.stop="dropOnItem(item.item_id)"
              >
                <span class="drag-handle" :title="t('plan.dragSort')">⋮⋮</span>

                <div class="time-col" @click.stop="openTimeDialog(item)">
                  <span class="time">{{ timeRange(item) || '—' }}</span>
                  <span class="edit-hint">{{ t('plan.adjustTime') }}</span>
                </div>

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
                    @click.stop
                  >
                    <img :src="item.poi.photo_url" :alt="item.title" loading="lazy" />
                    <span v-if="item.poi.photo_credit" class="photo-credit">
                      {{ item.poi.photo_credit }}
                    </span>
                  </a>

                  <div v-if="canEdit" class="item-actions">
                    <el-button v-if="item.poi" link size="small" @click.stop="openReplace(item)">
                      {{ t('plan.replace') }}
                    </el-button>
                    <el-button link size="small" type="danger" @click.stop="removeItem(item)">
                      {{ t('plan.remove') }}
                    </el-button>
                  </div>
                </div>
              </li>
            </ol>

            <el-empty v-else :description="t('plan.emptyDay')" :image-size="72">
              <el-button v-if="canEdit" type="primary" @click="openAdd(activeDay)">
                {{ t('plan.addPoiPlain') }}
              </el-button>
            </el-empty>
          </article>
        </div>

        <div class="map-col">
          <MapView
            :days="days"
            :active-day="activeDay"
            :selected-item-id="selectedItemId"
            :amap-key="store.config.amap_js_key"
            :security-code="store.config.amap_security_code"
            :only-active-day="onlyActiveDay"
            @select="onMapSelect"
            @clear="onMapClear"
          />
          <div class="map-tools">
            <el-switch
              v-model="onlyActiveDay"
              size="small"
              :active-text="t('plan.mapSwitch')"
            />
            <span class="map-hint">{{ t('plan.mapHint') }}</span>
          </div>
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

            <el-alert
              v-if="overBudget"
              type="warning"
              :closable="false"
              show-icon
              class="budget-alert"
              :title="t('plan.overBudget', { ratio: Math.round(overBudget.ratio * 100) })"
            />

            <div v-if="itinerary.budget.assumptions?.length" class="assumptions">
              <p class="assumptions-title">{{ t('plan.assumptions') }}</p>
              <ul>
                <li v-for="(item, index) in itinerary.budget.assumptions ?? []" :key="index">
                  {{ item }}
                </li>
              </ul>
            </div>
          </section>

          <section v-if="ticketPrices?.items.length" class="prices-card">
            <header class="prices-head">
              <span class="budget-title">{{ t('prices.title') }}</span>
              <el-button
                link
                type="primary"
                size="small"
                :loading="pricesLoading"
                @click="refreshPrices"
              >
                {{ t('common.refresh') }}
              </el-button>
            </header>
            <ul class="price-list">
              <li v-for="snap in ticketPrices.items" :key="snap.poi_id">
                <div class="price-info">
                  <span class="price-title">{{ snap.title }}</span>
                  <span class="price-meta">
                    {{ t('plan.snapshotAt', { time: formatFetchedAt(snap.fetched_at) }) }}
                  </span>
                </div>
                <span class="price-value">
                  ¥{{ Number(snap.reference_price).toFixed(0) }}{{ t('plan.pricePerPerson') }}
                </span>
                <a
                  class="price-link"
                  :href="snap.booking_url"
                  target="_blank"
                  rel="noopener"
                  :title="t('plan.officialPageTitle')"
                >{{ t('plan.officialPage') }}</a>
              </li>
            </ul>
            <p class="price-disclaimer">{{ ticketPrices.disclaimer }}</p>
          </section>

          <section v-if="itinerary.tips?.length" class="tips-card">
            <p class="tips-title">{{ t('plan.tips') }}</p>
            <ul>
              <li v-for="(tip, index) in itinerary.tips ?? []" :key="index">{{ tip }}</li>
            </ul>
          </section>
        </aside>
      </div>

      <PoiPickerDrawer
        v-model="pickerOpen"
        :city="itinerary.request.destination"
        :day-label="pickerDayLabel"
        :mode="pickerMode"
        :existing-ids="existingPoiIds"
        @select="onPick"
      />

      <el-dialog v-model="timeDialogOpen" :title="t('plan.timeDialog.title')" width="360px">
        <div class="time-form">
          <label>{{ t('plan.timeDialog.start') }}</label>
          <el-time-picker
            v-model="timeDraft.start"
            format="HH:mm"
            value-format="HH:mm"
            :placeholder="t('plan.timeDialog.pickTime')"
          />
          <label>{{ t('plan.timeDialog.duration') }}</label>
          <el-input-number v-model="timeDraft.duration" :min="0" :max="600" :step="15" />
        </div>
        <template #footer>
          <el-button @click="timeDialogOpen = false">{{ t('common.cancel') }}</el-button>
          <el-button type="primary" :loading="saving" @click="saveTime">
            {{ t('common.save') }}
          </el-button>
        </template>
      </el-dialog>

      <el-dialog v-model="shareDialogOpen" :title="t('plan.shareDialog.title')" width="520px">
        <p class="share-tip">
          {{ t('plan.shareDialog.tip', { version: itinerary.version }) }}
        </p>
        <el-input :model-value="shareLink" readonly>
          <template #append>
            <el-button @click="copyShareLink">{{ t('common.copy') }}</el-button>
          </template>
        </el-input>
        <template #footer>
          <el-button @click="shareDialogOpen = false">{{ t('common.close') }}</el-button>
          <el-button type="primary" @click="openShareLink">{{ t('plan.shareDialog.open') }}</el-button>
        </template>
      </el-dialog>

      <el-dialog v-model="collabDialogOpen" :title="t('plan.collabDialog.title')" width="520px">
        <div v-loading="collabBusy">
          <template v-if="viewerRole === 'owner' || viewerRole === 'anonymous'">
            <p class="share-tip">
              {{ t('plan.collabDialog.ownerTip') }}
            </p>
            <el-input :model-value="collabLink" readonly>
              <template #append>
                <el-button @click="copyCollabLink">{{ t('common.copy') }}</el-button>
              </template>
            </el-input>
          </template>
          <p v-else-if="viewerRole === 'editor'" class="share-tip">
            {{ t('plan.collabDialog.editorTip') }}
          </p>
          <p v-else class="share-tip">
            {{ t('plan.collabDialog.readonlyTip') }}
          </p>

          <div v-if="collabMembers.length" class="member-block">
            <p class="member-title">{{ t('plan.collabDialog.members', { n: collabMembers.length }) }}</p>
            <ul class="member-list">
              <li v-for="m in collabMembers" :key="m.device_id">
                <span class="member-id">
                  {{ shortDevice(m.device_id)
                  }}<template v-if="m.device_id === myDeviceId">{{ t('plan.collabDialog.me') }}</template>
                </span>
                <el-tag
                  size="small"
                  :type="m.role === 'owner' ? 'warning' : 'success'"
                  effect="plain"
                >
                  {{ m.role === 'owner' ? t('plan.collabDialog.owner') : t('plan.collabDialog.editor') }}
                </el-tag>
              </li>
            </ul>
          </div>
        </div>
        <template #footer>
          <el-button
            v-if="viewerRole === 'editor'"
            type="danger"
            plain
            :loading="leaving"
            @click="handleLeaveCollab"
          >
            {{ t('plan.collabDialog.leave') }}
          </el-button>
          <el-button @click="collabDialogOpen = false">{{ t('common.close') }}</el-button>
        </template>
      </el-dialog>

      <div class="export-stage">
        <ExportSheet ref="exportSheetRef" :itinerary="itinerary" />
      </div>
    </template>
  </section>
</template>

<style scoped>
.plan {
  max-width: 1440px;
  margin: 0 auto;
  padding: 32px 24px 72px;
}

.plan-head {
  margin-bottom: 20px;
}

.head-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.export-status {
  font-size: 12px;
  color: var(--color-text-secondary);
  max-width: 260px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.fav-toggle {
  color: #a1a1aa;
}

.fav-toggle.active {
  color: #f59e0b;
}

.share-tip {
  margin: 0 0 12px;
  font-size: 12px;
  color: var(--color-text-secondary);
}

.member-block {
  margin-top: 16px;
  padding-top: 12px;
  border-top: 1px dashed var(--color-border);
}

.member-title {
  margin: 0 0 8px;
  font-size: 12px;
  font-weight: 600;
  color: var(--color-text-secondary);
}

.member-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.member-list li {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 13px;
}

.member-id {
  font-family: ui-monospace, monospace;
}

/* 导出稿离屏渲染：保持可截图，但不进入交互与视口 */
.export-stage {
  position: fixed;
  top: 0;
  left: -9999px;
  width: 750px;
  background: #ffffff;
  z-index: -1;
  pointer-events: none;
}

.back {
  font-size: 13px;
  color: var(--color-text-secondary);
  text-decoration: none;
}

.back:hover {
  color: var(--color-primary);
}

h1 {
  margin: 10px 0 8px;
  font-size: 26px;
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

.saving {
  color: var(--color-primary);
}

.degrade {
  margin-bottom: 16px;
}

.plan-body {
  display: grid;
  grid-template-columns: 360px minmax(0, 1fr) 300px;
  gap: 16px;
  align-items: start;
  transition: opacity 0.15s ease;
}

.plan-body.busy {
  opacity: 0.85;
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

.map-tools {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 12px;
  color: var(--color-text-secondary);
}

.map-hint {
  white-space: nowrap;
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
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 14px;
}

.day-title {
  display: flex;
  align-items: center;
  gap: 10px;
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
  font-size: 12px;
  color: var(--color-text-secondary);
  margin-top: 2px;
}

.day-actions {
  display: flex;
  gap: 6px;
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
  border-radius: 10px;
  border-top: 1px dashed var(--color-border);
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

.item.dragging {
  opacity: 0.45;
}

.item.drop-target {
  border-color: var(--color-primary);
  box-shadow: inset 0 2px 0 var(--color-primary);
}

.drag-handle {
  align-self: center;
  color: var(--color-text-secondary);
  cursor: grab;
  writing-mode: vertical-rl;
  letter-spacing: -2px;
  font-size: 12px;
  user-select: none;
}

.time-col {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12px;
  color: var(--color-text-secondary);
  font-variant-numeric: tabular-nums;
  cursor: pointer;
}

.time-col:hover .edit-hint {
  color: var(--color-primary);
}

.edit-hint {
  font-size: 10px;
  color: #94a3b8;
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
  border-radius: var(--radius-sm, 6px);
  overflow: hidden;
  line-height: 0;
}

.item-photo img {
  width: 100%;
  height: 112px;
  object-fit: cover;
  display: block;
  background: var(--color-border);
  transition: transform 0.25s ease;
}

.item-photo:hover img {
  transform: scale(1.03);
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

.item-actions {
  display: flex;
  gap: 4px;
  margin-top: 4px;
  opacity: 0;
  transition: opacity 0.15s ease;
}

.item:hover .item-actions,
.item.selected .item-actions {
  opacity: 1;
}

.budget-card,
.tips-card,
.prices-card {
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

.budget-alert {
  margin-top: 12px;
}

.prices-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 10px;
}

.price-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.price-list li {
  display: flex;
  align-items: center;
  gap: 8px;
}

.price-info {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  flex: 1;
}

.price-title {
  font-size: 13px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.price-meta {
  font-size: 11px;
  color: var(--color-text-secondary);
}

.price-value {
  font-size: 13px;
  font-weight: 600;
  color: var(--color-primary);
  white-space: nowrap;
}

.price-link {
  font-size: 12px;
  color: var(--color-primary);
  text-decoration: none;
  white-space: nowrap;
}

.price-link:hover {
  text-decoration: underline;
}

.price-disclaimer {
  margin: 12px 0 0;
  padding-top: 10px;
  border-top: 1px dashed var(--color-border);
  font-size: 11px;
  color: var(--color-text-secondary);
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

.time-form {
  display: grid;
  grid-template-columns: 110px 1fr;
  align-items: center;
  gap: 12px;
  font-size: 13px;
}

@media (max-width: 1180px) {
  .plan-body {
    grid-template-columns: 320px minmax(0, 1fr);
  }

  .side {
    grid-column: 1 / -1;
    position: static;
    flex-direction: row;
    flex-wrap: wrap;
  }

  .side > section {
    flex: 1 1 320px;
  }
}

@media (max-width: 860px) {
  .plan {
    padding: 24px 16px 56px;
  }

  .plan-body {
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

  .item-actions {
    opacity: 1;
  }
}
</style>
