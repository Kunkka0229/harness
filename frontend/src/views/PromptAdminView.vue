<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { promptApi } from '@/api'
import { ApiError } from '@/api/http'
import type { AgentRegistry, PromptTemplate } from '@/api/types'
import { useToastStore } from '@/stores/toast'
import { formatDateTime } from '@/utils/format'

const toast = useToastStore()
const route = useRoute()
const router = useRouter()

/** 场景的中文名（后端只返回英文 scene） */
const SCENE_LABEL: Record<string, string> = { study: '学习', interview: '面试', quiz: '出题', note: '笔记', workflow: '编排' }

/** 哪些智能体会在对话页直接用到（对应后端 MODE_AGENT），用来提示“去哪里验证效果” */
const MODE_OF_AGENT: Record<string, string> = { study_tutor: '学习', interview_host: '面试', note_assistant: '笔记' }

// ---------- 左栏：智能体注册表，按场景分组 ----------
const registry = ref<AgentRegistry>({})

interface Target {
  scene: string
  agent: string | null // null = 该场景的公共模板
}

const groups = computed(() => {
  const byScene = new Map<string, { agent: string; name: string }[]>()
  for (const [agent, info] of Object.entries(registry.value)) {
    if (!byScene.has(info.scene)) byScene.set(info.scene, [])
    byScene.get(info.scene)!.push({ agent, name: info.name })
  }
  return [...byScene.entries()].map(([scene, agents]) => ({ scene, agents }))
})

// 当前选中的 (scene, agent) 放在 URL 上：刷新页面不丢
const target = computed<Target | null>(() => {
  const scene = typeof route.query.scene === 'string' ? route.query.scene : null
  if (!scene) return null
  const agent = typeof route.query.agent === 'string' && route.query.agent ? route.query.agent : null
  return { scene, agent }
})

function select(t: Target) {
  router.replace({ query: { scene: t.scene, ...(t.agent ? { agent: t.agent } : {}) } })
}
function isSelected(t: Target) {
  return target.value?.scene === t.scene && target.value?.agent === t.agent
}

const targetLabel = computed(() => {
  const t = target.value
  if (!t) return ''
  return t.agent ? `${registry.value[t.agent]?.name ?? t.agent}（${t.agent}）` : `公共模板 · ${t.scene}`
})

async function loadRegistry() {
  try {
    registry.value = await promptApi.agents()
    // 没选中时默认选第一个智能体
    const first = Object.entries(registry.value)[0]
    if (!target.value && first) select({ scene: first[1].scene, agent: first[0] })
  } catch (e) {
    toast.error(e)
  }
}
loadRegistry()

// ---------- 右栏：版本列表 ----------
const versions = ref<PromptTemplate[]>([])
const loading = ref(false)
const viewingId = ref<number | null>(null)
const compare = ref(false)
const activatingId = ref<number | null>(null)
// 新建表单的开关：必须定义在下面的 watch 之前，immediate watch 在 setup 中途就会执行回调
const editorOpen = ref(false)

const active = computed(() => versions.value.find((v) => v.is_active) ?? null)
const viewing = computed(() => versions.value.find((v) => v.id === viewingId.value) ?? active.value ?? versions.value[0] ?? null)

async function loadVersions() {
  const t = target.value
  if (!t) return
  loading.value = true
  try {
    const list = await promptApi.versions(t.scene, t.agent)
    if (target.value !== t) return // 加载期间切换了目标
    versions.value = list
    if (!list.some((v) => v.id === viewingId.value)) viewingId.value = null
  } catch (e) {
    toast.error(e)
  } finally {
    loading.value = false
  }
}

watch(target, () => {
  versions.value = []
  viewingId.value = null
  compare.value = false
  editorOpen.value = false
  loadVersions()
}, { immediate: true })

async function activate(v: PromptTemplate) {
  const verb = active.value && v.version < active.value.version ? '回滚到' : '发布'
  if (!confirm(`${verb} v${v.version}？当前生效的 ${active.value ? `v${active.value.version}` : '（无）'} 会被停用。`)) return
  activatingId.value = v.id
  try {
    await promptApi.activate(v.id)
    toast.success(`已${verb} v${v.version}，缓存已清除，下一次对话即生效`)
    await loadVersions()
    viewingId.value = v.id
  } catch (e) {
    toast.error(e)
  } finally {
    activatingId.value = null
  }
}

// ---------- 新建版本 ----------
const saving = ref(false)
const form = reactive({ content: '', variables: '', description: '', activate: false })
const formErrors = ref<Record<string, string>>({})

/** 从正文里找出 {变量} 占位符 */
function detectVariables(text: string): string[] {
  return [...new Set([...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]!))]
}
const detected = computed(() => detectVariables(form.content))

function openEditor(base: PromptTemplate | null) {
  // 以某个版本为底稿修改（默认是生效版本），比从空白开始更符合“改提示词”的实际操作
  form.content = base?.content ?? ''
  form.variables = (base?.variables ?? []).join(', ')
  form.description = ''
  form.activate = false
  formErrors.value = {}
  editorOpen.value = true
}

async function submit() {
  const t = target.value
  if (!t) return
  formErrors.value = {}
  saving.value = true
  try {
    const created = await promptApi.create({
      agent_name: t.agent,
      scene: t.scene,
      content: form.content,
      variables: form.variables.split(/[,，\s]+/).filter(Boolean),
      description: form.description.trim() || null,
      activate: form.activate,
    })
    toast.success(`已创建 v${created.version}${created.is_active ? ' 并生效' : '（未生效，可稍后发布）'}`)
    editorOpen.value = false
    await loadVersions()
    viewingId.value = created.id
  } catch (e) {
    if (e instanceof ApiError && Object.keys(e.fieldErrors).length) formErrors.value = e.fieldErrors
    else toast.error(e) // 409 PROMPT_VERSION_CONFLICT：两人同时创建，重试即可
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div class="flex h-full">
    <!-- 左栏：场景 → 公共模板 + 智能体 -->
    <aside class="w-64 shrink-0 overflow-y-auto border-r border-slate-200 bg-white px-3 py-4">
      <div v-for="(g, gi) in groups" :key="g.scene" :class="gi > 0 ? 'mt-3 border-t border-slate-100 pt-3' : ''">
        <!-- 场景标题：中文名 + 英文 scene -->
        <div class="mb-1.5 flex items-baseline gap-1.5 px-2">
          <span class="text-[13px] font-semibold text-slate-700">{{ SCENE_LABEL[g.scene] ?? g.scene }}</span>
          <span class="font-mono text-[11px] text-slate-400">{{ g.scene }}</span>
        </div>

        <!-- 公共模板：每组第一项，用图标区分 -->
        <button
          class="nav-item"
          :class="isSelected({ scene: g.scene, agent: null }) ? 'nav-item-active' : 'text-slate-500'"
          @click="select({ scene: g.scene, agent: null })"
        >
          <span class="flex h-5 w-5 shrink-0 items-center justify-center rounded bg-slate-100 text-[11px] text-slate-500">公</span>
          <span class="text-sm">公共模板</span>
        </button>

        <!-- 智能体：名字一行、id 一行，不再挤在一起 -->
        <button
          v-for="a in g.agents"
          :key="a.agent"
          class="nav-item"
          :class="isSelected({ scene: g.scene, agent: a.agent }) ? 'nav-item-active' : 'text-slate-700'"
          @click="select({ scene: g.scene, agent: a.agent })"
        >
          <span class="flex h-5 w-5 shrink-0 items-center justify-center rounded bg-indigo-50 text-[11px] text-indigo-500">
            {{ a.name.slice(0, 1) }}
          </span>
          <span class="min-w-0">
            <span class="block text-sm leading-tight">{{ a.name }}</span>
            <span class="block truncate font-mono text-[11px] leading-tight text-slate-400">{{ a.agent }}</span>
          </span>
        </button>
      </div>
    </aside>

    <!-- 右栏 -->
    <section v-if="target" class="min-w-0 flex-1 overflow-y-auto">
      <div class="mx-auto max-w-5xl space-y-4 p-6">
        <div class="flex items-center gap-3">
          <div>
            <h1 class="text-lg font-semibold">{{ targetLabel }}</h1>
            <p class="text-xs text-slate-400">
              <template v-if="!target.agent">
                公共模板会拼接在该场景下每个智能体的模板前面（中间用 --- 分隔）；只有公共模板、没有私有模板时不会生效。
              </template>
              <template v-else-if="MODE_OF_AGENT[target.agent]">
                发布后到「对话」页的 {{ MODE_OF_AGENT[target.agent] }} 模式发一句话即可验证效果。
              </template>
              <template v-else>该智能体在后续课程（多智能体编排）中使用。</template>
            </p>
          </div>
          <button class="btn-primary ml-auto" @click="openEditor(active ?? versions[0] ?? null)">+ 新建版本</button>
        </div>

        <!-- 新建版本表单 -->
        <form v-if="editorOpen" class="card space-y-3 p-5" @submit.prevent="submit">
          <div class="flex items-center">
            <h2 class="font-semibold">新建版本</h2>
            <span class="ml-2 text-xs text-slate-400">版本号由后端自动生成（当前最大版本 + 1）</span>
          </div>
          <div>
            <label class="mb-1 block text-sm text-slate-500">正文</label>
            <textarea v-model="form.content" rows="12" class="input font-mono text-[13px]" maxlength="20000" required />
            <div class="mt-1 flex justify-between text-xs">
              <span class="text-red-600">{{ formErrors.content }}</span>
              <span class="text-slate-400">{{ form.content.length }}/20000</span>
            </div>
          </div>
          <div class="grid gap-3 sm:grid-cols-2">
            <div>
              <label class="mb-1 block text-sm text-slate-500">变量（逗号分隔）</label>
              <input v-model="form.variables" class="input" placeholder="如 target_job, level" />
              <p class="mt-1 text-xs text-slate-400">
                正文中检测到：
                <template v-if="detected.length">
                  <code v-for="v in detected" :key="v" class="mr-1 rounded bg-slate-100 px-1">{{ v }}</code>
                  <button type="button" class="text-indigo-600 underline" @click="form.variables = detected.join(', ')">填入</button>
                </template>
                <template v-else>无</template>
              </p>
            </div>
            <div>
              <label class="mb-1 block text-sm text-slate-500">版本说明</label>
              <input v-model="form.description" class="input" maxlength="255" placeholder="如：语气更温和" />
              <p v-if="formErrors.description" class="mt-1 text-xs text-red-600">{{ formErrors.description }}</p>
            </div>
          </div>
          <div class="flex items-center gap-3">
            <label class="flex items-center gap-1.5 text-sm">
              <input v-model="form.activate" type="checkbox" class="accent-indigo-600" />
              创建后立即生效
            </label>
            <button type="button" class="btn-ghost ml-auto" @click="editorOpen = false">取消</button>
            <button type="submit" class="btn-primary" :disabled="saving || !form.content.trim()">
              {{ saving ? '保存中…' : '创建' }}
            </button>
          </div>
        </form>

        <!-- 版本列表 -->
        <div class="card overflow-hidden">
          <div v-if="loading && !versions.length" class="py-10 text-center text-sm text-slate-400">加载中…</div>
          <div v-else-if="!versions.length" class="py-10 text-center text-sm text-slate-400">
            还没有任何版本<template v-if="target.agent">，对话时会使用代码里的默认提示词兜底</template>
          </div>
          <table v-else class="w-full text-sm">
            <thead class="bg-slate-50 text-left text-xs text-slate-500">
              <tr>
                <th class="px-4 py-2 font-normal">版本</th>
                <th class="font-normal">状态</th>
                <th class="font-normal">说明</th>
                <th class="font-normal">变量</th>
                <th class="font-normal">创建时间</th>
                <th />
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="v in versions"
                :key="v.id"
                class="cursor-pointer border-t border-slate-100"
                :class="viewing?.id === v.id ? 'bg-indigo-50/50' : 'hover:bg-slate-50'"
                @click="viewingId = v.id"
              >
                <td class="px-4 py-2 font-medium">
                  v{{ v.version }}
                  <span class="text-xs font-normal text-slate-300" title="数据库主键 id，不是版本号">(id {{ v.id }})</span>
                </td>
                <td>
                  <span v-if="v.is_active" class="rounded-full bg-emerald-100 px-2 py-0.5 text-xs text-emerald-700">生效中</span>
                  <span v-else class="text-xs text-slate-400">未生效</span>
                </td>
                <td class="max-w-56 truncate text-slate-600" :title="v.description ?? ''">{{ v.description || '—' }}</td>
                <td class="text-xs text-slate-500">{{ v.variables.join(', ') || '—' }}</td>
                <td class="text-xs text-slate-500">{{ formatDateTime(v.created_at) }}</td>
                <td class="pr-3 text-right whitespace-nowrap">
                  <button class="btn-ghost px-2 text-xs" @click.stop="openEditor(v)">基于此版本修改</button>
                  <button
                    v-if="!v.is_active"
                    class="btn px-2 text-xs text-indigo-600 hover:bg-indigo-50"
                    :disabled="activatingId !== null"
                    @click.stop="activate(v)"
                  >
                    {{ activatingId === v.id ? '处理中…' : active && v.version < active.version ? '回滚到此版本' : '发布' }}
                  </button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- 正文预览 / 与生效版本对比 -->
        <div v-if="viewing && !editorOpen" class="rounded-xl border border-dashed border-slate-300 bg-slate-50/60 p-5">
          <div class="mb-3 flex items-center gap-2">
            <h2 class="font-semibold">预览：v{{ viewing.version }}</h2>
            <span v-if="viewing.is_active" class="rounded-full bg-emerald-100 px-2 py-0.5 text-xs text-emerald-700">生效中</span>
            <span class="text-xs text-slate-400">只读 · 点击上方表格的其他行切换版本，要修改请点「基于此版本修改」</span>
            <label v-if="active && active.id !== viewing.id" class="flex items-center gap-1.5 text-xs text-slate-500">
              <input v-model="compare" type="checkbox" class="accent-indigo-600" />
              与生效版本 v{{ active.version }} 并排对比
            </label>
          </div>
          <div class="grid gap-3" :class="compare && active && active.id !== viewing.id ? 'md:grid-cols-2' : ''">
            <pre class="rounded-lg bg-white p-4 text-[13px] leading-relaxed whitespace-pre-wrap">{{ viewing.content }}</pre>
            <div v-if="compare && active && active.id !== viewing.id">
              <div class="mb-1 text-xs text-emerald-700">生效中 v{{ active.version }}</div>
              <pre class="rounded-lg bg-emerald-50/60 p-4 text-[13px] leading-relaxed whitespace-pre-wrap">{{ active.content }}</pre>
            </div>
          </div>
        </div>
      </div>
    </section>
    <section v-else class="flex flex-1 items-center justify-center text-sm text-slate-400">选择左侧的智能体或公共模板</section>
  </div>
</template>

<style scoped>
@reference '../style.css';

.nav-item {
  @apply mb-0.5 flex w-full items-center gap-2.5 rounded-md border-l-2 border-transparent py-1.5 pr-2 pl-2 text-left transition hover:bg-slate-50;
}
/* 选中：左侧色条 + 浅底 */
.nav-item-active {
  @apply border-indigo-500 bg-indigo-50 text-indigo-700 hover:bg-indigo-50;
}
</style>
