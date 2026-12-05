import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const response = await request(`/api/${key}?${query}`)
    if (!response.ok) throw new Error('业务数据读取失败')
    const result: PageResult = await response.json()
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

// ---------------- 打码中断恢复（溯源台补打凭据） ----------------

async function postReprint<T>(path: string, body: Record<string, unknown>): Promise<T> {
  const response = await request(path, {
    method: 'POST',
    body: JSON.stringify(body),
  })
  return await response.json()
}

/** 按产品批次恢复中断打码，返回补打凭据号；重复恢复沿用原溯源码。 */
export function recoverPrinting(productBatch: string, applicant = '', reason = '设备响应中断') {
  return postReprint<ActionResult>('/api/reprint/recover', {
    product_batch: productBatch,
    applicant,
    reason,
  })
}

/** 系统重启后刷新原补打申请，出纸结论重新同步到收获待放行清单。 */
export function refreshRecovery(credentialNo: string) {
  return postReprint<ActionResult>('/api/reprint/refresh', { credential_no: credentialNo })
}

/** 核实单个箱子的出纸结果（迟到的出纸确认走同一入口）。 */
export function verifyBox(
  credentialNo: string,
  boxSerial: string,
  printed: boolean,
  verifier = '',
  checkCert = '',
) {
  return postReprint<ActionResult>('/api/reprint/verify', {
    credential_no: credentialNo,
    box_serial: boxSerial,
    printed,
    verifier,
    check_cert: checkCert,
  })
}

/** 接班人领取待核箱的核对责任。 */
export function claimVerification(credentialNo: string, verifier: string) {
  return postReprint<ActionResult>('/api/reprint/claim', {
    credential_no: credentialNo,
    verifier,
  })
}

/** 处置剩余数量变更：只收缩未核实箱，已出纸标签锁定原批次。 */
export function adjustRemaining(credentialNo: string, newRemaining: number) {
  return postReprint<ActionResult>('/api/reprint/adjust', {
    credential_no: credentialNo,
    new_remaining: newRemaining,
  })
}

/** 溯源码反查最初对应批次与占用次数。 */
export async function fetchTraceCodeOrigin(traceCode: string) {
  const response = await request(`/api/reprint/trace-code/${encodeURIComponent(traceCode)}`)
  if (!response.ok) throw new Error('溯源码反查失败')
  return await response.json()
}

/** 收获待放行清单：按补打凭据号列出可发箱与待核箱。 */
export async function fetchReleaseList(productBatch = '') {
  const query = productBatch ? `?product_batch=${encodeURIComponent(productBatch)}` : ''
  const response = await request(`/api/reprint/release-list${query}`)
  if (!response.ok) throw new Error('待放行清单读取失败')
  return await response.json()
}

/** 收获员按凭据确认可发箱数（逐箱累加，不能超实际箱数）。 */
export function confirmHarvestRelease(harvestId: number, boxCount?: number) {
  return postReprint<ActionResult>(
    `/api/reprint/harvest/${harvestId}/confirm-release`,
    boxCount === undefined ? {} : { box_count: boxCount },
  )
}
