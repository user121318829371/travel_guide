<script setup lang="ts">
/**
 * 「添加景点 / 换一个」抽屉（开发文档 6.2 PoiPickerDrawer）。
 * 搜索走后端代理 `/api/v1/pois/search`，不直连高德，避免 Key 泄漏。
 */
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { searchPois } from '@/api/itinerary'
import type { POI } from '@/types/models'

const props = defineProps<{
  modelValue: boolean
  city: string
  dayLabel: string
  mode: 'add' | 'replace'
  existingIds: string[]
}>()

const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'select', poi: POI): void
}>()

const { t } = useI18n()

const TYPE_OPTIONS = [
  { labelKey: 'common.type.attraction', value: 'attraction' },
  { labelKey: 'common.type.food', value: 'food' },
  { labelKey: 'common.type.hotel', value: 'hotel' },
]

function typeLabel(type: string): string {
  return ['attraction', 'food', 'hotel', 'transit'].includes(type)
    ? t(`common.type.${type}`)
    : type
}

const keywords = ref('')
const activeType = ref('attraction')
const items = ref<POI[]>([])
const loading = ref(false)
const error = ref<string | null>(null)

const title = computed(() =>
  props.mode === 'replace' ? t('picker.titleReplace') : t('picker.titleAdd', { day: props.dayLabel }),
)

const emptyText = computed(() =>
  loading.value ? t('picker.searching') : error.value ?? t('picker.empty'),
)

function money(value?: string | null): string {
  const amount = Number(value ?? 0)
  return amount > 0 ? `¥${amount.toFixed(0)}` : t('common.free')
}

function pricePrefix(type: string): string {
  if (type === 'attraction') return t('picker.ticket')
  if (type === 'food') return t('picker.perPerson')
  return t('picker.room')
}

function isExisting(poi: POI): boolean {
  return props.existingIds.includes(poi.poi_id)
}

async function search() {
  loading.value = true
  error.value = null
  try {
    const response = await searchPois({
      city: props.city,
      keywords: keywords.value.trim(),
      types: activeType.value,
      page_size: 20,
    })
    items.value = response.items
  } catch (err) {
    items.value = []
    error.value = (err as { message?: string }).message ?? t('picker.searchFailed')
  } finally {
    loading.value = false
  }
}

function close() {
  emit('update:modelValue', false)
}

function choose(poi: POI) {
  if (isExisting(poi)) return
  emit('select', poi)
  close()
}

watch(
  () => props.modelValue,
  (open) => {
    if (open) {
      keywords.value = ''
      activeType.value = 'attraction'
      search()
    }
  },
)

watch(activeType, () => {
  if (props.modelValue) search()
})
</script>

<template>
  <el-drawer
    :model-value="modelValue"
    :title="title"
    size="420px"
    direction="rtl"
    @update:model-value="emit('update:modelValue', $event)"
  >
    <div class="picker">
      <el-input
        v-model="keywords"
        :placeholder="t('picker.searchPlaceholder')"
        clearable
        @keyup.enter="search"
        @clear="search"
      >
        <template #append>
          <el-button :loading="loading" @click="search">{{ t('picker.search') }}</el-button>
        </template>
      </el-input>

      <el-radio-group v-model="activeType" size="small" class="type-group">
        <el-radio-button v-for="option in TYPE_OPTIONS" :key="option.value" :value="option.value">
          {{ t(option.labelKey) }}
        </el-radio-button>
      </el-radio-group>

      <ul v-if="items.length" class="poi-list">
        <li v-for="poi in items" :key="poi.poi_id" class="poi-item">
          <div class="poi-head">
            <span class="poi-name">{{ poi.name }}</span>
            <el-tag size="small" effect="plain">{{ typeLabel(poi.type) }}</el-tag>
          </div>
          <div class="poi-meta">
            <span v-if="poi.rating">★ {{ poi.rating.toFixed(1) }}</span>
            <span>{{ pricePrefix(poi.type) }} {{ money(poi.ticket_price) }}</span>
            <span v-if="poi.open_time">{{ poi.open_time }}</span>
          </div>
          <div v-if="poi.address" class="poi-address">{{ poi.address }}</div>
          <el-button
            size="small"
            type="primary"
            :disabled="isExisting(poi)"
            class="add-btn"
            @click="choose(poi)"
          >
            {{
              isExisting(poi)
                ? t('picker.existing')
                : mode === 'replace'
                  ? t('picker.replaceWith')
                  : t('picker.addTo')
            }}
          </el-button>
        </li>
      </ul>

      <div v-else class="empty">
        <el-empty :description="emptyText" :image-size="72" />
      </div>
    </div>
  </el-drawer>
</template>

<style scoped>
.picker {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.type-group {
  align-self: flex-start;
}

.poi-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
  overflow-y: auto;
}

.poi-item {
  padding: 12px 14px;
  border: 1px solid var(--color-border);
  border-radius: 10px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.poi-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.poi-name {
  font-weight: 600;
  font-size: 14px;
}

.poi-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 12px;
  font-size: 12px;
  color: var(--color-text-secondary);
}

.poi-address {
  font-size: 12px;
  color: var(--color-text-secondary);
}

.add-btn {
  align-self: flex-start;
  margin-top: 2px;
}

.empty {
  padding-top: 24px;
}
</style>
