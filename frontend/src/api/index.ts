/** 后端接口函数，按模块分组，一一对应 app/api/routes。 */
import { request } from './http'
import { postSSE, type ChatStreamEvent } from './sse'
import type {
  AgentRegistry,
  DocCategory,
  Interview,
  InterviewTurn,
  KnowledgeHit,
  PromptCreateBody,
  PromptTemplate,
  Message,
  MessageCursorPage,
  PageResult,
  Profile,
  Purpose,
  RegisterBody,
  Resource,
  Retention,
  Session,
  SessionMode,
  TokenPair,
  UploadResult,
  User,
} from './types'

export const authApi = {
  register: (body: RegisterBody) => request<User>({ method: 'POST', url: '/auth/register', data: body }),
  login: (username: string, password: string) =>
    request<TokenPair>({ method: 'POST', url: '/auth/login', data: { username, password } }),
  logout: (refreshToken: string | null) =>
    request<null>({ method: 'POST', url: '/auth/logout', data: { refresh_token: refreshToken } }),
}

export const userApi = {
  me: () => request<User>({ url: '/users/me' }),
  update: (body: { nickname: string | null }) => request<User>({ method: 'PATCH', url: '/users/me', data: body }),
  /** 未填写过时返回 null */
  getProfile: () => request<Profile | null>({ url: '/users/me/profile' }),
  saveProfile: (body: Profile) => request<Profile>({ method: 'PUT', url: '/users/me/profile', data: body }),
}

export const sessionApi = {
  list: (mode: SessionMode, page = 1, pageSize = 20) =>
    request<PageResult<Session>>({ url: '/sessions', params: { mode, page, page_size: pageSize } }),
  create: (mode: SessionMode, title?: string) =>
    request<Session>({ method: 'POST', url: '/sessions', data: title ? { mode, title } : { mode } }),
  rename: (id: number, title: string) => request<Session>({ method: 'PATCH', url: `/sessions/${id}`, data: { title } }),
  remove: (id: number) => request<null>({ method: 'DELETE', url: `/sessions/${id}` }),
  messages: (id: number, beforeId?: number | null, limit = 30) =>
    request<MessageCursorPage>({
      url: `/sessions/${id}/messages`,
      params: { limit, ...(beforeId ? { before_id: beforeId } : {}) },
    }),
  chat: (id: number, content: string, attachmentIds: number[] = []) =>
    request<Message>({
      method: 'POST',
      url: `/sessions/${id}/chat`,
      data: { content, attachment_ids: attachmentIds },
    }),
  /** SSE 流式对话（第 10 课）：事件逐个回调；abort 后后端会把已生成的部分落库。 */
  chatStream: (
    id: number,
    content: string,
    onEvent: (e: ChatStreamEvent) => void,
    signal?: AbortSignal,
    attachmentIds: number[] = [], // 第 14 课：指定附件时只在这些文件里检索
  ) => postSSE(`/sessions/${id}/chat/stream`, { content, attachment_ids: attachmentIds }, onEvent, signal),
}

/** 知识库检索（第 14 课）：调试接口，不做阈值过滤，返回真实分数 */
export const knowledgeApi = {
  search: (q: string, topK = 5) => request<KnowledgeHit[]>({ url: '/knowledge/search', params: { q, top_k: topK } }),
}

/**
 * 模拟面试（第 15 课）：开始和回答都要等大模型（出题 / 评估 / 写报告），一次可能十几秒。
 * 问答也会被后端写进会话的聊天记录（meta.interview_id），所以聊天窗口刷新后能看到全过程。
 */
export const interviewApi = {
  start: (sessionId: number, numQuestions: number) =>
    request<InterviewTurn>({ method: 'POST', url: '/interviews', data: { session_id: sessionId, num_questions: numQuestions } }),
  answer: (id: number, answer: string) =>
    request<InterviewTurn>({ method: 'POST', url: `/interviews/${id}/answer`, data: { answer } }),
  get: (id: number) => request<Interview>({ url: `/interviews/${id}` }),
}

/** 提示词管理（第 11 课，仅管理员；非管理员调用返回 403） */
export const promptApi = {
  agents: () => request<AgentRegistry>({ url: '/prompts/agents' }),
  versions: (scene: string, agentName: string | null) =>
    request<PromptTemplate[]>({
      url: '/prompts',
      // agent_name 不传 = 公共模板；传 null 会被 axios 忽略，这里显式省略更清楚
      params: agentName ? { scene, agent_name: agentName } : { scene },
    }),
  create: (body: PromptCreateBody) => request<PromptTemplate>({ method: 'POST', url: '/prompts', data: body }),
  activate: (id: number) => request<PromptTemplate>({ method: 'POST', url: `/prompts/${id}/activate` }),
}

export const fileApi = {
  /** docCategory 不传 = 让后端自动识别（第 13 课）；只对文档类文件有意义 */
  upload: (file: File, purpose: Purpose = 'general', retention: Retention = 'long', docCategory?: DocCategory) => {
    const form = new FormData()
    form.append('file', file)
    form.append('purpose', purpose)
    form.append('retention', retention)
    if (docCategory) form.append('doc_category', docCategory)
    // 不手动设 Content-Type：浏览器会自动带上 multipart boundary
    return request<UploadResult>({ method: 'POST', url: '/files', data: form })
  },
  get: (id: number) => request<Resource>({ url: `/files/${id}` }),
  remove: (id: number) => request<null>({ method: 'DELETE', url: `/files/${id}` }),
}
