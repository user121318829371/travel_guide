/**
 * 免登录设备标识（ADR-001）：首次访问生成 UUID 存入 localStorage，
 * 所有 API 请求经 axios 拦截器自动携带 `X-Device-Id`。
 */

const STORAGE_KEY = 'travel_guide_device_id'

export function getDeviceId(): string {
  let deviceId = localStorage.getItem(STORAGE_KEY)
  if (!deviceId) {
    deviceId = crypto.randomUUID()
    localStorage.setItem(STORAGE_KEY, deviceId)
  }
  return deviceId
}
