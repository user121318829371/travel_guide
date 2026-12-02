<script setup lang="ts">
import { reactive, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'
import type { TravelRequest } from '@/types/models'

defineProps<{ loading?: boolean }>()
const emit = defineEmits<{ submit: [payload: TravelRequest] }>()

const { t } = useI18n()

const CITY_OPTIONS = ['成都', '北京', '西安', '杭州']
// 偏好/忌口选项：label 走 i18n 展示，value 保持中文原值提交给后端
const PREFERENCE_OPTIONS = [
  { value: '自然风光', labelKey: 'form.pref.nature' },
  { value: '人文历史', labelKey: 'form.pref.culture' },
  { value: '美食', labelKey: 'form.pref.food' },
  { value: '亲子', labelKey: 'form.pref.family' },
  { value: '夜生活', labelKey: 'form.pref.nightlife' },
  { value: '购物', labelKey: 'form.pref.shopping' },
  { value: '摄影', labelKey: 'form.pref.photography' },
  { value: '博物馆', labelKey: 'form.pref.museum' },
  { value: '户外运动', labelKey: 'form.pref.outdoor' },
]
const DIETARY_OPTIONS = [
  { value: '不吃辣', labelKey: 'form.dietaryOption.noSpicy' },
  { value: '素食', labelKey: 'form.dietaryOption.vegetarian' },
  { value: '不吃海鲜', labelKey: 'form.dietaryOption.noSeafood' },
  { value: '少油少盐', labelKey: 'form.dietaryOption.light' },
]

const dateRange = ref<[string, string] | null>(null)

const form = reactive({
  destination: '成都',
  travelers: 2,
  budget_level: 'comfort',
  preferences: ['美食', '人文历史'] as string[],
  pace: 'normal',
  transport: 'mixed',
  hotel_level: '3star',
  dietary: [] as string[],
  totalBudget: null as number | null,
  include_intercity: false,
})

function handleSubmit() {
  if (!form.destination.trim()) {
    ElMessage.warning(t('form.needDestination'))
    return
  }
  if (!dateRange.value || dateRange.value.length !== 2) {
    ElMessage.warning(t('form.needDates'))
    return
  }
  const [start, end] = dateRange.value
  const days = (new Date(end).getTime() - new Date(start).getTime()) / 86_400_000 + 1
  if (days > 15) {
    ElMessage.warning(t('form.tooLong'))
    return
  }

  emit('submit', {
    destination: form.destination.trim(),
    start_date: start,
    end_date: end,
    travelers: form.travelers,
    budget_level: form.budget_level as TravelRequest['budget_level'],
    preferences: form.preferences,
    pace: form.pace as TravelRequest['pace'],
    transport: form.transport as TravelRequest['transport'],
    hotel_level: form.hotel_level as TravelRequest['hotel_level'],
    dietary: form.dietary,
    total_budget: form.totalBudget ?? undefined,
    include_intercity: form.include_intercity,
  })
}
</script>

<template>
  <el-form label-position="top" class="plan-form" @submit.prevent="handleSubmit">
    <div class="form-grid">
      <el-form-item :label="t('form.destination')">
        <el-select
          v-model="form.destination"
          filterable
          allow-create
          default-first-option
          :placeholder="t('form.destinationPlaceholder')"
        >
          <el-option v-for="city in CITY_OPTIONS" :key="city" :label="city" :value="city" />
        </el-select>
      </el-form-item>

      <el-form-item :label="t('form.dates')">
        <el-date-picker
          v-model="dateRange"
          type="daterange"
          value-format="YYYY-MM-DD"
          :start-placeholder="t('form.startPlaceholder')"
          :end-placeholder="t('form.endPlaceholder')"
          :range-separator="t('form.rangeSeparator')"
          :clearable="false"
        />
      </el-form-item>

      <el-form-item :label="t('form.travelers')">
        <el-input-number v-model="form.travelers" :min="1" :max="20" />
      </el-form-item>

      <el-form-item :label="t('form.pace')">
        <el-radio-group v-model="form.pace">
          <el-radio-button value="relaxed">{{ t('common.pace.relaxed') }}</el-radio-button>
          <el-radio-button value="normal">{{ t('common.pace.normal') }}</el-radio-button>
          <el-radio-button value="intense">{{ t('common.pace.intense') }}</el-radio-button>
        </el-radio-group>
      </el-form-item>

      <el-form-item :label="t('form.budgetLevel')">
        <el-select v-model="form.budget_level">
          <el-option :label="t('common.budgetLevel.economy')" value="economy" />
          <el-option :label="t('common.budgetLevel.comfort')" value="comfort" />
          <el-option :label="t('common.budgetLevel.luxury')" value="luxury" />
        </el-select>
      </el-form-item>

      <el-form-item :label="t('form.hotelLevel')">
        <el-select v-model="form.hotel_level">
          <el-option :label="t('form.hotel.hostel')" value="hostel" />
          <el-option :label="t('form.hotel.3star')" value="3star" />
          <el-option :label="t('form.hotel.4star')" value="4star" />
          <el-option :label="t('form.hotel.5star')" value="5star" />
        </el-select>
      </el-form-item>

      <el-form-item :label="t('form.transport')">
        <el-select v-model="form.transport">
          <el-option :label="t('form.transportOption.walk')" value="walk" />
          <el-option :label="t('form.transportOption.transit')" value="transit" />
          <el-option :label="t('form.transportOption.driving')" value="driving" />
          <el-option :label="t('form.transportOption.taxi')" value="taxi" />
          <el-option :label="t('form.transportOption.mixed')" value="mixed" />
        </el-select>
      </el-form-item>

      <el-form-item :label="t('form.totalBudget')">
        <el-input-number
          v-model="form.totalBudget"
          :min="0"
          :step="500"
          :controls="false"
          :placeholder="t('form.totalBudgetPlaceholder')"
          class="budget-input"
        />
      </el-form-item>
    </div>

    <el-form-item :label="t('form.preferences')">
      <el-checkbox-group v-model="form.preferences" :max="8" class="checkbox-group">
        <el-checkbox v-for="tag in PREFERENCE_OPTIONS" :key="tag.value" :value="tag.value">
          {{ t(tag.labelKey) }}
        </el-checkbox>
      </el-checkbox-group>
    </el-form-item>

    <el-form-item :label="t('form.dietary')">
      <el-select
        v-model="form.dietary"
        multiple
        filterable
        allow-create
        default-first-option
        :placeholder="t('form.dietaryPlaceholder')"
      >
        <el-option
          v-for="item in DIETARY_OPTIONS"
          :key="item.value"
          :label="t(item.labelKey)"
          :value="item.value"
        />
      </el-select>
    </el-form-item>

    <div class="form-footer">
      <el-checkbox v-model="form.include_intercity">{{ t('form.includeIntercity') }}</el-checkbox>
      <el-button type="primary" size="large" native-type="submit" :loading="loading">
        {{ t('form.submit') }}
      </el-button>
    </div>

    <p class="form-hint">
      {{ t('form.hint') }}
    </p>
  </el-form>
</template>

<style scoped>
.plan-form {
  padding: 24px;
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
}

.form-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
  gap: 0 20px;
}

.form-grid :deep(.el-select),
.form-grid :deep(.el-date-editor),
.form-grid :deep(.el-input-number) {
  width: 100%;
}

.budget-input :deep(.el-input__inner) {
  text-align: left;
}

.checkbox-group {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 16px;
}

.form-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-top: 8px;
}

.form-hint {
  margin: 16px 0 0;
  font-size: 12px;
  color: var(--color-text-secondary);
}
</style>
