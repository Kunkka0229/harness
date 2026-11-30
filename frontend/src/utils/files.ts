/**
 * 文件相关的小工具，文件页和对话页共用。
 * 后端暂无“文件列表”接口：上传/查询过的文件 id 记在 localStorage，需要时逐个拉详情。
 */
import { fileApi } from '@/api'
import type { Resource } from '@/api/types'

const IDS_KEY = 'harness.file_ids'

export function readFileIds(): number[] {
  try {
    const v = JSON.parse(localStorage.getItem(IDS_KEY) || '[]')
    return Array.isArray(v) ? v.filter((x) => Number.isInteger(x)) : []
  } catch {
    return []
  }
}

export function writeFileIds(ids: number[]) {
  try {
    localStorage.setItem(IDS_KEY, JSON.stringify(ids))
  } catch {
    /* 隐私模式等情况下写不进去，忽略 */
  }
}

/** 记住一个新文件（放到最前面，去重） */
export function rememberFileId(id: number) {
  writeFileIds([id, ...readFileIds().filter((x) => x !== id)])
}

/** 拉取本浏览器记住的所有文件详情；已删除 / 已过期（404）的顺手从列表里清掉 */
export async function loadRememberedFiles(): Promise<Resource[]> {
  const results = await Promise.allSettled(readFileIds().map((id) => fileApi.get(id)))
  const files = results.flatMap((r) => (r.status === 'fulfilled' ? [r.value] : []))
  writeFileIds(files.map((f) => f.id))
  return files
}

/** 文件是否还在解析（排队中 / 解析中） */
export const isParsing = (f: Pick<Resource, 'parse_status'>) =>
  f.parse_status === 'pending' || f.parse_status === 'processing'

/**
 * 在新标签页打开文件。
 * 预签名链接 1 小时过期，所以每次现取；先同步打开空白页再填地址，
 * 否则 await 之后再 window.open 会被浏览器当成弹窗拦截。
 */
export async function openFile(resourceId: number) {
  const win = window.open('', '_blank')
  try {
    const f = await fileApi.get(resourceId)
    if (win) win.location.href = f.url
    else window.open(f.url, '_blank')
  } catch (e) {
    win?.close()
    throw e
  }
}
