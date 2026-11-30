import DOMPurify from 'dompurify'
import { marked } from 'marked'

/** ISO 时间 → 本地可读时间；今天只显示时分。 */
export function formatTime(iso: string): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const now = new Date()
  const sameDay = d.toDateString() === now.toDateString()
  const pad = (n: number) => String(n).padStart(2, '0')
  const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`
  return sameDay ? hm : `${d.getMonth() + 1}/${d.getDate()} ${hm}`
}

export function formatDateTime(iso: string | null): string {
  if (!iso) return '永久'
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString('zh-CN', { hour12: false })
}

export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / 1024 ** 2).toFixed(1)} MB`
}

/** 模型回复是 Markdown：先转 HTML，再用 DOMPurify 消毒，防止 XSS。 */
export function renderMarkdown(src: string): string {
  return DOMPurify.sanitize(marked.parse(src, { async: false, gfm: true, breaks: true }))
}

const escapeHtml = (s: string) =>
  s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!)

/**
 * 渲染带引用的回答（第 14 课）：Markdown → HTML 后，把正文里的 [1]、[2] 换成可点击的上标。
 * - 只替换 sources 里真实存在的编号，模型编出来的 [9] 保持原样
 * - 代码块 / 行内代码 / 标签内部不替换（避免把 arr[1] 这种代码改坏）
 */
export function renderAnswer(src: string, sources?: { index: number; file_name: string; resource_id: number }[]): string {
  const html = renderMarkdown(src)
  if (!sources?.length) return html
  const byIndex = new Map(sources.map((s) => [s.index, s]))
  // split 带捕获组：奇数下标是被分隔出来的“代码块 / 标签”，偶数下标才是普通文字
  return html
    .split(/(<pre[\s\S]*?<\/pre>|<code[\s\S]*?<\/code>|<[^>]*>)/)
    .map((part, i) =>
      i % 2
        ? part
        : part.replace(/\[(\d{1,2})\]/g, (m, n: string) => {
            const s = byIndex.get(Number(n))
            return s
              ? `<sup class="cite" data-resource="${s.resource_id}" title="来源：${escapeHtml(s.file_name)}">[${n}]</sup>`
              : m
          }),
    )
    .join('')
}
