<script setup lang="ts">
// 应用外壳：仅负责布局占位与路由出口，不承载业务逻辑
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import en from 'element-plus/es/locale/lang/en'

import { setAppLocale, type AppLocale } from '@/i18n'

const { t, locale } = useI18n()

// Element Plus 组件语言随 i18n locale 响应式切换
const elementLocale = computed(() => (locale.value === 'zh-CN' ? zhCn : en))

function onLocaleChange(value: AppLocale) {
  setAppLocale(value)
}
</script>

<template>
  <el-config-provider :locale="elementLocale">
    <div class="app-shell">
      <header class="app-header">
        <RouterLink to="/" class="brand">
          <img src="/favicon.svg" alt="" width="24" height="24" />
          <span>{{ t('common.brand') }}</span>
        </RouterLink>
        <el-select
          :model-value="locale"
          size="small"
          class="locale-switch"
          @change="onLocaleChange"
        >
          <el-option label="中文" value="zh-CN" />
          <el-option label="English" value="en-US" />
        </el-select>
      </header>

      <main class="app-main">
        <RouterView />
      </main>
    </div>
  </el-config-provider>
</template>

<style scoped>
.app-shell {
  min-height: 100vh;
  display: flex;
  flex-direction: column;
}

.app-header {
  height: 56px;
  display: flex;
  align-items: center;
  padding: 0 24px;
  border-bottom: 1px solid var(--color-border);
  background: var(--color-surface);
}

.brand {
  display: flex;
  align-items: center;
  gap: 8px;
  font-weight: 600;
  color: var(--color-text);
  text-decoration: none;
}

.locale-switch {
  margin-left: auto;
  width: 112px;
}

.app-main {
  flex: 1;
  min-height: 0;
}
</style>
