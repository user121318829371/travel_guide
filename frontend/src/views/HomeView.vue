<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'
import PlanForm from '@/components/PlanForm.vue'
import client from '@/api/client'
import { fetchHistory, setFavorite } from '@/api/itinerary'
import { useItineraryStream } from '@/composables/useItineraryStream'
import { useAppStore } from '@/stores'
import { formatRangeLabel } from '@/utils/datetime'
import type { HealthResponse, ItinerarySummary, TaskAccepted, TravelRequest } from '@/types/models'

const router = useRouter()
const app = useAppStore()
const { t, locale } = useI18n()
const { stages, progress, streaming, error, itinerary, connect, close } = useItineraryStream()

const submitting = ref(false)
const apiStatus = ref<'checking' | 'ok' | 'down'>('checking')
const history = ref<ItinerarySummary[]>([])
const historyLoading = ref(false)

const busy = computed(() => submitting.value || streaming.value)
const showProgress = computed(() => streaming.value || stages.value.length > 0 || Boolean(error.value))

const STAGE_KEYS: Record<string, string> = {
  intent: 'home.stage.intent',
  discovery: 'home.stage.discovery',
  planning: 'home.stage.planning',
  review: 'home.stage.review',
  photos: 'home.stage.photos',
  save: 'home.stage.save',
}

function stageLabel(stage: string): string {
  const key = STAGE_KEYS[stage]
  return key ? t(key) : stage
}

function formatRange(item: ItinerarySummary): string {
  return formatRangeLabel(item.start_date, item.end_date, item.days, locale.value)
}

async function loadHistory() {
  historyLoading.value = true
  try {
    history.value = await fetchHistory()
  } catch {
    history.value = []
  } finally {
    historyLoading.value = false
  }
}

function openItinerary(item: ItinerarySummary) {
  router.push({ name: 'plan', params: { id: item.id } })
}

async function toggleFavorite(item: ItinerarySummary) {
  const next = !item.favorite
  try {
    await setFavorite(item.id, next)
    item.favorite = next
  } catch {
    ElMessage.error(t('home.favoriteFailed'))
  }
}

onMounted(async () => {
  void loadHistory()
  try {
    const { data } = await client.get<HealthResponse>('/healthz')
    apiStatus.value = data.status === 'ok' ? 'ok' : 'down'
    app.setApiHealthy(data.status === 'ok')
  } catch {
    apiStatus.value = 'down'
    app.setApiHealthy(false)
  }
})

// 生成完成即进入结果页；出发前仍停留在本页看进度
watch(itinerary, (value) => {
  if (value) {
    router.push({ name: 'plan', params: { id: value.id } })
  }
})

async function handleSubmit(payload: TravelRequest) {
  if (busy.value) return
  submitting.value = true
  try {
    const { data } = await client.post<TaskAccepted>('/itineraries', payload)
    connect(data.stream_url)
  } catch (err) {
    ElMessage.error((err as { message?: string }).message ?? t('home.submitFailed'))
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <section class="home">
    <header class="hero">
      <h1>{{ t('home.title') }}</h1>
      <p class="subtitle">{{ t('home.subtitle') }}</p>
    </header>

    <PlanForm :loading="busy" @submit="handleSubmit" />

    <section v-if="showProgress" class="progress-card">
      <div class="progress-head">
        <span class="title">{{ t('home.progressTitle') }}</span>
        <span class="percent">{{ progress }}%</span>
      </div>
      <el-progress :percentage="progress" :show-text="false" :stroke-width="6" />

      <ul class="stage-list">
        <li v-for="item in stages" :key="item.stage" class="stage-item done">
          <span class="dot" />
          <span class="stage-name">{{ stageLabel(item.stage) }}</span>
          <span class="stage-message">{{ item.message }}</span>
        </li>
      </ul>

      <el-alert
        v-if="error"
        type="error"
        :closable="false"
        show-icon
        :title="error.message"
        class="error-alert"
      >
        <template #default>
          <span>{{ t('home.errorCode', { code: error.code }) }}</span>
          <el-button link type="primary" @click="close">{{ t('common.close') }}</el-button>
        </template>
      </el-alert>
    </section>

    <section v-if="historyLoading || history.length" class="history-card">
      <div class="history-head">
        <span class="title">{{ t('home.historyTitle') }}</span>
        <el-button link type="primary" :loading="historyLoading" @click="loadHistory">
          {{ t('common.refresh') }}
        </el-button>
      </div>
      <ul v-if="history.length" class="history-list">
        <li v-for="item in history" :key="item.id" class="history-item" @click="openItinerary(item)">
          <div class="history-info">
            <span class="history-title">
              {{ item.title }}
              <el-tag v-if="item.role === 'editor'" size="small" type="success" effect="plain">
                {{ t('home.collabTag') }}
              </el-tag>
            </span>
            <span class="history-meta">{{ formatRange(item) }}</span>
          </div>
          <el-button
            link
            class="fav-btn"
            :class="{ active: item.favorite }"
            :title="item.favorite ? t('common.unfavorite') : t('common.favorite')"
            @click.stop="toggleFavorite(item)"
          >
            {{ item.favorite ? '★' : '☆' }}
          </el-button>
        </li>
      </ul>
      <p v-else class="history-empty">{{ t('home.historyLoading') }}</p>
    </section>

    <footer class="footer">
      <span class="status">
        <span class="status-dot" :class="apiStatus" />
        {{
          apiStatus === 'ok'
            ? t('home.backendOk')
            : apiStatus === 'down'
              ? t('home.backendDown')
              : t('home.backendChecking')
        }}
      </span>
      <span class="version">v0.5.0 · M5</span>
    </footer>
  </section>
</template>

<style scoped>
.home {
  max-width: 900px;
  margin: 0 auto;
  padding: 48px 24px 72px;
}

.hero {
  margin-bottom: 24px;
}

h1 {
  font-size: 32px;
  margin: 0 0 8px;
}

.subtitle {
  color: var(--color-text-secondary);
  margin: 0;
}

.progress-card {
  margin-top: 20px;
  padding: 20px 24px;
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
}

.progress-head {
  display: flex;
  justify-content: space-between;
  margin-bottom: 10px;
}

.title {
  font-weight: 600;
}

.percent {
  color: var(--color-primary);
  font-variant-numeric: tabular-nums;
}

.stage-list {
  list-style: none;
  margin: 16px 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.stage-item {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 14px;
}

.dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #16a34a;
  flex: none;
}

.stage-name {
  min-width: 190px;
  font-weight: 500;
}

.stage-message {
  color: var(--color-text-secondary);
  font-size: 13px;
}

.error-alert {
  margin-top: 16px;
}

.history-card {
  margin-top: 20px;
  padding: 20px 24px;
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
}

.history-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 10px;
}

.history-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
}

.history-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 4px;
  border-bottom: 1px solid var(--color-border);
  cursor: pointer;
}

.history-item:last-child {
  border-bottom: none;
}

.history-item:hover {
  background: var(--color-bg-hover, rgba(0, 0, 0, 0.03));
}

.history-info {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.history-title {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.history-meta {
  font-size: 12px;
  color: var(--color-text-secondary);
}

.fav-btn {
  font-size: 20px;
  color: #a1a1aa;
  flex: none;
}

.fav-btn.active {
  color: #f59e0b;
}

.history-empty {
  margin: 0;
  color: var(--color-text-secondary);
  font-size: 13px;
}

.footer {
  display: flex;
  justify-content: space-between;
  margin-top: 24px;
  font-size: 12px;
  color: var(--color-text-secondary);
}

.status {
  display: flex;
  align-items: center;
  gap: 6px;
}

.status-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #d4d4d8;
}

.status-dot.ok {
  background: #16a34a;
}

.status-dot.down {
  background: #dc2626;
}
</style>
