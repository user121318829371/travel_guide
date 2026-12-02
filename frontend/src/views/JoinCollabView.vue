<script setup lang="ts">
/**
 * 协作邀请加入页（v2）：展示邀请公开预览，确认后加入协作并跳转行程页。
 * 与只读分享页（/s/:shareId）不同，加入后获得编辑权限。
 */
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { ElMessage } from 'element-plus'

import { fetchCollabInvite, joinCollab } from '@/api/itinerary'
import type { CollabInviteInfo } from '@/types/models'

const props = defineProps<{ token: string }>()
const router = useRouter()
const { t } = useI18n()

const info = ref<CollabInviteInfo | null>(null)
const loading = ref(true)
const joining = ref(false)
const notFound = ref(false)

onMounted(async () => {
  try {
    info.value = await fetchCollabInvite(props.token)
  } catch {
    notFound.value = true
  } finally {
    loading.value = false
  }
})

async function handleJoin() {
  if (joining.value) return
  joining.value = true
  try {
    const joined = await joinCollab(props.token)
    ElMessage.success(
      joined.role === 'owner'
        ? t('join.joinedAsOwner')
        : t('join.joined', { title: joined.title }),
    )
    router.replace({ name: 'plan', params: { id: joined.itinerary_id } })
  } catch (err) {
    ElMessage.error((err as { message?: string }).message || t('join.joinFailed'))
    joining.value = false
  }
}
</script>

<template>
  <section class="join">
    <el-skeleton v-if="loading" :rows="4" animated />

    <el-result
      v-else-if="notFound"
      icon="error"
      :title="t('join.invalidTitle')"
      :sub-title="t('join.invalidSub')"
    >
      <template #extra>
        <RouterLink to="/"><el-button type="primary">{{ t('join.backHome') }}</el-button></RouterLink>
      </template>
    </el-result>

    <div v-else-if="info" class="invite-card">
      <p class="invite-tag">{{ t('join.tag') }}</p>
      <h1>{{ info.title }}</h1>
      <p class="meta">
        {{ info.destination }} · {{ info.start_date }} {{ t('common.dateTo') }} {{ info.end_date }} ·
        {{ t('common.days', { n: info.days }) }}
      </p>
      <p class="members">{{ t('join.members', { n: info.member_count }) }}</p>
      <p class="hint">{{ t('join.hint') }}</p>
      <div class="actions">
        <el-button type="primary" size="large" :loading="joining" @click="handleJoin">
          {{ t('join.join') }}
        </el-button>
        <RouterLink to="/"><el-button size="large">{{ t('join.backHome') }}</el-button></RouterLink>
      </div>
    </div>
  </section>
</template>

<style scoped>
.join {
  max-width: 560px;
  margin: 0 auto;
  padding: 96px 24px 72px;
}

.invite-card {
  padding: 36px 40px;
  background: var(--color-surface);
  border: 1px solid var(--color-border);
  border-radius: var(--radius-md);
  text-align: center;
}

.invite-tag {
  display: inline-block;
  margin: 0 0 12px;
  padding: 2px 12px;
  border-radius: 999px;
  background: rgba(79, 70, 229, 0.1);
  color: var(--color-primary);
  font-size: 12px;
  font-weight: 600;
}

h1 {
  margin: 0 0 10px;
  font-size: 24px;
}

.meta,
.members {
  margin: 0 0 6px;
  color: var(--color-text-secondary);
  font-size: 14px;
}

.hint {
  margin: 18px 0 24px;
  font-size: 13px;
  color: var(--color-text-secondary);
}

.actions {
  display: flex;
  justify-content: center;
  gap: 12px;
}
</style>
