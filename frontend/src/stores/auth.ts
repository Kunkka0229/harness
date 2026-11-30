import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { authApi, promptApi, userApi } from '@/api'
import { ApiError } from '@/api/http'
import { tokenStorage } from '@/utils/token'
import type { User } from '@/api/types'

export const useAuthStore = defineStore('auth', () => {
  const user = ref<User | null>(null)
  const hasToken = ref(!!tokenStorage.getAccess())
  const isLoggedIn = computed(() => hasToken.value)
  // 是否管理员：UserOut 里没有 is_admin，用一个管理员接口探测（403 = 不是）；null = 还没探测
  const isAdmin = ref<boolean | null>(null)

  async function checkAdmin(): Promise<boolean> {
    try {
      await promptApi.agents()
      isAdmin.value = true
    } catch (e) {
      // 只有明确的 403 才判定为非管理员；网络错误等情况保持未知，下次再探测
      if (e instanceof ApiError && e.status === 403) isAdmin.value = false
    }
    return isAdmin.value === true
  }

  async function login(username: string, password: string) {
    const tokens = await authApi.login(username, password)
    tokenStorage.set(tokens.access_token, tokens.refresh_token)
    hasToken.value = true
    await fetchMe()
  }

  async function fetchMe() {
    user.value = await userApi.me()
    return user.value
  }

  /** 本地清理：令牌失效（刷新也失败）时由 http 拦截器调用。 */
  function clearLocal() {
    tokenStorage.clear()
    hasToken.value = false
    user.value = null
    isAdmin.value = null // 换账号登录要重新探测
  }

  async function logout() {
    try {
      // 带上 refresh_token 让后端一并吊销；失败也不影响本地登出
      await authApi.logout(tokenStorage.getRefresh())
    } catch {
      /* ignore */
    }
    clearLocal()
  }

  return { user, isLoggedIn, isAdmin, checkAdmin, login, fetchMe, logout, clearLocal }
})
