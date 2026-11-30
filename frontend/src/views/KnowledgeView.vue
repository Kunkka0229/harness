<script setup lang="ts">
import { ref } from 'vue'
import { knowledgeApi } from '@/api'
import type { KnowledgeHit } from '@/api/types'
import { useToastStore } from '@/stores/toast'
import { openFile } from '@/utils/files'

/**
 * 知识库检索（第 14 课）：直接调 GET /knowledge/search，看“问这句话能检索到什么”。
 * 这个接口不做阈值过滤（min_score=0），能看到每条的真实分数，方便理解和调参。
 */
const MIN_SCORE = 0.35 // 与后端 retriever.MIN_SCORE 一致：对话时低于它的片段会被丢掉

const toast = useToastStore()
const q = ref('')
const topK = ref(5)
const loading = ref(false)
const hits = ref<KnowledgeHit[] | null>(null) // null = 还没搜过
const lastQuery = ref('')
const expanded = ref(new Set<number>()) // 展开全文的切片

async function search() {
  const query = q.value.trim()
  if (!query || loading.value) return
  loading.value = true
  try {
    hits.value = await knowledgeApi.search(query, topK.value)
    lastQuery.value = query
    expanded.value = new Set()
  } catch (e) {
    toast.error(e)
  } finally {
    loading.value = false
  }
}

function toggle(id: number) {
  const s = new Set(expanded.value)
  if (s.has(id)) s.delete(id)
  else s.add(id)
  expanded.value = s
}

async function open(resourceId: number) {
  try {
    await openFile(resourceId)
  } catch (e) {
    toast.error(e)
  }
}

const pct = (s: number) => `${(s * 100).toFixed(1)}%`
</script>

<template>
  <div class="h-full overflow-y-auto">
    <div class="mx-auto max-w-3xl space-y-4 p-6">
      <div class="card space-y-3 p-5">
        <h2 class="font-semibold">检索我的知识库</h2>
        <form class="flex gap-2" @submit.prevent="search">
          <input v-model="q" class="input" maxlength="500" placeholder="输入一个问题，如：我做过哪些和 Redis 有关的项目？" />
          <select v-model.number="topK" class="input w-24 shrink-0" title="最多返回几条">
            <option v-for="n in [3, 5, 10, 20]" :key="n" :value="n">前 {{ n }}</option>
          </select>
          <button type="submit" class="btn-primary shrink-0" :disabled="loading || !q.trim()">
            {{ loading ? '检索中…' : '检索' }}
          </button>
        </form>
        <p class="text-xs leading-relaxed text-slate-400">
          流程：问题 → Embedding 向量 → 和你所有切片比余弦相似度 → 取最相近的前 N 条。<br />
          这里显示全部结果；对话时相似度低于 {{ MIN_SCORE * 100 }}% 的会被丢弃，不会给模型看。
        </p>
      </div>

      <template v-if="hits">
        <div v-if="!hits.length" class="card py-12 text-center text-sm text-slate-400">
          没有检索到内容。先到「文件」页上传文档，等状态变成「已入库」再来试。
        </div>
        <div v-else class="space-y-3">
          <div class="px-1 text-xs text-slate-400">「{{ lastQuery }}」的检索结果（按相似度从高到低）</div>
          <div
            v-for="(h, i) in hits"
            :key="h.chunk_id"
            class="card p-4"
            :class="h.score < MIN_SCORE ? 'opacity-60' : ''"
          >
            <div class="mb-2 flex items-center gap-2 text-xs">
              <span class="font-medium text-slate-400">#{{ i + 1 }}</span>
              <button class="min-w-0 truncate text-indigo-600 hover:underline" :title="`打开 ${h.file_name}`" @click="open(h.resource_id)">
                {{ h.file_name }}
              </button>
              <span class="text-slate-300">切片 {{ h.chunk_id }}</span>
              <span
                v-if="h.score < MIN_SCORE"
                class="ml-auto shrink-0 rounded-full bg-slate-100 px-2 py-0.5 text-slate-500"
                title="低于阈值：对话时不会用到这条"
              >
                低于阈值
              </span>
              <span :class="h.score < MIN_SCORE ? '' : 'ml-auto'" class="shrink-0 font-mono text-slate-600">{{ pct(h.score) }}</span>
            </div>
            <!-- 相似度条：竖线标出阈值位置 -->
            <div class="relative mb-3 h-1.5 rounded-full bg-slate-100">
              <div
                class="h-full rounded-full"
                :class="h.score >= MIN_SCORE ? 'bg-indigo-500' : 'bg-slate-300'"
                :style="{ width: `${Math.max(0, Math.min(1, h.score)) * 100}%` }"
              />
              <div class="absolute -top-0.5 h-2.5 w-px bg-amber-500" :style="{ left: `${MIN_SCORE * 100}%` }" :title="`阈值 ${MIN_SCORE}`" />
            </div>
            <p
              class="text-sm whitespace-pre-wrap text-slate-700"
              :class="expanded.has(h.chunk_id) ? '' : 'line-clamp-4'"
            >{{ h.content }}</p>
            <button v-if="h.content.length > 150" class="mt-1 text-xs text-slate-400 hover:text-slate-600" @click="toggle(h.chunk_id)">
              {{ expanded.has(h.chunk_id) ? '收起' : '展开全文' }}
            </button>
          </div>
        </div>
      </template>
    </div>
  </div>
</template>
