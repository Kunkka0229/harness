/** 令牌持久化：放 localStorage，刷新页面后仍保持登录。 */

const ACCESS = 'harness.access_token'
const REFRESH = 'harness.refresh_token'

function read(key: string): string | null {
  try {
    return localStorage.getItem(key)
  } catch {
    return null
  }
}

function write(key: string, value: string | null) {
  try {
    if (value === null) localStorage.removeItem(key)
    else localStorage.setItem(key, value)
  } catch {
    /* 隐私模式等场景下存储不可用，忽略 */
  }
}

export const tokenStorage = {
  getAccess: () => read(ACCESS),
  getRefresh: () => read(REFRESH),
  set(access: string, refresh: string) {
    write(ACCESS, access)
    write(REFRESH, refresh)
  },
  clear() {
    write(ACCESS, null)
    write(REFRESH, null)
  },
}
