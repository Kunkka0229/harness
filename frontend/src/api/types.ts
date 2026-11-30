/** 与后端 app/schemas 一一对应的类型。 */

/** 成功响应外壳：{"code": 0, "message": "ok", "data": ...} */
export interface ApiResponse<T> {
  code: number
  message: string
  data: T
}

/** 失败响应体（exception_handlers 统一格式）。 */
export interface ApiErrorBody {
  code: number
  error: string
  message: string
  request_id: string
  details?: unknown
}

/** 422 时 details 里的单个字段错误。 */
export interface FieldError {
  field: string
  message: string
  type: string
}

export interface PageResult<T> {
  items: T[]
  total: number
  page: number
  page_size: number
}

// ---------- auth / user ----------
export interface TokenPair {
  access_token: string
  refresh_token: string
  token_type: string
  expires_in: number
}

export interface User {
  id: number
  username: string
  nickname: string | null
  is_active: boolean
  created_at: string
  avatar_url: string | null
}

export interface RegisterBody {
  username: string
  password: string
  nickname?: string | null
}

/** 求职画像（第 12 课）：PUT 整体覆盖；对话时注入系统提示词 */
export interface Profile {
  target_job: string | null
  years_experience: string | null
  target_level: string | null
  target_skills: string[] // 最多 20 个，每个 1~32 字
  weak_topics: string[] // 最多 10 个，每个 1~32 字
}

// ---------- session / message ----------
export type SessionMode = 'study' | 'interview' | 'note'

export interface Session {
  id: number
  mode: SessionMode
  title: string
  created_at: string
  updated_at: string
}

/** 与后端 MessageStatus 对应：0 完成 / 1 生成中 / 2 失败 */
export const MessageStatus = { DONE: 0, STREAMING: 1, FAILED: 2 } as const

/** 引用来源（第 14 课）：index 对应回答里的 [1]、[2] 编号 */
export interface Source {
  index: number
  file_name: string
  resource_id: number
  score: number // 相似度 0~1
}

/** 消息里保存的附件信息（第 14 课，后端 _load_attachments 生成） */
export interface Attachment {
  type: string // file / image / audio
  resource_id: number
  name: string
  parse_status: string
}

export interface MessageMeta {
  model?: string
  sources?: Source[] // 本轮检索命中的知识库来源（第 14 课）
  latency_ms?: number
  first_token_ms?: number | null // 首字耗时（第 10 课流式才有）
  usage?: { input_tokens?: number; output_tokens?: number; total_tokens?: number }
  error?: string
  [key: string]: unknown
}

export interface Message {
  id: number
  role: 'user' | 'assistant' | 'system'
  content: string
  attachments: Attachment[]
  status: number
  meta: MessageMeta
  created_at: string
}

export interface MessageCursorPage {
  items: Message[]
  has_more: boolean
  next_before_id: number | null
}

// ---------- prompt（第 11 课，管理员） ----------
/** /prompts/agents 返回的注册表：智能体名 → {scene, name} */
export type AgentRegistry = Record<string, { scene: string; name: string }>

export interface PromptTemplate {
  id: number
  agent_name: string | null // null = 该场景的公共模板
  scene: string
  version: number
  content: string
  variables: string[]
  description: string | null
  is_active: boolean
  created_at: string
}

export interface PromptCreateBody {
  agent_name: string | null
  scene: string
  content: string
  variables: string[]
  description: string | null
  activate: boolean
}

// ---------- file ----------
export type Purpose = 'general' | 'avatar'
export type Retention = 'temporary' | 'long' | 'permanent'
/** RAG 解析状态（第 13 课）：none 不需要解析（图片等）/ pending 排队 / processing 解析中 / done 完成 / failed 失败 */
export type ParseStatus = 'none' | 'pending' | 'processing' | 'done' | 'failed'
/** 文档分类（第 13 课）：上传时可指定，不指定由后端按关键词自动识别 */
export type DocCategory = 'resume' | 'study_material' | 'general'

export interface Resource {
  id: number
  kind: 'file' | 'image' | 'audio' | string
  file_name: string
  content_type: string
  size: number
  purpose: Purpose
  retention: Retention
  expire_at: string | null
  parse_status: ParseStatus | string // 兜底 string：后端将来加新状态时前端不至于类型报错
  doc_category: DocCategory | string | null // 图片、音频等不解析的文件为 null
  created_at: string
  url: string
}

/** 知识库检索结果（第 14 课 GET /knowledge/search，对应后端 HitOut） */
export interface KnowledgeHit {
  chunk_id: number
  resource_id: number
  file_name: string
  content: string
  score: number
}

// ---------- interview（第 15 课） ----------
/** 评估官对一次回答的打分（后端 schemas Evaluation） */
export interface Evaluation {
  score: number // 0~10
  feedback: string
  missing_points: string[]
  need_follow_up: boolean
  follow_up_question: string
}

/** 一轮问答记录：问题 + 回答 + 评分字段（原题和追问各算一轮） */
export interface QaRecord extends Evaluation {
  question: string
  answer: string
}

/** 面试报告（后端 schemas Report） */
export interface InterviewReport {
  overall_score: number // 0~100
  summary: string
  strengths: string[]
  weak_topics: string[] // 会合并进个人资料的薄弱点
  suggestions: string[]
}

export type InterviewStatus = 'ongoing' | 'finished'

/** 面试详情（后端 InterviewOut） */
export interface Interview {
  id: number
  session_id: number
  status: InterviewStatus | string
  num_questions: number
  current_question: string | null // 正在等待回答的问题，结束后为 null
  qa: QaRecord[]
  report: InterviewReport | null // 结束后才有
  created_at: string
}

/** 开始 / 回答后的一回合结果（后端 InterviewTurn） */
export interface InterviewTurn {
  interview: Interview
  last_evaluation: Evaluation | null // 第一轮还没回答，为 null
  next_question: string | null // null = 面试已结束
  is_follow_up: boolean
}

export interface UploadResult {
  file: Resource
  is_duplicate: boolean
}
