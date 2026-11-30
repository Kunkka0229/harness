<script setup lang="ts">
import { computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'

const auth = useAuthStore()
const toast = useToastStore()
const router = useRouter()

const nav = computed(() => [
  { name: 'chat', label: '对话' },
  { name: 'files', label: '文件' },
  { name: 'knowledge', label: '知识库' }, // 第 14 课
  { name: 'profile', label: '个人资料' },
  // 管理员才显示（第 11 课）
  ...(auth.isAdmin ? [{ name: 'admin-prompts', label: '提示词管理' }] : []),
])

onMounted(async () => {
  if (auth.isAdmin === null) auth.checkAdmin()
  // 刷新页面后 store 是空的：用本地令牌拉一次当前用户（令牌失效会被拦截器带去登录页）
  if (!auth.user) {
    try {
      await auth.fetchMe()
    } catch (e) {
      toast.error(e)
    }
  }
})

async function logout() {
  await auth.logout()
  router.replace({ name: 'login' })
}
</script>

<template>
  <div class="flex h-full flex-col">
    <header class="flex h-12 shrink-0 items-center gap-6 border-b border-slate-200 bg-white px-4">
      <span class="font-semibold text-indigo-600">Harness</span>
      <nav class="flex gap-1 text-sm">
        <RouterLink
          v-for="n in nav"
          :key="n.name"
          :to="{ name: n.name }"
          class="rounded-md px-3 py-1.5 text-slate-600 hover:bg-slate-100"
          active-class="!bg-indigo-50 !text-indigo-700 font-medium"
        >
          {{ n.label }}
        </RouterLink>
      </nav>
      <div class="ml-auto flex items-center gap-3 text-sm">
        <img v-if="auth.user?.avatar_url" :src="auth.user.avatar_url" class="h-7 w-7 rounded-full object-cover" alt="" />
        <div
          v-else-if="auth.user"
          class="flex h-7 w-7 items-center justify-center rounded-full bg-indigo-100 text-xs font-medium text-indigo-700"
        >
          {{ (auth.user.nickname || auth.user.username).slice(0, 1).toUpperCase() }}
        </div>
        <span class="text-slate-600">{{ auth.user?.nickname || auth.user?.username }}</span>
        <button class="btn-ghost" @click="logout">退出</button>
      </div>
    </header>
    <main class="min-h-0 flex-1">
      <RouterView />
    </main>
  </div>
</template>
