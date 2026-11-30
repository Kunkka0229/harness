<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { sessionApi } from '@/api'
import type { Session, SessionMode } from '@/api/types'
import { useToastStore } from '@/stores/toast'
import { formatTime } from '@/utils/format'

const props = defineProps<{ activeId: number | null }>()

const router = useRouter()
const toast = useToastStore()

const MODES: { value: SessionMode; label: string }[] = [
  { value: 'study', label: '学习' },
  { value: 'interview', label: '面试' },
  { value: 'note', label: '笔记' },
]
const MODE_KEY = 'harness.session_mode'
const PAGE_SIZE = 20

function readMode(): SessionMode {
  try {
    const v = localStorage.getItem(MODE_KEY)
    if (v === 'study' || v === 'interview' || v === 'note') return v
  } catch {
    /* ignore */
  }
  return 'study'
}

const mode = ref<SessionMode>(readMode())
const sessions = ref<Session[]>([])
const page = ref(1)
const total = ref(0)
const loading = ref(false)
const creating = ref(false)

const editingId = ref<number | null>(null)
const editTitle = ref('')
const editInput = ref<HTMLInputElement[]>([])

/** reset=true 重新加载第一页；否则追加下一页。 */
async function load(reset = true) {
  loading.value = true
  try {
    const nextPage = reset ? 1 : page.value + 1
    const res = await sessionApi.list(mode.value, nextPage, PAGE_SIZE)
    sessions.value = reset ? res.items : [...sessions.value, ...res.items]
    page.value = res.page
    total.value = res.total
  } catch (e) {
    toast.error(e)
  } finally {
    loading.value = false
  }
}

watch(
  mode,
  (m) => {
    try {
      localStorage.setItem(MODE_KEY, m)
    } catch {
      /* ignore */
    }
    load(true)
  },
  { immediate: true },
)

async function createSession(): Promise<Session | null> {
  creating.value = true
  try {
    const s = await sessionApi.create(mode.value)
    sessions.value.unshift(s)
    total.value += 1
    await router.push({ name: 'chat', params: { sessionId: s.id } }) // 等路由切完，调用方拿到的 s 已是当前会话
    return s
  } catch (e) {
    toast.error(e)
    return null
  } finally {
    creating.value = false
  }
}

async function startRename(s: Session) {
  editingId.value = s.id
  editTitle.value = s.title
  await nextTick()
  editInput.value[0]?.select()
}

async function commitRename(s: Session) {
  const title = editTitle.value.trim()
  editingId.value = null
  if (!title || title === s.title) return
  try {
    const updated = await sessionApi.rename(s.id, title)
    Object.assign(s, updated)
    toast.success('已重命名')
  } catch (e) {
    toast.error(e)
  }
}

async function remove(s: Session) {
  if (!confirm(`删除会话「${s.title}」？消息会一并删除。`)) return
  try {
    await sessionApi.remove(s.id)
    sessions.value = sessions.value.filter((x) => x.id !== s.id)
    total.value -= 1
    if (props.activeId === s.id) router.push({ name: 'chat' })
    toast.success('已删除')
  } catch (e) {
    toast.error(e)
  }
}

// 父组件（ChatView）发消息后调用 refresh 更新标题和排序；没有会话时调用 createSession 自动建一个
// mode：当前选中的模式标签，ChatView 据此判断要不要显示模拟面试栏（第 15 课）
defineExpose({ refresh: () => load(true), createSession, mode })
</script>

<template>
  <aside class="flex h-full w-64 shrink-0 flex-col border-r border-slate-200 bg-white">
    <div class="space-y-3 p-3">
      <div class="grid grid-cols-3 rounded-lg bg-slate-100 p-1 text-sm">
        <button
          v-for="m in MODES"
          :key="m.value"
          class="rounded-md py-1 transition"
          :class="mode === m.value ? 'bg-white font-medium shadow-sm' : 'text-slate-500'"
          @click="mode = m.value"
        >
          {{ m.label }}
        </button>
      </div>
      <button class="btn-primary w-full" :disabled="creating" @click="createSession">+ 新建会话</button>
    </div>

    <ul class="flex-1 overflow-y-auto px-2 pb-2">
      <li
        v-for="s in sessions"
        :key="s.id"
        class="group mb-0.5 flex cursor-pointer items-center gap-1 rounded-md px-2 py-2 text-sm"
        :class="s.id === activeId ? 'bg-indigo-50 text-indigo-700' : 'hover:bg-slate-50'"
        @click="router.push({ name: 'chat', params: { sessionId: s.id } })"
      >
        <input
          v-if="editingId === s.id"
          ref="editInput"
          v-model="editTitle"
          class="input py-1"
          maxlength="255"
          @click.stop
          @keydown.enter="commitRename(s)"
          @keydown.esc="editingId = null"
          @blur="commitRename(s)"
        />
        <template v-else>
          <div class="min-w-0 flex-1">
            <div class="truncate">{{ s.title }}</div>
            <div class="text-xs text-slate-400">{{ formatTime(s.updated_at) }}</div>
          </div>
          <div class="hidden shrink-0 gap-0.5 group-hover:flex">
            <button class="rounded px-1.5 py-0.5 text-xs text-slate-500 hover:bg-slate-200" title="重命名" @click.stop="startRename(s)">
              改名
            </button>
            <button class="rounded px-1.5 py-0.5 text-xs text-red-500 hover:bg-red-100" title="删除" @click.stop="remove(s)">
              删除
            </button>
          </div>
        </template>
      </li>

      <li v-if="!loading && !sessions.length" class="px-2 py-6 text-center text-sm text-slate-400">还没有会话</li>
      <li v-if="sessions.length < total" class="px-2 py-2">
        <button class="btn-ghost w-full" :disabled="loading" @click="load(false)">
          {{ loading ? '加载中…' : `加载更多（${sessions.length}/${total}）` }}
        </button>
      </li>
    </ul>
  </aside>
</template>
