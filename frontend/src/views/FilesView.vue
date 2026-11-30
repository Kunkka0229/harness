<script setup lang="ts">
import { onBeforeUnmount, reactive, ref } from 'vue'
import { fileApi } from '@/api'
import type { DocCategory, Purpose, Resource, Retention } from '@/api/types'
import { useToastStore } from '@/stores/toast'
import { isParsing, loadRememberedFiles, writeFileIds } from '@/utils/files'
import { formatDateTime, formatSize } from '@/utils/format'

const toast = useToastStore()

// 后端暂无“文件列表”接口：上传/查询过的文件 id 记在 localStorage（见 utils/files.ts，对话页上传的附件也在里面）
const ACCEPT = '.pdf,.docx,.txt,.md,.png,.jpg,.jpeg,.webp,.mp3,.wav,.m4a'

const RETENTION_LABEL: Record<string, string> = { temporary: '临时 2 小时', long: '30 天', permanent: '永久' }
const CATEGORY_LABEL: Record<string, string> = { resume: '简历', study_material: '学习资料', general: '其他' }
/** 解析状态 → 文案 + 徽标颜色 */
const STATUS: Record<string, { label: string; cls: string }> = {
  none: { label: '无需解析', cls: 'bg-slate-100 text-slate-400' },
  pending: { label: '排队中', cls: 'bg-amber-50 text-amber-700' },
  processing: { label: '解析中', cls: 'bg-indigo-50 text-indigo-700' },
  done: { label: '已入库', cls: 'bg-emerald-50 text-emerald-700' },
  failed: { label: '失败', cls: 'bg-red-50 text-red-600' },
}

const saveIds = () => writeFileIds(files.value.map((f) => f.id))

const files = ref<Resource[]>([])
const purpose = ref<Purpose>('general')
const retention = ref<Retention>('long')
const docCategory = ref<DocCategory | ''>('') // '' = 自动识别
const uploading = ref(false)
const lookupId = ref('')
const fileInput = ref<HTMLInputElement | null>(null)

function upsert(r: Resource) {
  const i = files.value.findIndex((f) => f.id === r.id)
  if (i >= 0) files.value[i] = r
  else files.value.unshift(r)
  saveIds()
}

// ---------------- 解析状态轮询（第 13 课） ----------------
// 入库在 Celery worker 里异步执行，上传接口只返回 pending；前端每 2 秒查一次详情，直到出结果。
const POLL_MS = 2000
// 任务失败会自动重试（指数退避，最多 3 次），状态会 failed → processing 来回变；
// 所以刚变成 failed 的文件再观察 30 秒，避免过早下结论
const FAILED_GRACE_MS = 30_000
const failedSince = reactive(new Map<number, number>()) // 文件 id → 首次看到 failed 的时间

let timer: number | undefined
let stopped = false

/** 需要继续轮询的文件：排队中、解析中，或刚失败还在等重试的 */
function isActive(f: Resource) {
  return isParsing(f) || failedSince.has(f.id)
}

function schedule() {
  window.clearTimeout(timer)
  if (stopped) return
  // 等重试超过观察期的，认定为最终失败，不再轮询
  for (const [id, t] of failedSince) if (Date.now() - t > FAILED_GRACE_MS) failedSince.delete(id)
  if (files.value.some(isActive)) timer = window.setTimeout(poll, POLL_MS)
}

async function poll() {
  if (document.hidden) return schedule() // 标签页在后台时跳过这一轮，不白白请求
  const active = files.value.filter(isActive)
  const results = await Promise.allSettled(active.map((f) => fileApi.get(f.id)))
  results.forEach((r, i) => {
    if (r.status === 'fulfilled') onUpdate(active[i]!, r.value)
  })
  schedule()
}

/** 对比新旧状态：状态变化时给出提示 */
function onUpdate(prev: Resource, next: Resource) {
  if (next.parse_status === 'failed') {
    if (prev.parse_status !== 'failed') failedSince.set(next.id, Date.now())
  } else failedSince.delete(next.id)

  if (next.parse_status === 'done' && prev.parse_status !== 'done') {
    toast.success(`「${next.file_name}」已入库，识别为：${CATEGORY_LABEL[next.doc_category ?? ''] ?? next.doc_category}`)
  }
  upsert(next)
}

onBeforeUnmount(() => {
  stopped = true
  window.clearTimeout(timer)
})

// ---------------- 页面操作 ----------------
async function loadSaved() {
  files.value = await loadRememberedFiles() // 404（已删除/已过期被清理）的会被丢弃
  schedule() // 上次离开页面时还在解析的，接着轮询
}
loadSaved()

async function onPick(e: Event) {
  const list = (e.target as HTMLInputElement).files
  if (!list?.length) return
  uploading.value = true
  for (const file of Array.from(list)) {
    try {
      const category = purpose.value === 'general' ? docCategory.value || undefined : undefined
      const res = await fileApi.upload(file, purpose.value, retention.value, category)
      failedSince.delete(res.file.id) // 失败后重新上传同一文件 = 手动重试，清掉旧的失败记录
      upsert(res.file)
      toast.success(res.is_duplicate ? `「${file.name}」内容已存在，复用原文件` : `「${file.name}」上传成功`)
    } catch (err) {
      toast.error(err)
    }
  }
  uploading.value = false
  if (fileInput.value) fileInput.value.value = '' // 允许再次选择同一个文件
  schedule()
}

async function lookup() {
  const id = Number(lookupId.value)
  if (!Number.isInteger(id) || id <= 0) return toast.info('请输入正整数 ID')
  try {
    upsert(await fileApi.get(id))
    lookupId.value = ''
    schedule()
  } catch (e) {
    toast.error(e)
  }
}

async function refreshOne(f: Resource) {
  try {
    upsert(await fileApi.get(f.id)) // 预签名 URL 1 小时有效，过期后刷新一下拿新链接
  } catch (e) {
    toast.error(e)
  }
}

async function remove(f: Resource) {
  if (!confirm(`删除「${f.file_name}」？已入库的切片会一起删除。`)) return
  try {
    await fileApi.remove(f.id)
    files.value = files.value.filter((x) => x.id !== f.id)
    failedSince.delete(f.id)
    saveIds()
    toast.success('已删除')
  } catch (e) {
    toast.error(e)
  }
}

function statusOf(f: Resource) {
  const s = STATUS[f.parse_status] ?? { label: f.parse_status, cls: 'bg-slate-100 text-slate-500' }
  return f.parse_status === 'failed' && failedSince.has(f.id) ? { ...s, label: '失败，等待重试' } : s
}
</script>

<template>
  <div class="h-full overflow-y-auto">
    <div class="mx-auto max-w-5xl space-y-4 p-6">
      <div class="card space-y-4 p-5">
        <h2 class="font-semibold">上传文件</h2>
        <div class="flex flex-wrap items-end gap-3 text-sm">
          <label class="space-y-1">
            <span class="block text-slate-500">用途 purpose</span>
            <select v-model="purpose" class="input w-36">
              <option value="general">general 普通</option>
              <option value="avatar">avatar 头像</option>
            </select>
          </label>
          <label class="space-y-1">
            <span class="block text-slate-500">保留 retention</span>
            <select v-model="retention" class="input w-36" :disabled="purpose === 'avatar'">
              <option value="temporary">temporary 2h</option>
              <option value="long">long 30 天</option>
              <option value="permanent">permanent 永久</option>
            </select>
          </label>
          <label class="space-y-1">
            <span class="block text-slate-500">文档分类 doc_category</span>
            <select v-model="docCategory" class="input w-40" :disabled="purpose === 'avatar'">
              <option value="">自动识别</option>
              <option value="resume">resume 简历</option>
              <option value="study_material">study_material 学习资料</option>
              <option value="general">general 其他</option>
            </select>
          </label>
          <input ref="fileInput" type="file" class="hidden" :accept="ACCEPT" multiple @change="onPick" />
          <button class="btn-primary" :disabled="uploading" @click="fileInput?.click()">
            {{ uploading ? '上传中…' : '选择文件上传' }}
          </button>
        </div>
        <p class="text-xs leading-relaxed text-slate-400">
          支持 {{ ACCEPT }}；avatar 只能传图片，且会强制永久保存并设为当前头像。<br />
          PDF / DOCX / TXT / MD 上传后会在后台自动入库（解析 → 分类 → 切片 → 向量化），状态会自动刷新；
          分类选「自动识别」时由后端按关键词判断。扫描版 PDF 暂不支持（第 14 课 OCR）。
        </p>
      </div>

      <div class="card p-5">
        <div class="mb-4 flex items-center gap-3">
          <h2 class="font-semibold">我的文件</h2>
          <span class="text-xs text-slate-400">（后端暂无列表接口，仅显示本浏览器上传/查询过的）</span>
          <div class="ml-auto flex gap-2">
            <input v-model="lookupId" class="input w-32 py-1.5" placeholder="按 ID 查询" @keydown.enter="lookup" />
            <button class="btn-ghost border border-slate-200" @click="lookup">查询</button>
          </div>
        </div>

        <div v-if="!files.length" class="py-10 text-center text-sm text-slate-400">暂无文件</div>
        <table v-else class="w-full text-sm">
          <thead class="text-left text-xs text-slate-500">
            <tr class="border-b border-slate-100">
              <th class="py-2 font-normal">ID</th>
              <th class="font-normal">文件</th>
              <th class="font-normal">大小</th>
              <th class="font-normal">用途 / 保留</th>
              <th class="font-normal">过期时间</th>
              <th class="font-normal">知识库</th>
              <th />
            </tr>
          </thead>
          <tbody>
            <tr v-for="f in files" :key="f.id" class="border-b border-slate-50 align-middle">
              <td class="py-2 text-slate-400">{{ f.id }}</td>
              <td class="max-w-56">
                <div class="flex items-center gap-2">
                  <img v-if="f.kind === 'image'" :src="f.url" class="h-8 w-8 shrink-0 rounded object-cover" alt="" />
                  <span v-else class="shrink-0 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-500 uppercase">{{ f.kind }}</span>
                  <a :href="f.url" target="_blank" rel="noopener" class="truncate text-indigo-600 hover:underline" :title="f.file_name">
                    {{ f.file_name }}
                  </a>
                </div>
              </td>
              <td class="text-slate-500">{{ formatSize(f.size) }}</td>
              <td class="text-slate-500">{{ f.purpose }} / {{ RETENTION_LABEL[f.retention] ?? f.retention }}</td>
              <td class="text-slate-500">{{ formatDateTime(f.expire_at) }}</td>
              <td>
                <div class="flex flex-wrap items-center gap-1.5">
                  <span
                    class="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs whitespace-nowrap"
                    :class="statusOf(f).cls"
                    :title="f.parse_status === 'failed' ? '可重新上传同一文件来重试' : f.parse_status"
                  >
                    <span
                      v-if="f.parse_status === 'pending' || f.parse_status === 'processing'"
                      class="h-2.5 w-2.5 animate-spin rounded-full border-2 border-current border-t-transparent"
                    />
                    {{ statusOf(f).label }}
                  </span>
                  <span v-if="f.doc_category" class="rounded-full border border-slate-200 px-2 py-0.5 text-xs whitespace-nowrap text-slate-500">
                    {{ CATEGORY_LABEL[f.doc_category] ?? f.doc_category }}
                  </span>
                </div>
              </td>
              <td class="text-right whitespace-nowrap">
                <button class="btn-ghost px-2 text-xs" title="重新获取预签名链接" @click="refreshOne(f)">刷新</button>
                <button class="btn-danger px-2 text-xs" @click="remove(f)">删除</button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>
</template>
