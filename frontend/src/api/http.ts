/**
 * axios 实例：
 * 1. 自动带 Authorization: Bearer <access_token>
 * 2. 成功时拆掉 {code, message, data} 外壳，调用方直接拿 data
 * 3. 失败时统一转成 ApiError
 * 4. 401 时用 refresh_token 换新令牌并重放原请求（并发请求只刷新一次）
 */
import axios, { AxiosError, type AxiosRequestConfig, type InternalAxiosRequestConfig } from 'axios'
import { tokenStorage } from '@/utils/token'
import type { ApiErrorBody, ApiResponse, FieldError, TokenPair } from './types'

export class ApiError extends Error {
  status: number // HTTP 状态码，网络错误时为 0
  error: string // 后端业务错误码，如 UNAUTHORIZED / VALIDATION_ERROR
  requestId?: string
  details?: unknown

  constructor(status: number, body: Partial<ApiErrorBody>, fallback = '请求失败') {
    super(body.message || fallback)
    this.status = status
    this.error = body.error || 'UNKNOWN'
    this.requestId = body.request_id
    this.details = body.details
  }

  /** 422 校验错误转成 { 字段名: 提示 }，方便表单逐项展示。 */
  get fieldErrors(): Record<string, string> {
    if (this.error !== 'VALIDATION_ERROR' || !Array.isArray(this.details)) return {}
    return Object.fromEntries((this.details as FieldError[]).map((e) => [e.field, e.message]))
  }
}

export const http = axios.create({ baseURL: '/api/v1', timeout: 120_000 })

http.interceptors.request.use((config) => {
  const token = tokenStorage.getAccess()
  if (token && !config.headers.Authorization) config.headers.Authorization = `Bearer ${token}`
  return config
})

/** 令牌彻底失效时的回调（由 auth store 注册：清状态并跳登录页）。 */
let onAuthExpired: () => void = () => {}
export function setAuthExpiredHandler(fn: () => void) {
  onAuthExpired = fn
}
export function notifyAuthExpired() {
  tokenStorage.clear()
  onAuthExpired()
}

// 正在进行中的刷新请求：多个请求同时 401 时共用这一个 Promise，避免 refresh_token 被重复轮换
let refreshing: Promise<string> | null = null

/** 刷新令牌（并发去重）。axios 拦截器和 SSE 的 fetch 共用。 */
export function refreshTokenOnce(): Promise<string> {
  refreshing ??= refreshAccessToken().finally(() => (refreshing = null))
  return refreshing
}

async function refreshAccessToken(): Promise<string> {
  const refreshToken = tokenStorage.getRefresh()
  if (!refreshToken) throw new Error('no refresh token')
  // 用裸 axios 发，不走拦截器，避免刷新失败时递归
  const res = await axios.post<ApiResponse<TokenPair>>('/api/v1/auth/refresh', { refresh_token: refreshToken })
  const { access_token, refresh_token } = res.data.data
  tokenStorage.set(access_token, refresh_token)
  return access_token
}

type RetryConfig = InternalAxiosRequestConfig & { _retried?: boolean }

http.interceptors.response.use(
  (res) => res,
  async (err: AxiosError<ApiErrorBody>) => {
    const config = err.config as RetryConfig | undefined
    const status = err.response?.status ?? 0
    const isAuthUrl = config?.url?.startsWith('/auth/')

    if (status === 401 && config && !config._retried && !isAuthUrl && tokenStorage.getRefresh()) {
      config._retried = true
      try {
        const token = await refreshTokenOnce()
        config.headers.Authorization = `Bearer ${token}`
        return http(config)
      } catch {
        notifyAuthExpired()
        return Promise.reject(new ApiError(401, { error: 'UNAUTHORIZED', message: '登录已过期，请重新登录' }))
      }
    }

    if (status === 401 && !isAuthUrl) notifyAuthExpired()

    if (!err.response) {
      return Promise.reject(new ApiError(0, { error: 'NETWORK_ERROR' }, '网络错误：后端没启动或连不上'))
    }
    return Promise.reject(new ApiError(status, err.response.data ?? {}, `请求失败（HTTP ${status}）`))
  },
)

/** 发请求并直接返回 data 字段。 */
export async function request<T>(config: AxiosRequestConfig): Promise<T> {
  const res = await http.request<ApiResponse<T>>(config)
  return res.data.data
}
