<script setup lang="ts">
import { computed, reactive, ref } from 'vue'
import { userApi } from '@/api'
import { ApiError } from '@/api/http'
import type { Profile } from '@/api/types'
import TagInput from '@/components/TagInput.vue'
import { useToastStore } from '@/stores/toast'

const toast = useToastStore()

const LEVELS = ['初级', '中级', '高级', '资深', '专家']
const EMPTY = '未填写' // 与后端 prompt_render.DEFAULT_VALUE 一致

function blank(): Profile {
  return { target_job: null, years_experience: null, target_level: null, target_skills: [], weak_topics: [] }
}

const form = reactive<Profile>(blank())
const saved = ref<string>(JSON.stringify(blank())) // 上次保存的快照，用来判断有没有未保存的改动
const exists = ref(false) // 后端是否已有画像（GET 返回 null 表示没填过）
const loading = ref(true)
const saving = ref(false)
const errors = ref<Record<string, string>>({})

/** 提交给后端的数据：空字符串转 null，和 GET 回来的格式保持一致 */
function payload(): Profile {
  const s = (v: string | null) => (v?.trim() ? v.trim() : null)
  return {
    target_job: s(form.target_job),
    years_experience: s(form.years_experience),
    target_level: s(form.target_level),
    target_skills: [...form.target_skills],
    weak_topics: [...form.weak_topics],
  }
}
const dirty = computed(() => JSON.stringify(payload()) !== saved.value)

function fill(p: Profile | null) {
  Object.assign(form, p ?? blank())
  saved.value = JSON.stringify(payload())
}

async function load() {
  try {
    const p = await userApi.getProfile()
    exists.value = p !== null
    fill(p)
  } catch (e) {
    toast.error(e)
  } finally {
    loading.value = false
  }
}
load()

async function save() {
  errors.value = {}
  saving.value = true
  try {
    fill(await userApi.saveProfile(payload()))
    exists.value = true
    toast.success('画像已保存，下一次对话起生效')
  } catch (e) {
    if (e instanceof ApiError && Object.keys(e.fieldErrors).length) {
      // 422 的字段名可能是 target_skills.3（第 4 个标签出错），归到所属字段下显示
      const map: Record<string, string> = {}
      for (const [k, v] of Object.entries(e.fieldErrors)) map[k.split('.')[0]!] ??= v
      errors.value = map
    } else toast.error(e)
  } finally {
    saving.value = false
  }
}

/** 预览：对话时这些值会以什么样子进入提示词（与后端 profile_variables 的拼接方式一致） */
const preview = computed(() => {
  const p = payload()
  const v = (x: string | null) => x || EMPTY
  const list = (x: string[]) => (x.length ? x.join('、') : EMPTY)
  return [
    ['target_job', v(p.target_job)],
    ['years_experience', v(p.years_experience)],
    ['target_level', v(p.target_level)],
    ['target_skills', list(p.target_skills)],
    ['weak_topics', list(p.weak_topics)],
  ] as const
})
</script>

<template>
  <div class="card p-5">
    <div class="mb-4 flex items-center gap-2">
      <h2 class="font-semibold">求职画像</h2>
      <span v-if="!loading && !exists" class="rounded-full bg-amber-50 px-2 py-0.5 text-xs text-amber-700">还没填写</span>
      <span v-else-if="dirty" class="rounded-full bg-slate-100 px-2 py-0.5 text-xs text-slate-500">有未保存的修改</span>
    </div>
    <p class="mb-4 text-xs text-slate-400">
      对话时，学习导师、面试官会根据这些信息调整讲解深度和出题难度。
    </p>

    <div v-if="loading" class="py-6 text-center text-sm text-slate-400">加载中…</div>
    <form v-else class="space-y-4" @submit.prevent="save">
      <div class="grid gap-4 sm:grid-cols-3">
        <div class="sm:col-span-3">
          <label class="mb-1 block text-sm text-slate-500">目标岗位</label>
          <input v-model="form.target_job" class="input" maxlength="64" placeholder="如：Python 后端工程师" />
          <p v-if="errors.target_job" class="mt-1 text-xs text-red-600">{{ errors.target_job }}</p>
        </div>
        <div>
          <label class="mb-1 block text-sm text-slate-500">工作年限</label>
          <input v-model="form.years_experience" class="input" maxlength="32" placeholder="如：2 年 / 应届" />
          <p v-if="errors.years_experience" class="mt-1 text-xs text-red-600">{{ errors.years_experience }}</p>
        </div>
        <div class="sm:col-span-2">
          <label class="mb-1 block text-sm text-slate-500">目标级别</label>
          <div class="flex flex-wrap gap-1.5">
            <button
              v-for="l in LEVELS"
              :key="l"
              type="button"
              class="rounded-md border px-3 py-1.5 text-sm transition"
              :class="form.target_level === l ? 'border-indigo-500 bg-indigo-50 text-indigo-700' : 'border-slate-300 text-slate-600 hover:bg-slate-50'"
              @click="form.target_level = form.target_level === l ? null : l"
            >
              {{ l }}
            </button>
          </div>
          <p v-if="errors.target_level" class="mt-1 text-xs text-red-600">{{ errors.target_level }}</p>
        </div>
      </div>

      <div>
        <label class="mb-1 block text-sm text-slate-500">已掌握的技能</label>
        <TagInput v-model="form.target_skills" :max="20" placeholder="如 FastAPI，回车添加" />
        <p v-if="errors.target_skills" class="text-xs text-red-600">{{ errors.target_skills }}</p>
      </div>
      <div>
        <label class="mb-1 block text-sm text-slate-500">薄弱点</label>
        <TagInput v-model="form.weak_topics" :max="10" placeholder="如 并发编程，回车添加" />
        <p v-if="errors.weak_topics" class="text-xs text-red-600">{{ errors.weak_topics }}</p>
      </div>

      <!-- 注入预览：帮助理解第 12 课的“画像 → 模板变量” -->
      <details class="rounded-lg border border-dashed border-slate-300 bg-slate-50/60 px-4 py-3 text-xs">
        <summary class="cursor-pointer text-slate-500 select-none">预览：对话时注入提示词的变量</summary>
        <dl class="mt-2 grid grid-cols-[9rem_1fr] gap-y-1 font-mono">
          <template v-for="[k, v] in preview" :key="k">
            <dt class="text-slate-400">{{ '{' + k + '}' }}</dt>
            <dd :class="v === EMPTY ? 'text-slate-400' : 'text-slate-700'">{{ v }}</dd>
          </template>
        </dl>
        <p class="mt-2 text-slate-400">后端还会清洗：去掉换行和控制字符、把花括号换成全角、单个值最多 200 字。</p>
      </details>

      <div class="flex justify-end gap-2">
        <button type="button" class="btn-ghost" :disabled="!dirty || saving" @click="fill(JSON.parse(saved))">撤销修改</button>
        <button type="submit" class="btn-primary" :disabled="saving || (!dirty && exists)">
          {{ saving ? '保存中…' : '保存画像' }}
        </button>
      </div>
    </form>
  </div>
</template>
