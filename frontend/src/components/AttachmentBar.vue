<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue'
import { fileApi } from '@/api'
import type { Resource } from '@/api/types'
import { useToastStore } from '@/stores/toast'
import { isParsing, loadRememberedFiles, rememberFileId } from '@/utils/files'

/**
 * 对话附件栏（第 14 课）：选中的文档会作为 attachment_ids 发给后端，
 * 后端就只在这些文件里做知识库检索（“针对这份资料提问”）。
 */
const model = defineModel<Resource[]>({ required: true })
defineProps<{ disabled?: boolean }>()

const MAX = 5 // 与后端 ChatRequest.attachment_ids 的 max_length 一致
const ACCEPT = '.pdf,.docx,.txt,.md' // 只有文档会被解析入库，图片等选了也检索不到

const toast = useToastStore()
const open = ref(false)
const loadingDocs = ref(false)
const docs = ref<Resource[]>([]) // 可选的文档（本浏览器上传过的）
const uploading = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)

const selected = (id: number) => model.value.some((f) => f.id === id)

async function toggleOpen() {
  open.value = !open.value
  if (!open.value) return
  loadingDocs.value = true
  try {
    docs.value = (await loadRememberedFiles()).filter((f) => f.kind === 'file')
  } finally {
    loadingDocs.value = false
  }
}

function toggle(f: Resource) {
  if (selected(f.id)) model.value = model.value.filter((x) => x.id !== f.id)
  else if (model.value.length >= MAX) toast.info(`最多选 ${MAX} 个附件`)
  else model.value = [...model.value, f]
}

function remove(id: number) {
  model.value = model.value.filter((x) => x.id !== id)
}

async function onPick(e: Event) {
  const list = Array.from((e.target as HTMLInputElement).files ?? [])
  if (fileInput.value) fileInput.value.value = ''
  if (!list.length) return
  uploading.value = true
  for (const file of list) {
    if (model.value.length >= MAX) {
      toast.info(`最多选 ${MAX} 个附件`)
      break
    }
    try {
      const { file: f } = await fileApi.upload(file, 'general', 'long')
      rememberFileId(f.id) // 文件页也能看到它
      if (!selected(f.id)) model.value = [...model.value, f]
    } catch (err) {
      toast.error(err)
    }
  }
  uploading.value = false
  open.value = false
}

// ---- 解析中的附件：每 2 秒刷新一次状态，直到出结果 ----
let timer: number | undefined
async function poll() {
  const parsing = model.value.filter(isParsing)
  const results = await Promise.allSettled(parsing.map((f) => fileApi.get(f.id)))
  const fresh = new Map(results.flatMap((r) => (r.status === 'fulfilled' ? [[r.value.id, r.value] as const] : [])))
  // 等待期间用户可能删掉了某个附件，所以按当前列表逐个替换，而不是整体覆盖
  model.value = model.value.map((f) => fresh.get(f.id) ?? f)
}
watch(
  () => model.value.some(isParsing),
  function loop(anyParsing) {
    window.clearTimeout(timer)
    if (anyParsing) timer = window.setTimeout(() => poll().finally(() => loop(model.value.some(isParsing))), 2000)
  },
  { immediate: true },
)
onBeforeUnmount(() => window.clearTimeout(timer))

const STATUS_TEXT: Record<string, string> = { pending: '排队中', processing: '解析中', failed: '解析失败', none: '不会解析' }
</script>

<template>
  <div class="relative flex flex-wrap items-center gap-1.5">
    <button
      type="button"
      class="btn-ghost border border-slate-200 px-2.5 py-1 text-xs"
      :disabled="disabled || uploading"
      title="选择知识库文档：本轮只在这些文件里检索"
      @click="toggleOpen"
    >
      {{ uploading ? '上传中…' : `📎 附件 ${model.length}/${MAX}` }}
    </button>

    <!-- 已选附件 -->
    <span
      v-for="f in model"
      :key="f.id"
      class="inline-flex max-w-52 items-center gap-1 rounded-md border px-2 py-0.5 text-xs"
      :class="
        f.parse_status === 'done'
          ? 'border-indigo-200 bg-indigo-50 text-indigo-700'
          : f.parse_status === 'failed' || f.parse_status === 'none'
            ? 'border-red-200 bg-red-50 text-red-600'
            : 'border-amber-200 bg-amber-50 text-amber-700'
      "
      :title="f.file_name"
    >
      <span
        v-if="isParsing(f)"
        class="h-2.5 w-2.5 shrink-0 animate-spin rounded-full border-2 border-current border-t-transparent"
      />
      <span class="truncate">{{ f.file_name }}</span>
      <span v-if="f.parse_status !== 'done'" class="shrink-0 opacity-75">· {{ STATUS_TEXT[f.parse_status] ?? f.parse_status }}</span>
      <button type="button" class="shrink-0 px-0.5 opacity-60 hover:opacity-100" :disabled="disabled" @click="remove(f.id)">×</button>
    </span>

    <!-- 选择弹层 -->
    <template v-if="open">
      <div class="fixed inset-0 z-10" @click="open = false" />
      <div class="absolute bottom-full left-0 z-20 mb-2 w-96 rounded-lg border border-slate-200 bg-white p-2 shadow-lg">
        <div class="mb-1 flex items-center justify-between px-1 text-xs text-slate-500">
          <span>选择文档（只在选中的文件里检索）</span>
          <input ref="fileInput" type="file" class="hidden" :accept="ACCEPT" multiple @change="onPick" />
          <button type="button" class="text-indigo-600 hover:underline" @click="fileInput?.click()">+ 上传新文档</button>
        </div>
        <div v-if="loadingDocs" class="py-6 text-center text-xs text-slate-400">加载中…</div>
        <div v-else-if="!docs.length" class="py-6 text-center text-xs text-slate-400">
          还没有文档，点右上角上传（支持 {{ ACCEPT }}）
        </div>
        <ul v-else class="max-h-64 overflow-y-auto">
          <li v-for="f in docs" :key="f.id">
            <label
              class="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-sm hover:bg-slate-50"
              :class="f.parse_status === 'done' ? '' : 'opacity-60'"
            >
              <input type="checkbox" class="accent-indigo-600" :checked="selected(f.id)" @change="toggle(f)" />
              <span class="min-w-0 flex-1 truncate" :title="f.file_name">{{ f.file_name }}</span>
              <span v-if="f.parse_status !== 'done'" class="shrink-0 text-xs text-slate-400">
                {{ STATUS_TEXT[f.parse_status] ?? f.parse_status }}
              </span>
            </label>
          </li>
        </ul>
      </div>
    </template>
  </div>
</template>
