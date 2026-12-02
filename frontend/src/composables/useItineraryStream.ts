/**
 * SSE 生成进度订阅（开发文档 6.6）。
 *
 * 事件协议：stage → … → done / error；后端会先回放已产出事件，所以
 * 「POST 之后才连接」不会丢进度。
 */
import { onBeforeUnmount, ref, shallowRef } from 'vue'
import i18n from '@/i18n'
import type { Itinerary } from '@/types/models'

export interface StageInfo {
  stage: string
  progress: number
  message: string
}

export interface StreamError {
  code: string
  message: string
  retryable: boolean
}

export function useItineraryStream() {
  const stages = ref<StageInfo[]>([])
  const progress = ref(0)
  const streaming = ref(false)
  const error = ref<StreamError | null>(null)
  const itinerary = shallowRef<Itinerary | null>(null)

  let source: EventSource | null = null

  function close() {
    source?.close()
    source = null
    streaming.value = false
  }

  function connect(streamUrl: string) {
    close()
    stages.value = []
    progress.value = 0
    error.value = null
    itinerary.value = null
    streaming.value = true
    source = new EventSource(streamUrl)

    source.addEventListener('stage', (raw) => {
      const data = JSON.parse((raw as MessageEvent).data) as StageInfo
      const index = stages.value.findIndex((item) => item.stage === data.stage)
      if (index >= 0) stages.value[index] = data
      else stages.value.push(data)
      progress.value = data.progress
    })

    source.addEventListener('done', (raw) => {
      const data = JSON.parse((raw as MessageEvent).data) as {
        itinerary_id: string
        itinerary: Itinerary
      }
      itinerary.value = data.itinerary
      progress.value = 100
      close()
    })

    source.addEventListener('error', (raw) => {
      const event = raw as MessageEvent
      if (typeof event.data === 'string' && event.data) {
        const data = JSON.parse(event.data) as Partial<StreamError>
        error.value = {
          code: data.code ?? 'GENERATION_FAILED',
          message: data.message ?? i18n.global.t('stream.failed'),
          retryable: Boolean(data.retryable),
        }
      } else {
        // 原生 EventSource 网络错误（无 data）
        error.value = {
          code: 'SSE_DISCONNECTED',
          message: i18n.global.t('stream.disconnected'),
          retryable: true,
        }
      }
      close()
    })
  }

  onBeforeUnmount(close)

  return { stages, progress, streaming, error, itinerary, connect, close }
}
