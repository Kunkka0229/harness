<script setup lang="ts">
import { computed, ref } from 'vue'

/**
 * 标签输入：回车 / 逗号添加，点 × 或空输入时 Backspace 删除最后一个。
 * 校验规则与后端 Tag 类型一致：去首尾空白、1~32 字、数量上限、不重复。
 */
const model = defineModel<string[]>({ required: true })
const props = withDefaults(defineProps<{ max: number; maxLength?: number; placeholder?: string }>(), {
  maxLength: 32,
  placeholder: '输入后回车添加',
})

const draft = ref('')
const hint = ref('')
const full = computed(() => model.value.length >= props.max)

function add() {
  // 一次粘贴多个时按逗号 / 顿号拆开
  const parts = draft.value.split(/[,，、]/).map((s) => s.trim()).filter(Boolean)
  hint.value = ''
  for (const p of parts) {
    if (model.value.length >= props.max) {
      hint.value = `最多 ${props.max} 个`
      break
    }
    if (p.length > props.maxLength) {
      hint.value = `「${p.slice(0, 8)}…」超过 ${props.maxLength} 字，未添加`
      continue
    }
    if (!model.value.includes(p)) model.value = [...model.value, p]
  }
  draft.value = ''
}

function remove(i: number) {
  model.value = model.value.filter((_, idx) => idx !== i)
  hint.value = ''
}

function onKeydown(e: KeyboardEvent) {
  if (e.isComposing) return // 中文输入法组字时的回车不算
  if (e.key === 'Enter' || e.key === ',' || e.key === '，') {
    e.preventDefault()
    add()
  } else if (e.key === 'Backspace' && !draft.value && model.value.length) {
    remove(model.value.length - 1)
  }
}
</script>

<template>
  <div>
    <div
      class="flex min-h-[42px] flex-wrap items-center gap-1.5 rounded-md border border-slate-300 bg-white px-2 py-1.5 focus-within:border-indigo-500 focus-within:ring-2 focus-within:ring-indigo-100"
    >
      <span
        v-for="(t, i) in model"
        :key="t"
        class="inline-flex items-center gap-1 rounded-md bg-indigo-50 py-0.5 pr-1 pl-2 text-sm text-indigo-700"
      >
        {{ t }}
        <button type="button" class="rounded px-1 text-indigo-400 hover:bg-indigo-100 hover:text-indigo-700" :title="`删除 ${t}`" @click="remove(i)">
          ×
        </button>
      </span>
      <input
        v-model="draft"
        class="min-w-[8rem] flex-1 border-0 bg-transparent px-1 py-0.5 text-sm outline-none"
        :placeholder="full ? '' : placeholder"
        :disabled="full"
        :maxlength="200"
        @keydown="onKeydown"
        @blur="draft.trim() && add()"
      />
    </div>
    <div class="mt-1 flex justify-between text-xs">
      <span class="text-amber-600">{{ hint }}</span>
      <span class="text-slate-400">{{ model.length }}/{{ max }}</span>
    </div>
  </div>
</template>
