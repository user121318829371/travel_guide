/**
 * 应用级状态（ADR-001：v1 免登录，以 device_id 作为行程归属标识）。
 * 业务状态（行程树）在 M1 起新增 stores/itinerary.ts。
 */
import { defineStore } from 'pinia'

const DEVICE_ID_KEY = 'tg:device_id'

function ensureDeviceId(): string {
  let id = localStorage.getItem(DEVICE_ID_KEY)
  if (!id) {
    id = crypto.randomUUID()
    localStorage.setItem(DEVICE_ID_KEY, id)
  }
  return id
}

export const useAppStore = defineStore('app', {
  state: () => ({
    deviceId: ensureDeviceId(),
    apiHealthy: null as boolean | null,
  }),
  actions: {
    setApiHealthy(v: boolean) {
      this.apiHealthy = v
    },
  },
})
