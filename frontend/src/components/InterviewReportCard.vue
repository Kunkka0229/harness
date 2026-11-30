<script setup lang="ts">
import { computed, ref } from 'vue'
import type { Interview } from '@/api/types'

/** 模拟面试报告（第 15 课）：面试结束后显示在聊天记录末尾。 */
const props = defineProps<{ interview: Interview }>()

const showDetail = ref(false)
const report = computed(() => props.interview.report)

// 分数配色：≥80 绿、≥60 靛蓝、其余琥珀
function tone(score: number, full: number) {
  const r = score / full
  return r >= 0.8 ? 'text-emerald-600' : r >= 0.6 ? 'text-indigo-600' : 'text-amber-600'
}
function bar(score: number, full: number) {
  const r = score / full
  return r >= 0.8 ? 'bg-emerald-500' : r >= 0.6 ? 'bg-indigo-500' : 'bg-amber-500'
}
</script>

<template>
  <div v-if="report" class="card space-y-4 p-5">
    <div class="flex items-center gap-4">
      <div class="text-center">
        <div class="text-4xl font-bold" :class="tone(report.overall_score, 100)">{{ report.overall_score }}</div>
        <div class="text-xs text-slate-400">综合得分 / 100</div>
      </div>
      <div class="min-w-0 flex-1">
        <h3 class="mb-1 font-semibold">模拟面试报告</h3>
        <p class="text-sm leading-relaxed text-slate-600">{{ report.summary }}</p>
      </div>
    </div>

    <div class="grid gap-4 sm:grid-cols-2">
      <div v-if="report.strengths.length">
        <div class="mb-1.5 text-xs font-medium text-emerald-600">表现好的方面</div>
        <ul class="space-y-1 text-sm text-slate-700">
          <li v-for="s in report.strengths" :key="s" class="flex gap-1.5"><span class="text-emerald-500">✓</span>{{ s }}</li>
        </ul>
      </div>
      <div v-if="report.weak_topics.length">
        <div class="mb-1.5 text-xs font-medium text-amber-600">需要加强</div>
        <div class="flex flex-wrap gap-1.5">
          <span v-for="t in report.weak_topics" :key="t" class="rounded-full bg-amber-50 px-2 py-0.5 text-xs text-amber-700">
            {{ t }}
          </span>
        </div>
        <!-- 后端 _merge_weak_topics 会把它们合并进画像，之后的学习和面试都会针对它们 -->
        <p class="mt-1.5 text-[11px] text-slate-400">
          已合并进
          <RouterLink :to="{ name: 'profile' }" class="text-indigo-500 hover:underline">个人资料</RouterLink>
          的薄弱点
        </p>
      </div>
    </div>

    <div v-if="report.suggestions.length">
      <div class="mb-1.5 text-xs font-medium text-slate-500">学习建议</div>
      <ol class="list-decimal space-y-1 pl-5 text-sm text-slate-700">
        <li v-for="s in report.suggestions" :key="s">{{ s }}</li>
      </ol>
    </div>

    <!-- 逐题得分：qa 里原题和追问各占一条 -->
    <div class="border-t border-slate-100 pt-3">
      <button class="text-xs text-slate-500 hover:text-slate-700" @click="showDetail = !showDetail">
        {{ showDetail ? '收起' : '展开' }}逐题得分（{{ interview.qa.length }} 轮）
      </button>
      <div v-if="showDetail" class="mt-2 space-y-3">
        <div v-for="(r, i) in interview.qa" :key="i" class="rounded-lg bg-slate-50 p-3 text-sm">
          <div class="mb-1 flex items-start gap-2">
            <span class="min-w-0 flex-1 font-medium text-slate-700">{{ r.question }}</span>
            <span class="shrink-0 font-mono text-xs" :class="tone(r.score, 10)">{{ r.score }}/10</span>
          </div>
          <div class="mb-1.5 h-1 rounded-full bg-slate-200">
            <div class="h-full rounded-full" :class="bar(r.score, 10)" :style="{ width: `${r.score * 10}%` }" />
          </div>
          <p class="text-xs whitespace-pre-wrap text-slate-500">答：{{ r.answer }}</p>
          <p class="mt-1 text-xs text-slate-600">点评：{{ r.feedback }}</p>
          <p v-if="r.missing_points.length" class="mt-1 text-xs text-amber-700">遗漏：{{ r.missing_points.join('、') }}</p>
        </div>
      </div>
    </div>
  </div>
</template>
