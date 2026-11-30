/**
 * POST + SSE 流式请求。
 *
 * 浏览器自带的 EventSource 只支持 GET、不能带 Authorization 头，
 * 所以用 fetch 拿到 ReadableStream，自己按 SSE 协议切分事件：
 *   event: delta
 *   data: {"text":"你好"}
 *   （空行 = 一个事件结束）
 * 以 ":" 开头的行是注释（后端空闲时发的 ": ping" 保活），直接忽略。
 */
import { tokenStorage } from '@/utils/token'
import { ApiError, notifyAuthExpired, refreshTokenOnce } from './http'
import type { MessageMeta, Source } from './types'

/** 后端 ChatService.stream 推送的四种事件。 */
export type ChatStreamEvent =
  // sources：第 14 课起，开始推流前就把检索到的引用来源告诉前端
  | { event: 'start'; data: { user_message_id: number; message_id: number; sources?: Source[] } }
  | { event: 'delta'; data: { text: string } }
  | { event: 'done'; data: { message_id: number; usage: MessageMeta['usage']; first_token_ms: number | null } }
  | { event: 'error'; data: { error: string; message: string } }

interface RawEvent {
  event: string
  data: string
}

/** 把一个事件块（多行文本）解析成 {event, data}；纯注释块返回 null。 */
function parseBlock(block: string): RawEvent | null {
  let event = 'message' // SSE 规范：没写 event: 时默认是 message
  const data: string[] = []
  for (const line of block.split('\n')) {
    if (!line || line.startsWith(':')) continue
    const i = line.indexOf(':')
    const field = i === -1 ? line : line.slice(0, i)
    // 冒号后面如果紧跟一个空格，规范要求去掉这一个空格
    let value = i === -1 ? '' : line.slice(i + 1)
    if (value.startsWith(' ')) value = value.slice(1)
    if (field === 'event') event = value
    else if (field === 'data') data.push(value)
  }
  return data.length ? { event, data: data.join('\n') } : null
}

async function post(url: string, body: unknown, signal?: AbortSignal): Promise<Response> {
  const token = tokenStorage.getAccess()
  return fetch(`/api/v1${url}`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Accept: 'text/event-stream',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(body),
    signal,
  })
}

/**
 * 发起流式请求，逐个回调事件。
 * - 推流开始前的错误（401/404/422/429…）：后端返回普通 JSON 错误，这里抛 ApiError
 * - 推流开始后的错误：以 error 事件回调，函数正常结束
 * - 调用 signal 对应的 abort()：抛 DOMException(name='AbortError')
 */
export async function postSSE(
  url: string,
  body: unknown,
  onEvent: (e: ChatStreamEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  let res = await post(url, body, signal)

  // 令牌过期：刷新一次再重试（和 axios 拦截器共用同一个刷新 Promise）
  if (res.status === 401 && tokenStorage.getRefresh()) {
    try {
      await refreshTokenOnce()
    } catch {
      notifyAuthExpired()
      throw new ApiError(401, { error: 'UNAUTHORIZED', message: '登录已过期，请重新登录' })
    }
    res = await post(url, body, signal)
  }

  if (!res.ok || !res.body) {
    if (res.status === 401) notifyAuthExpired()
    const err = await res.json().catch(() => ({}))
    throw new ApiError(res.status, err, `请求失败（HTTP ${res.status}）`)
  }

  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  while (true) {
    const { value, done } = await reader.read()
    if (done) break
    // 网络分包不按事件边界走：先攒进 buffer，按空行切出完整事件，剩下的半截留到下一轮
    buffer += value
    // 统一换行为 \n；末尾单独的 \r 先留着，它可能和下一包开头的 \n 组成一个 \r\n
    const tail = buffer.endsWith('\r') ? '\r' : ''
    buffer = buffer.slice(0, buffer.length - tail.length).replace(/\r\n?/g, '\n') + tail
    let sep: number
    while ((sep = buffer.indexOf('\n\n')) !== -1) {
      const raw = parseBlock(buffer.slice(0, sep))
      buffer = buffer.slice(sep + 2)
      if (!raw) continue
      let data: unknown
      try {
        data = JSON.parse(raw.data) // 后端 ServerSentEvent(data=...) 会 JSON 编码
      } catch {
        console.warn('无法解析的 SSE 事件', raw)
        continue
      }
      onEvent({ event: raw.event, data } as ChatStreamEvent)
    }
  }
}
