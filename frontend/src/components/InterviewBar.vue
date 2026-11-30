<script setup lang="ts">
import { computed, ref } from 'vue'
import type { Evaluation, Interview } from '@/api/types'

/**
 * 模拟面试状态栏（第 15 课），显示在面试会话的输入框上方：
 * - 没有进行中的面试：选题数 → 开始
 * - 进行中：进度、是否追问、上一轮得分
 */
const props = defineProps<{
  interview: Interview | null
  lastEvaluation: Evaluation | null
  isFollowUp: boolean
  busy: boolean // 正在等大模型（出题 / 评估）
}>()
const emit = defineEmits<{ start: [numQuestions: number] }>()

const num = ref(3) // 与后端 InterviewStart.num_questions 默认值一致，范围 1~10
const ongoing = computed(() => props.interview?.status === 'ongoing')
const finished = computed(() => props.interview?.status === 'finished')
</script>

<template>
  <div class="flex flex-wrap items-center gap-2 rounded-lg border border-violet-200 bg-violet-50 px-3 py-2 text-xs text-violet-800">
    <template v-if="ongoing && interview">
      <span class="font-medium">🎤 模拟面试进行中</span>
      <span class="text-violet-500">已答 {{ interview.qa.length }} 轮 · 共 {{ interview.num_questions }} 题</span>
      <span v-if="isFollowUp" class="rounded-full bg-amber-100 px-2 py-0.5 text-amber-700" title="上一轮回答不够完整，面试官在追问">
        追问中
      </span>
      <span
        v-if="lastEvaluation"
        class="ml-auto rounded-full bg-white px-2 py-0.5 font-mono"
        :title="lastEvaluation.missing_points.length ? `遗漏：${lastEvaluation.missing_points.join('、')}` : ''"
      >
        上一轮 {{ lastEvaluation.score }}/10
      </span>
    </template>
    <template v-else>
      <span class="font-medium">🎤 模拟面试</span>
      <span class="text-violet-500">
        {{ finished ? `上一场 ${interview?.report?.overall_score ?? '-'} 分，报告在聊天记录末尾` : '按你的画像和简历出题，逐题点评，最后生成报告' }}
      </span>
      <label class="ml-auto flex items-center gap-1">
        题数
        <select v-model.number="num" class="rounded border border-violet-200 bg-white px-1 py-0.5" :disabled="busy">
          <option v-for="n in 10" :key="n" :value="n">{{ n }}</option>
        </select>
      </label>
      <button
        class="rounded-md bg-violet-600 px-3 py-1 font-medium whitespace-nowrap text-white hover:bg-violet-700 disabled:opacity-50"
        :disabled="busy"
        @click="emit('start', num)"
      >
        {{ busy ? '出题中…' : finished ? '再来一场' : '开始面试' }}
      </button>
    </template>
  </div>
</template>
