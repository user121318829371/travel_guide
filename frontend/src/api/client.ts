/**
 * Axios 实例：统一 baseURL、超时与错误归一化。
 * 约定：所有请求走 /api/v1，开发环境由 Vite 代理转发到 FastAPI。
 */
import axios, { AxiosError } from 'axios'

import i18n from '@/i18n'
import { getDeviceId } from '@/utils/device'

export interface ApiError {
  code: string
  message: string
  retryable: boolean
}

// 后端未给出错误详情时，将 Axios 的原始错误映射为本地化的用户可见文案
function fallbackMessage(error: AxiosError): string {
  if (error.code === 'ECONNABORTED') return i18n.global.t('api.timeout')
  if (error.message === 'Network Error') return i18n.global.t('api.networkError')
  return error.message
}

const client = axios.create({
  baseURL: '/api/v1',
  timeout: 60_000,
  headers: { 'Content-Type': 'application/json' },
})

client.interceptors.request.use((config) => {
  // 免登录归属（M5）：localStorage UUID 随所有请求上送
  config.headers.set('X-Device-Id', getDeviceId())
  return config
})

client.interceptors.response.use(
  (resp) => resp,
  (error: AxiosError<{ error?: ApiError; detail?: string }>) => {
    const payload = error.response?.data
    const normalized: ApiError = {
      code: payload?.error?.code ?? `HTTP_${error.response?.status ?? 0}`,
      message: payload?.error?.message ?? payload?.detail ?? fallbackMessage(error),
      retryable: payload?.error?.retryable ?? false,
    }
    return Promise.reject(normalized)
  },
)

export default client
