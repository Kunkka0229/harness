import { defineStore } from 'pinia'
import { ref } from 'vue'
import { ApiError } from '@/api/http'

export interface Toast {
  id: number
  type: 'success' | 'error' | 'info'
  text: string
}

let seq = 0

export const useToastStore = defineStore('toast', () => {
  const items = ref<Toast[]>([])

  function push(type: Toast['type'], text: string, ms = 3500) {
    const id = ++seq
    items.value.push({ id, type, text })
    setTimeout(() => (items.value = items.value.filter((t) => t.id !== id)), ms)
  }

  /** 把任意异常转成可读提示；ApiError 附带 request_id，方便对照后端日志。 */
  function error(e: unknown) {
    if (e instanceof ApiError) {
      const rid = e.requestId ? `（request_id: ${e.requestId.slice(0, 8)}）` : ''
      push('error', `${e.message}${rid}`, 6000)
    } else {
      push('error', e instanceof Error ? e.message : String(e), 6000)
    }
  }

  return {
    items,
    success: (t: string) => push('success', t),
    info: (t: string) => push('info', t),
    error,
  }
})
