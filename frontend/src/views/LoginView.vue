<script setup lang="ts">
import { reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { authApi } from '@/api'
import { ApiError } from '@/api/http'
import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'

const auth = useAuthStore()
const toast = useToastStore()
const router = useRouter()
const route = useRoute()

const tab = ref<'login' | 'register'>('login')
const form = reactive({ username: '', password: '', nickname: '' })
const fieldErrors = ref<Record<string, string>>({})
const loading = ref(false)

function switchTab(t: 'login' | 'register') {
  tab.value = t
  fieldErrors.value = {}
}

async function submit() {
  fieldErrors.value = {}
  loading.value = true
  try {
    if (tab.value === 'register') {
      await authApi.register({
        username: form.username,
        password: form.password,
        nickname: form.nickname || null,
      })
      toast.success('注册成功，已自动登录')
    }
    await auth.login(form.username, form.password)
    const redirect = typeof route.query.redirect === 'string' ? route.query.redirect : '/'
    router.replace(redirect)
  } catch (e) {
    // 422：字段级错误显示在输入框下方；其他错误（401 密码错、409 重名、429 限流）走 toast
    if (e instanceof ApiError && Object.keys(e.fieldErrors).length) fieldErrors.value = e.fieldErrors
    else toast.error(e)
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="flex min-h-full items-center justify-center bg-gradient-to-br from-indigo-50 to-slate-100 p-4">
    <div class="card w-full max-w-sm p-6">
      <h1 class="mb-1 text-xl font-semibold">Harness</h1>
      <p class="mb-5 text-sm text-slate-500">AI 学习助手 · 本地调试前端</p>

      <div class="mb-5 grid grid-cols-2 rounded-lg bg-slate-100 p-1 text-sm">
        <button
          v-for="t in ['login', 'register'] as const"
          :key="t"
          class="rounded-md py-1.5 transition"
          :class="tab === t ? 'bg-white font-medium shadow-sm' : 'text-slate-500'"
          @click="switchTab(t)"
        >
          {{ t === 'login' ? '登录' : '注册' }}
        </button>
      </div>

      <form class="space-y-4" @submit.prevent="submit">
        <div>
          <label class="mb-1 block text-sm text-slate-600">用户名</label>
          <input v-model.trim="form.username" class="input" autocomplete="username" required />
          <p v-if="fieldErrors.username" class="mt-1 text-xs text-red-600">{{ fieldErrors.username }}</p>
          <p v-else-if="tab === 'register'" class="mt-1 text-xs text-slate-400">3-32 位字母、数字、下划线</p>
        </div>
        <div>
          <label class="mb-1 block text-sm text-slate-600">密码</label>
          <input
            v-model="form.password"
            type="password"
            class="input"
            :autocomplete="tab === 'login' ? 'current-password' : 'new-password'"
            required
          />
          <p v-if="fieldErrors.password" class="mt-1 text-xs text-red-600">{{ fieldErrors.password }}</p>
          <p v-else-if="tab === 'register'" class="mt-1 text-xs text-slate-400">至少 8 位，同时包含字母和数字，不能包含用户名</p>
        </div>
        <div v-if="tab === 'register'">
          <label class="mb-1 block text-sm text-slate-600">昵称（可选）</label>
          <input v-model.trim="form.nickname" class="input" maxlength="64" />
          <p v-if="fieldErrors.nickname" class="mt-1 text-xs text-red-600">{{ fieldErrors.nickname }}</p>
        </div>
        <p v-if="fieldErrors.__root__ || fieldErrors.body" class="text-xs text-red-600">
          {{ fieldErrors.__root__ || fieldErrors.body }}
        </p>
        <button type="submit" class="btn-primary w-full py-2" :disabled="loading">
          {{ loading ? '请稍候…' : tab === 'login' ? '登录' : '注册并登录' }}
        </button>
      </form>
    </div>
  </div>
</template>
