/**
 * 行程状态（开发文档 6.3）。
 *
 * 原则：**服务端为唯一事实源**。所有编辑通过 PATCH 提交，成功后整树替换
 * ``current``；等待期间 ``saving`` 为 true，UI 做灰化与 loading，不自行计算
 * 最终预算与路线。
 */
import { computed, ref } from 'vue'
import { defineStore } from 'pinia'

import type { ApiError } from '@/api/client'
import { fetchConfig, fetchItinerary, patchItinerary, recalculateItinerary } from '@/api/itinerary'
import i18n from '@/i18n'
import type { ConfigResponse, DayPlan, EditOperation, Itinerary, ItineraryItem } from '@/types/models'

const FALLBACK_CONFIG: ConfigResponse = {
  map_provider: 'fixture',
  coordinate_system: 'GCJ02',
  supported_cities: [],
  amap_js_key: '',
  amap_security_code: '',
  editing_enabled: true,
  max_day_items: 12,
  route_buffer_min: 10,
}

export const useItineraryStore = defineStore('itinerary', () => {
  const current = ref<Itinerary | null>(null)
  const activeDay = ref(0)
  const selectedItemId = ref<string | null>(null)
  const saving = ref(false)
  const loading = ref(false)
  const error = ref<string | null>(null)
  const config = ref<ConfigResponse>(FALLBACK_CONFIG)

  const days = computed<DayPlan[]>(() => current.value?.days ?? [])
  const activeDayPlan = computed<DayPlan | null>(() => days.value[activeDay.value] ?? null)
  const editable = computed(() => config.value.editing_enabled !== false)

  function findItem(
    itemId: string,
  ): { dayIndex: number; itemIndex: number; item: ItineraryItem } | null {
    for (const day of days.value) {
      const itemIndex = day.items.findIndex((entry) => entry.item_id === itemId)
      if (itemIndex >= 0) {
        return { dayIndex: day.day_index, itemIndex, item: day.items[itemIndex] }
      }
    }
    return null
  }

  function selectItem(itemId: string | null) {
    if (!itemId) {
      selectedItemId.value = null
      return
    }
    const found = findItem(itemId)
    if (found) {
      activeDay.value = found.dayIndex
      selectedItemId.value = itemId
    }
  }

  async function load(id: string): Promise<void> {
    loading.value = true
    error.value = null
    try {
      current.value = await fetchItinerary(id)
      activeDay.value = Math.min(activeDay.value, Math.max(days.value.length - 1, 0))
      selectedItemId.value = null
    } catch (err) {
      error.value = (err as ApiError).message ?? i18n.global.t('store.loadFailed')
    } finally {
      loading.value = false
    }
  }

  async function loadConfig(): Promise<void> {
    try {
      config.value = await fetchConfig()
    } catch {
      // 配置接口不可用时保持兜底（离线 SVG 地图）
      config.value = FALLBACK_CONFIG
    }
  }

  /** 提交编辑并整树替换；返回是否成功（409 会自动刷新到最新版本）。 */
  async function applyOperations(operations: EditOperation[]): Promise<boolean> {
    if (!current.value || operations.length === 0) return false
    const itineraryId = current.value.id
    saving.value = true
    error.value = null
    try {
      current.value = await patchItinerary(
        itineraryId,
        current.value.version ?? 1,
        operations,
      )
      afterMutation()
      return true
    } catch (err) {
      const apiError = err as ApiError
      // 409 冲突：多为协作场景下他人先提交，自动刷新到最新版本并给出友好提示
      error.value =
        apiError.code === 'HTTP_409'
          ? i18n.global.t('store.conflict')
          : (apiError.message ?? i18n.global.t('store.editFailed'))
      if (apiError.code === 'HTTP_409') {
        await load(itineraryId)
      }
      return false
    } finally {
      saving.value = false
    }
  }

  async function recalculate(dayIndexes?: number[]): Promise<boolean> {
    if (!current.value) return false
    const itineraryId = current.value.id
    saving.value = true
    error.value = null
    try {
      current.value = await recalculateItinerary(itineraryId, {
        version: current.value.version ?? 1,
        day_indexes: dayIndexes ?? null,
      })
      afterMutation()
      return true
    } catch (err) {
      const apiError = err as ApiError
      error.value = apiError.message ?? i18n.global.t('store.recalcFailed')
      if (apiError.code === 'HTTP_409') await load(itineraryId)
      return false
    } finally {
      saving.value = false
    }
  }

  function afterMutation() {
    activeDay.value = Math.min(activeDay.value, Math.max(days.value.length - 1, 0))
    if (selectedItemId.value && !findItem(selectedItemId.value)) {
      selectedItemId.value = null
    }
  }

  return {
    current,
    activeDay,
    selectedItemId,
    saving,
    loading,
    error,
    config,
    days,
    activeDayPlan,
    editable,
    findItem,
    selectItem,
    load,
    loadConfig,
    applyOperations,
    recalculate,
  }
})
