<script setup lang="ts">
import { ref, watch } from 'vue'
import { fileApi, userApi } from '@/api'
import { ApiError } from '@/api/http'
import JobProfileCard from '@/components/JobProfileCard.vue'
import { useAuthStore } from '@/stores/auth'
import { useToastStore } from '@/stores/toast'
import { formatDateTime } from '@/utils/format'

const auth = useAuthStore()
const toast = useToastStore()

const nickname = ref('')
const nicknameError = ref('')
const saving = ref(false)
const uploading = ref(false)
const avatarInput = ref<HTMLInputElement | null>(null)

watch(
  () => auth.user,
  (u) => (nickname.value = u?.nickname ?? ''),
  { immediate: true },
)

async function save() {
  nicknameError.value = ''
  saving.value = true
  try {
    auth.user = await userApi.update({ nickname: nickname.value.trim() || null })
    toast.success('已保存')
  } catch (e) {
    if (e instanceof ApiError && e.fieldErrors.nickname) nicknameError.value = e.fieldErrors.nickname
    else toast.error(e)
  } finally {
    saving.value = false
  }
}

async function onAvatar(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0]
  if (!file) return
  uploading.value = true
  try {
    // 头像走通用上传接口：purpose=avatar 时后端会顺带把它设为当前用户头像
    await fileApi.upload(file, 'avatar', 'permanent')
    await auth.fetchMe()
    toast.success('头像已更新')
  } catch (err) {
    toast.error(err)
  } finally {
    uploading.value = false
    if (avatarInput.value) avatarInput.value.value = ''
  }
}
</script>

<template>
  <div class="h-full overflow-y-auto">
    <div v-if="auth.user" class="mx-auto max-w-2xl space-y-4 p-6">
      <div class="card flex items-center gap-5 p-5">
        <img v-if="auth.user.avatar_url" :src="auth.user.avatar_url" class="h-20 w-20 rounded-full object-cover" alt="头像" />
        <div v-else class="flex h-20 w-20 items-center justify-center rounded-full bg-indigo-100 text-2xl font-semibold text-indigo-700">
          {{ (auth.user.nickname || auth.user.username).slice(0, 1).toUpperCase() }}
        </div>
        <div class="space-y-2">
          <div class="text-lg font-semibold">{{ auth.user.nickname || auth.user.username }}</div>
          <input ref="avatarInput" type="file" accept=".png,.jpg,.jpeg,.webp" class="hidden" @change="onAvatar" />
          <button class="btn-ghost border border-slate-200" :disabled="uploading" @click="avatarInput?.click()">
            {{ uploading ? '上传中…' : '更换头像' }}
          </button>
        </div>
      </div>

      <div class="card space-y-4 p-5">
        <dl class="grid grid-cols-[6rem_1fr] gap-y-2 text-sm">
          <dt class="text-slate-500">用户 ID</dt>
          <dd>{{ auth.user.id }}</dd>
          <dt class="text-slate-500">用户名</dt>
          <dd>{{ auth.user.username }}</dd>
          <dt class="text-slate-500">状态</dt>
          <dd>{{ auth.user.is_active ? '正常' : '已禁用' }}</dd>
          <dt class="text-slate-500">注册时间</dt>
          <dd>{{ formatDateTime(auth.user.created_at) }}</dd>
        </dl>

        <form class="space-y-2" @submit.prevent="save">
          <label class="block text-sm text-slate-500">昵称</label>
          <div class="flex gap-2">
            <input v-model="nickname" class="input" maxlength="64" placeholder="留空则显示用户名" />
            <button type="submit" class="btn-primary shrink-0" :disabled="saving">保存</button>
          </div>
          <p v-if="nicknameError" class="text-xs text-red-600">{{ nicknameError }}</p>
        </form>
      </div>

      <!-- 第 12 课：求职画像 -->
      <JobProfileCard />
    </div>
    <div v-else class="py-24 text-center text-sm text-slate-400">加载中…</div>
  </div>
</template>
