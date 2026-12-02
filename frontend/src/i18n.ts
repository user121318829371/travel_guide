/**
 * i18n 基础设施：zh-CN（默认）/ en-US，语言偏好持久化到 localStorage。
 * 组件内使用 useI18n() 的 t / $t；非组件 TS 文件使用 i18n.global.t。
 */
import type { WritableComputedRef } from 'vue'
import { createI18n } from 'vue-i18n'

import zhCN, { type MessageSchema } from '@/locales/zh-CN'
import enUS from '@/locales/en-US'

export const LOCALE_STORAGE_KEY = 'travel_guide_locale'

export type AppLocale = 'zh-CN' | 'en-US'

const SUPPORTED: AppLocale[] = ['zh-CN', 'en-US']

function detectLocale(): AppLocale {
  const saved = localStorage.getItem(LOCALE_STORAGE_KEY)
  return SUPPORTED.includes(saved as AppLocale) ? (saved as AppLocale) : 'zh-CN'
}

export const i18n = createI18n<[MessageSchema], AppLocale>({
  legacy: false,
  locale: detectLocale(),
  fallbackLocale: 'zh-CN',
  messages: {
    'zh-CN': zhCN,
    'en-US': enUS,
  },
})

/** 切换语言：写入 localStorage 并更新全局 locale。 */
export function setAppLocale(locale: AppLocale) {
  localStorage.setItem(LOCALE_STORAGE_KEY, locale)
  // legacy: false 模式下 global.locale 是 WritableComputedRef，类型签名上做一次收窄
  ;(i18n.global.locale as unknown as WritableComputedRef<AppLocale>).value = locale
}

export default i18n
