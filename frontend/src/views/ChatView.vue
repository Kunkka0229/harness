<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { fileApi, interviewApi, sessionApi } from '@/api'
import { ApiError } from '@/api/http'
import { MessageStatus, type Attachment, type Evaluation, type Interview, type InterviewTurn, type Message, type Resource } from '@/api/types'
import AttachmentBar from '@/components/AttachmentBar.vue'
import InterviewBar from '@/components/InterviewBar.vue'
import InterviewReportCard from '@/components/InterviewReportCard.vue'
import SessionSidebar from '@/components/SessionSidebar.vue'
import { useToastStore } from '@/stores/toast'
import { isParsing, openFile } from '@/utils/files'
import { formatTime, renderAnswer } from '@/utils/format'

/**
 * 前端本地消息。_local：
 * - pending   已发出请求，还没收到第一个字（显示“思考中…”）
 * - streaming 正在逐字接收
 * - error     请求失败（_error 存原因）
 */
type UiMessage = Message & { _local?: 'pending' | 'streaming' | 'error'; _error?: string; _pendingText?: string }

const route = useRoute()
const toast = useToastStore()
const sidebar = ref<InstanceType<typeof SessionSidebar> | null>(null)

const sessionId = computed(() => {
  const n = Number(route.params.sessionId)
  return Number.isInteger(n) && n > 0 ? n : null
})

const messages = ref<UiMessage[]>([])
const hasMore = ref(false)
const nextBeforeId = ref<number | null>(null)
const loading = ref(false)
const loadingOlder = ref(false)
const sending = ref(false)
const input = ref('')
const scroller = ref<HTMLElement | null>(null)

// 第 14 课：本轮附带的文档。选了附件，后端就只在这些文件里检索
const attachments = ref<Resource[]>([])
// 附件还在解析时不能发：切片还没入库，检索不到内容，回答会“没看过这份资料”
const attachmentsParsing = computed(() => attachments.value.some(isParsing))

// ---- 第 15 课：模拟面试 ----
const interview = ref<Interview | null>(null) // 本会话最近一场面试
const lastEvaluation = ref<Evaluation | null>(null) // 上一轮回答的评分（刷新页面后从 qa 末尾取）
const isFollowUp = ref(false) // 当前问题是不是追问
const interviewBusy = ref(false) // 正在等大模型出题 / 评估
// 面试会话：左侧选的是“面试”标签，或者聊天记录里已经有面试消息（直接打开链接时标签可能不对）
const isInterviewSession = computed(
  () => sidebar.value?.mode === 'interview' || messages.value.some((m) => m.meta.interview_id),
)
// 进行中时，输入框发的是“回答”，走面试接口而不是普通对话
const answering = computed(() => interview.value?.status === 'ongoing')
const maxLen = computed(() => (answering.value ? 5000 : 8000)) // 与后端 InterviewAnswer / 对话接口的 max_length 一致

// 流式开关：关掉走第 09 课的非流式接口，方便对比
const STREAM_KEY = 'harness.chat_stream'
const useStream = ref(readBool(STREAM_KEY, true))
watch(useStream, (v) => writeBool(STREAM_KEY, v))

let abortCtrl: AbortController | null = null // 当前流式请求的“停止”句柄
let stickToBottom = true // 用户停留在底部时才自动跟随滚动，往上翻看历史时不打扰
let autoCreating = false
let localSeq = 0
const localId = () => -++localSeq // 本地临时 id 用负数，不会和后端 id 冲突

function readBool(key: string, fallback: boolean): boolean {
  try {
    const v = localStorage.getItem(key)
    return v === null ? fallback : v === '1'
  } catch {
    return fallback
  }
}
function writeBool(key: string, v: boolean) {
  try {
    localStorage.setItem(key, v ? '1' : '0')
  } catch {
    /* ignore */
  }
}

function scrollToBottom(force = false) {
  if (!force && !stickToBottom) return
  nextTick(() => scroller.value && (scroller.value.scrollTop = scroller.value.scrollHeight))
}

async function loadLatest(id: number) {
  loading.value = true
  messages.value = []
  try {
    const res = await sessionApi.messages(id)
    if (sessionId.value !== id) return // 加载期间切了会话，丢弃旧结果
    messages.value = res.items
    hasMore.value = res.has_more
    nextBeforeId.value = res.next_before_id
    syncInterview(id, res.items)
    // 先关掉“加载中…”再滚：模板在 loading 时不读 messages，赋值不会触发重渲染，
    // 若此时就排 nextTick，回调会在 loading=false 引起的重渲染之前执行，滚的还是占位符
    loading.value = false
    scrollToBottom(true)
  } catch (e) {
    toast.error(e)
  } finally {
    loading.value = false
  }
}

/** 向上翻页：用最早一条的 id 作游标；插入后保持视口位置不跳动。 */
async function loadOlder() {
  const id = sessionId.value
  if (!id || !hasMore.value || loadingOlder.value || !nextBeforeId.value) return
  loadingOlder.value = true
  const el = scroller.value
  const prevHeight = el?.scrollHeight ?? 0
  try {
    const res = await sessionApi.messages(id, nextBeforeId.value)
    if (sessionId.value !== id) return
    messages.value = [...res.items, ...messages.value]
    hasMore.value = res.has_more
    nextBeforeId.value = res.next_before_id
    await nextTick()
    if (el) el.scrollTop += el.scrollHeight - prevHeight
  } catch (e) {
    toast.error(e)
  } finally {
    loadingOlder.value = false
  }
}

function onScroll() {
  const el = scroller.value
  if (!el) return
  stickToBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 80
  if (el.scrollTop < 60) loadOlder()
}

watch(
  sessionId,
  (id) => {
    // 发送时自动新建的会话：本来就是空的，跳过加载，否则会和即将插入的乐观消息打架
    if (autoCreating) {
      hasMore.value = false
      nextBeforeId.value = null
      return
    }
    abortCtrl?.abort() // 切走时停掉正在生成的回复（后端会保存已生成的部分）
    input.value = ''
    interview.value = null
    lastEvaluation.value = null
    isFollowUp.value = false
    if (id) loadLatest(id)
    else messages.value = []
  },
  { immediate: true },
)

async function send() {
  const content = input.value.trim()
  if (!content || sending.value || attachmentsParsing.value) return
  if (answering.value) return answerInterview(content) // 面试进行中：这句话是对当前问题的回答

  sending.value = true

  // 还没选会话：先按当前模式自动建一个（autoCreating 让路由 watch 跳过这次加载）
  let id = sessionId.value
  if (!id) {
    autoCreating = true
    const s = await sidebar.value?.createSession().finally(() => (autoCreating = false))
    if (!s) {
      sending.value = false
      return
    }
    id = s.id
    messages.value = []
  }

  input.value = ''
  const attachmentIds = attachments.value.map((f) => f.id)
  // 乐观显示的附件信息，格式与后端存进消息里的一致
  const sentAttachments: Attachment[] = attachments.value.map((f) => ({
    type: f.kind, resource_id: f.id, name: f.file_name, parse_status: f.parse_status,
  }))
  attachments.value = [] // 附件只对这一轮生效，发出后清空
  const now = new Date().toISOString()
  const userMsg: UiMessage = {
    id: localId(), role: 'user', content, attachments: sentAttachments, status: MessageStatus.DONE, meta: {}, created_at: now,
  }
  const aiMsg: UiMessage = {
    id: localId(), role: 'assistant', content: '', attachments: [], status: MessageStatus.STREAMING, meta: {},
    created_at: now, _local: 'pending',
  }
  messages.value.push(userMsg, aiMsg)
  // 必须从响应式数组里取回来再改，直接改 aiMsg 原对象不会触发视图更新
  const user = messages.value[messages.value.length - 2]!
  const ai = messages.value[messages.value.length - 1]!
  scrollToBottom(true)

  try {
    if (useStream.value) await sendStream(id, content, user, ai, attachmentIds)
    else await sendOnce(id, content, ai, attachmentIds)
  } catch (e) {
    if (e instanceof DOMException && e.name === 'AbortError') {
      // 用户点了停止：后端会把已生成的部分存为完成；什么都没生成则存为失败
      if (ai.content) {
        ai._local = undefined
        ai.status = MessageStatus.DONE
        ai.meta = { ...ai.meta, error: 'CLIENT_DISCONNECTED' }
      } else markFailed(ai, '已停止生成')
    } else {
      markFailed(ai, e instanceof ApiError ? `${e.message}（${e.error}）` : String(e))
      toast.error(e)
    }
  } finally {
    abortCtrl = null
    sending.value = false
    sidebar.value?.refresh() // 第一句话会成为标题，会话也会排到最前
  }
}

function markFailed(m: UiMessage, reason: string) {
  m._local = 'error'
  m.status = MessageStatus.FAILED
  m._error = reason
}

/** 第 09 课：非流式，一次拿到完整回复。 */
async function sendOnce(id: number, content: string, ai: UiMessage, attachmentIds: number[]) {
  const reply = await sessionApi.chat(id, content, attachmentIds) // reply.meta.sources 里带引用来源
  if (sessionId.value !== id) return
  Object.assign(ai, reply, { _local: undefined })
  scrollToBottom()
}

/** 第 10 课：SSE 流式，按事件逐步更新同一个气泡。 */
async function sendStream(id: number, content: string, user: UiMessage, ai: UiMessage, attachmentIds: number[]) {
  abortCtrl = new AbortController()
  await sessionApi.chatStream(
    id,
    content,
    (e) => {
      switch (e.event) {
        case 'start': // 换成后端的真实 id：后续翻页、去重都靠它
          user.id = e.data.user_message_id
          ai.id = e.data.message_id
          // 第 14 课：检索在推流前就完成了，来源先到，正文里的 [1] 一出现就能渲染成引用
          ai.meta = { ...ai.meta, sources: e.data.sources ?? [] }
          break
        case 'delta':
          ai._local = 'streaming'
          ai.content += e.data.text
          scrollToBottom()
          break
        case 'done':
          ai._local = undefined
          ai.status = MessageStatus.DONE
          ai.meta = { ...ai.meta, usage: e.data.usage, first_token_ms: e.data.first_token_ms }
          break
        case 'error': // 推流开始后的错误：HTTP 已是 200，只能靠这个事件得知
          markFailed(ai, `${e.data.message}（${e.data.error}）`)
          toast.error(new Error(e.data.message))
          break
      }
    },
    abortCtrl.signal,
    attachmentIds,
  )
  // 流正常结束却没收到 done/error（如网络中断），兜底标成失败，避免一直显示“生成中”
  if (ai._local === 'pending' || ai._local === 'streaming') markFailed(ai, '连接意外中断')
}

// ==================== 第 15 课：模拟面试 ====================

/** 从聊天记录里找出本会话最近一场面试（后端写消息时带 meta.interview_id），再拉详情。 */
async function syncInterview(id: number, items: Message[]) {
  const iid = [...items].reverse().find((m) => typeof m.meta.interview_id === 'number')?.meta.interview_id as number | undefined
  if (!iid) return
  try {
    const iv = await interviewApi.get(iid)
    if (sessionId.value !== id) return
    interview.value = iv
    const last = iv.status === 'ongoing' ? (iv.qa.at(-1) ?? null) : null
    lastEvaluation.value = last
    // 刷新后没有 is_follow_up：上一轮要求追问、且当前问题就是那道追问题，说明正在追问
    isFollowUp.value = !!last?.need_follow_up && iv.current_question === last.follow_up_question
    scrollToBottom() // 报告卡片在消息末尾，加载出来后跟到底部
  } catch (e) {
    toast.error(e)
  }
}

/** 静默刷新最新一页消息：面试的问答由后端写进聊天记录，以库里为准（不显示“加载中…”）。 */
async function reloadMessages(id: number) {
  const res = await sessionApi.messages(id)
  if (sessionId.value !== id) return
  messages.value = res.items
  hasMore.value = res.has_more
  nextBeforeId.value = res.next_before_id
  scrollToBottom(true)
}

function applyTurn(turn: InterviewTurn) {
  interview.value = turn.interview
  lastEvaluation.value = turn.last_evaluation
  isFollowUp.value = turn.is_follow_up
}

/** 乐观插入一条“等待中”的助手气泡，返回响应式数组里的那一项（直接改原对象不会触发更新）。 */
function pushPending(text: string): UiMessage {
  messages.value.push({
    id: localId(), role: 'assistant', content: '', attachments: [], status: MessageStatus.STREAMING, meta: {},
    created_at: new Date().toISOString(), _local: 'pending', _pendingText: text,
  })
  scrollToBottom(true)
  return messages.value[messages.value.length - 1]!
}

async function startInterview(numQuestions: number) {
  if (interviewBusy.value || sending.value) return
  interviewBusy.value = true
  sending.value = true
  try {
    // 还没选会话：先建一个（左侧在“面试”标签下才会显示面试栏，所以建出来就是面试会话）
    let id = sessionId.value
    if (!id) {
      autoCreating = true
      const s = await sidebar.value?.createSession().finally(() => (autoCreating = false))
      if (!s) return
      id = s.id
      messages.value = []
    }
    const ai = pushPending('面试官正在根据你的画像和简历出题…')
    try {
      const turn = await interviewApi.start(id, numQuestions)
      if (sessionId.value !== id) return
      applyTurn(turn)
      await reloadMessages(id)
    } catch (e) {
      markFailed(ai, e instanceof ApiError ? `${e.message}（${e.error}）` : String(e))
      toast.error(e)
    }
  } finally {
    interviewBusy.value = false
    sending.value = false
    sidebar.value?.refresh()
  }
}

async function answerInterview(content: string) {
  const id = sessionId.value
  const iv = interview.value
  if (!id || !iv) return
  interviewBusy.value = true
  sending.value = true
  input.value = ''
  messages.value.push({
    id: localId(), role: 'user', content, attachments: [], status: MessageStatus.DONE, meta: {}, created_at: new Date().toISOString(),
  })
  const ai = pushPending('面试官正在评估你的回答…')
  try {
    const turn = await interviewApi.answer(iv.id, content)
    if (sessionId.value !== id) return
    applyTurn(turn)
    await reloadMessages(id)
    if (turn.interview.status === 'finished') toast.success(`面试结束，综合得分 ${turn.interview.report?.overall_score ?? '-'}`)
  } catch (e) {
    // 已经结束（比如另一个标签页答完了）：同步最新状态，输入框恢复成普通对话
    if (e instanceof ApiError && e.error === 'INTERVIEW_FINISHED') {
      interview.value = await interviewApi.get(iv.id).catch(() => iv)
    }
    markFailed(ai, e instanceof ApiError ? `${e.message}（${e.error}）` : String(e))
    toast.error(e)
  } finally {
    interviewBusy.value = false
    sending.value = false
  }
}

function stop() {
  abortCtrl?.abort()
}

onBeforeUnmount(() => abortCtrl?.abort())

function onKeydown(e: KeyboardEvent) {
  // Enter 发送，Shift+Enter 换行；输入法组字中（isComposing）不触发
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault()
    send()
  }
}

/** 点击回答里的引用上标 [n]：事件委托，v-html 渲染出来的元素没法直接绑 @click */
function onAnswerClick(e: MouseEvent) {
  const sup = (e.target as HTMLElement).closest<HTMLElement>('sup.cite')
  const rid = Number(sup?.dataset.resource)
  if (rid) openSource(rid)
}

async function openSource(resourceId: number) {
  try {
    await openFile(resourceId)
  } catch (e) {
    toast.error(e) // 文件被删除 / 过期清理后会 404
  }
}

const pct = (score: number) => `${Math.round(score * 100)}%`

function retry(m: UiMessage) {
  // 把失败那轮的用户输入放回输入框，让用户确认后重发
  const idx = messages.value.indexOf(m)
  const prevUser = messages.value.slice(0, idx).reverse().find((x) => x.role === 'user')
  if (!prevUser) return
  input.value = prevUser.content
  // 附件也恢复回来（重新拉详情：附件栏需要完整的文件信息和最新解析状态）
  if (prevUser.attachments?.length) {
    Promise.allSettled(prevUser.attachments.map((a) => fileApi.get(a.resource_id))).then((rs) => {
      attachments.value = rs.flatMap((r) => (r.status === 'fulfilled' ? [r.value] : []))
    })
  }
}
</script>

<template>
  <div class="flex h-full">
    <SessionSidebar ref="sidebar" :active-id="sessionId" />

    <section class="flex min-w-0 flex-1 flex-col">
      <div ref="scroller" class="flex-1 overflow-y-auto" @scroll="onScroll">
        <div class="mx-auto max-w-3xl space-y-4 px-4 py-6">
          <div v-if="!sessionId" class="py-24 text-center text-slate-400">
            <p class="text-lg">选择左侧会话，或直接输入开始新对话</p>
          </div>
          <div v-else-if="loading" class="py-24 text-center text-sm text-slate-400">加载中…</div>
          <template v-else>
            <div v-if="hasMore" class="text-center">
              <button class="btn-ghost text-xs" :disabled="loadingOlder" @click="loadOlder">
                {{ loadingOlder ? '加载中…' : '加载更早的消息' }}
              </button>
            </div>
            <div v-else-if="messages.length" class="text-center text-xs text-slate-300">— 没有更早的消息了 —</div>
            <div v-if="!messages.length" class="py-24 text-center text-slate-400">新会话，发一句话试试</div>

            <div
              v-for="m in messages"
              :key="m.id"
              class="flex"
              :class="m.role === 'user' ? 'justify-end' : 'justify-start'"
            >
              <div class="max-w-[85%]">
                <div
                  class="rounded-2xl px-4 py-2.5"
                  :class="
                    m.role === 'user'
                      ? 'rounded-br-sm bg-indigo-600 text-white'
                      : m.status === MessageStatus.FAILED
                        ? 'rounded-bl-sm border border-red-200 bg-red-50 text-red-700'
                        : 'rounded-bl-sm border border-slate-200 bg-white'
                  "
                >
                  <template v-if="m.role === 'user'">
                    <!-- 第 14 课：这一轮带的附件 -->
                    <div v-if="m.attachments?.length" class="mb-1.5 flex flex-wrap gap-1">
                      <button
                        v-for="a in m.attachments"
                        :key="a.resource_id"
                        class="max-w-48 truncate rounded bg-white/15 px-1.5 py-0.5 text-xs hover:bg-white/25"
                        :title="`打开 ${a.name}`"
                        @click="openSource(a.resource_id)"
                      >
                        📎 {{ a.name }}
                      </button>
                    </div>
                    <p class="text-sm whitespace-pre-wrap">{{ m.content }}</p>
                  </template>
                  <div v-else-if="m._local === 'pending'" class="flex items-center gap-1 py-1 text-sm text-slate-400">
                    <span class="animate-pulse">{{ m._pendingText || '思考中' }}</span><span class="animate-bounce">…</span>
                  </div>
                  <div v-else-if="m.status === MessageStatus.FAILED" class="text-sm">
                    生成失败：{{ m._error || m.meta.error || '未知错误' }}
                    <button class="ml-2 underline" @click="retry(m)">重新编辑</button>
                  </div>
                  <!-- 正在逐字接收：边收边渲染 Markdown，末尾加闪烁光标 -->
                  <div
                    v-else-if="m._local === 'streaming'"
                    class="markdown streaming"
                    @click="onAnswerClick"
                    v-html="renderAnswer(m.content, m.meta.sources)"
                  />
                  <!-- 库里残留的“生成中”消息（如后端进程中途被杀），不是当前这次请求 -->
                  <div v-else-if="m.status === MessageStatus.STREAMING" class="text-sm text-slate-400">
                    （生成未完成）{{ m.content }}
                  </div>
                  <div v-else class="markdown" @click="onAnswerClick" v-html="renderAnswer(m.content, m.meta.sources)" />
                </div>
                <!-- 第 14 课：参考资料（本轮检索命中的知识库片段来源） -->
                <div
                  v-if="m.role === 'assistant' && m.meta.sources?.length && m.status !== MessageStatus.FAILED"
                  class="mt-1.5 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs"
                >
                  <div class="mb-1 text-slate-400">参考资料</div>
                  <button
                    v-for="s in m.meta.sources"
                    :key="s.index"
                    class="flex w-full items-center gap-2 rounded px-1 py-0.5 text-left hover:bg-white"
                    :title="`打开 ${s.file_name}`"
                    @click="openSource(s.resource_id)"
                  >
                    <span class="shrink-0 font-medium text-indigo-600">[{{ s.index }}]</span>
                    <span class="min-w-0 flex-1 truncate text-slate-600">{{ s.file_name }}</span>
                    <span class="shrink-0 text-slate-400" title="相似度">{{ pct(s.score) }}</span>
                  </button>
                </div>
                <div class="mt-1 flex gap-2 px-1 text-[11px] text-slate-400" :class="m.role === 'user' ? 'justify-end' : ''">
                  <span v-if="m.meta.interview_id" class="text-violet-500">模拟面试</span>
                  <span>{{ formatTime(m.created_at) }}</span>
                  <template v-if="m.role === 'assistant' && m.status === MessageStatus.DONE && !m._local">
                    <span v-if="m.meta.error === 'CLIENT_DISCONNECTED'" class="text-amber-500">已停止</span>
                    <span v-if="m.meta.model">{{ m.meta.model }}</span>
                    <span v-if="typeof m.meta.first_token_ms === 'number'">首字 {{ (m.meta.first_token_ms / 1000).toFixed(2) }}s</span>
                    <span v-if="m.meta.latency_ms">总耗时 {{ (m.meta.latency_ms / 1000).toFixed(1) }}s</span>
                    <span v-if="m.meta.usage?.total_tokens">{{ m.meta.usage.total_tokens }} tokens</span>
                  </template>
                </div>
              </div>
            </div>

            <!-- 第 15 课：面试结束后的报告 -->
            <InterviewReportCard v-if="interview?.status === 'finished'" :interview="interview" />
          </template>
        </div>
      </div>

      <div class="border-t border-slate-200 bg-white p-3">
        <!-- 第 15 课：面试会话的状态栏（左侧在“面试”标签下，没选会话时也显示，点开始会自动建会话） -->
        <div v-if="isInterviewSession" class="mx-auto mb-2 max-w-3xl">
          <InterviewBar
            :interview="interview"
            :last-evaluation="lastEvaluation"
            :is-follow-up="isFollowUp"
            :busy="interviewBusy || (sending && !answering)"
            @start="startInterview"
          />
        </div>
        <!-- 回答面试题时不带附件：面试接口不接收附件 -->
        <div v-if="!answering" class="mx-auto mb-2 max-w-3xl">
          <AttachmentBar v-model="attachments" :disabled="sending" />
        </div>
        <div class="mx-auto flex max-w-3xl items-end gap-2">
          <textarea
            v-model="input"
            rows="2"
            :maxlength="maxLen"
            class="input max-h-48 min-h-[44px] resize-y"
            :placeholder="answering ? '输入你的回答，Enter 提交，Shift+Enter 换行' : '输入消息，Enter 发送，Shift+Enter 换行'"
            :disabled="sending"
            @keydown="onKeydown"
          />
          <!-- 流式请求可以中途停止；非流式请求发出后只能等 -->
          <!-- shrink-0 + whitespace-nowrap：按钮不被输入框挤窄，文字不折成两行 -->
          <button
            v-if="sending && useStream && !interviewBusy"
            class="btn h-[44px] shrink-0 bg-slate-800 px-5 whitespace-nowrap text-white hover:bg-slate-700"
            @click="stop"
          >
            停止
          </button>
          <button
            v-else
            class="btn-primary h-[44px] shrink-0 px-5 whitespace-nowrap"
            :disabled="sending || !input.trim() || attachmentsParsing"
            :title="attachmentsParsing ? '附件解析完成后才能发送' : ''"
            @click="send"
          >
            {{ interviewBusy ? (answering ? '评估中' : '出题中') : sending ? '等待中' : attachmentsParsing ? '附件解析中' : answering ? '提交回答' : '发送' }}
          </button>
        </div>
        <div class="mx-auto mt-1 flex max-w-3xl items-center justify-between text-[11px] text-slate-400">
          <span v-if="answering">回答越具体，评估越准；含糊的回答会被追问</span>
          <label v-else class="flex cursor-pointer items-center gap-1.5 select-none">
            <input v-model="useStream" type="checkbox" class="accent-indigo-600" :disabled="sending" />
            流式输出（SSE，第 10 课）
            <span v-if="!useStream" class="text-slate-300">· 非流式：等完整生成后一次性显示</span>
          </label>
          <span>{{ input.length }}/{{ maxLen }}</span>
        </div>
      </div>
    </section>
  </div>
</template>
