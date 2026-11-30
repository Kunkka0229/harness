import { createPinia } from 'pinia'
import { createApp } from 'vue'
import App from './App.vue'
import { setAuthExpiredHandler } from './api/http'
import router from './router'
import { useAuthStore } from './stores/auth'
import './style.css'

const app = createApp(App)
app.use(createPinia())
app.use(router)

// 令牌彻底失效：清登录态并跳登录页，带上当前地址，登录后回来
setAuthExpiredHandler(() => {
  useAuthStore().clearLocal()
  const current = router.currentRoute.value
  if (current.name !== 'login') router.replace({ name: 'login', query: { redirect: current.fullPath } })
})

app.mount('#app')
