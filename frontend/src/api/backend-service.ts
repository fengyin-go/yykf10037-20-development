import { fetchJson, request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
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

// 跨模块协同接口

export interface EventImpactResult {
  灾害事件: string
  事件状态: string
  发生地点: string
  影响范围: string
  关联模块: Array<{
    module: string
    count: number
    entries: Array<{
      id: number
      模块: string
      标识: string
      状态: string
      待处理: boolean
      异常: boolean
    }>
  }>
  总关联记录数: number
}

export async function getEventImpact(eventId: number): Promise<EventImpactResult> {
  const response = await request(`/api/cross-module/event-impact/${eventId}`)
  if (!response.ok) throw new Error('灾害影响链查询失败')
  return await response.json()
}

export interface StockCheckResult {
  请求数量: number
  可用储量: number
  是否充足: boolean
  匹配站点: Array<{
    站点名称: string
    现存数量: number
  }>
  短缺数量: number
}

export async function checkStock(material: string, quantity: number): Promise<StockCheckResult> {
  const response = await request(`/api/cross-module/stock-check?material_name=${encodeURIComponent(material)}&quantity=${quantity}`)
  if (!response.ok) throw new Error('储量查询失败')
  return await response.json()
}
// ---------- 演练排班导入 / 演练占用联 ----------

export type ScheduleCheck = {
  排班号: string
  演练主题: string
  演练日期: string
  开始时间: string
  结束时间: string
  时段: string
  队伍名称: string
  科目: string
  场地: string
  负责人: string
  通知人员: string
  备注说明: string
}

export type ImportRow = ScheduleCheck & {
  id: number
  batch_id: number
  来源行号: string
  来源说明: string
  最近上传来源?: string
  行状态: string
  错误原因: string[]
  错误类型?: string
  冲突: boolean
  冲突说明: string
  占用状态: string
  核查结果?: Record<string, string>
}

export type Booking = {
  id: number
  batch_id: number
  import_row_id: number
  占用编号: string
  排班号: string
  演练主题: string
  队伍名称: string
  科目: string
  场地: string
  演练日期: string
  开始时间: string
  结束时间: string
  时段: string
  占用状态: string
  优先级?: string
  变更说明?: string
  被占用时段?: string[]
  关联实战单?: number[]
  关联实战说明?: string[]
  签发给?: string
  签发人?: string
  签发时间?: string
  审批人?: string
  审批时间?: string
}

export type ImportNotice = {
  id: number
  batch_id: number
  import_row_id: number
  科目: string
  队伍名称: string
  发出方: string
  通知状态: string
  场地: string
  通知人员: string
  演练日期: string
  开始时间: string
  结束时间: string
  时段: string
  通知内容: string
  发出时间?: string
}

export type ImportBatch = {
  id: number
  排班号: string
  文件名: string
  导入人: string
  导入状态: string
  创建时间: string
  更新时间: string
  上传次数: number
  总行数: number
  错误行数: number
  已入队行数: number
  冲突行数: number
  待审批占用: number
  已生效占用: number
}

export type ImportProgress = {
  batch: ImportBatch
  rows: ImportRow[]
  bookings: Booking[]
  notices: ImportNotice[]
  changes: Array<Record<string, unknown>>
  counts: Record<string, number>
  已入队行号: number[]
}

export type ImportResult = {
  ok: boolean
  message: string
  batch: ImportBatch | null
  rows: ImportRow[]
}

export type BookingExecution = {
  占用联: Booking
  整场可执行: boolean
  整场说明: string
  已通知科目可执行: boolean
  通知说明: string
  通知: ImportNotice | null
  行: ImportRow | null
}

export type NoticeExecution = {
  通知: ImportNotice
  占用联: Booking | null
  可执行: boolean
  说明: string
  场地: string
  通知人员: string
  时段: string
  发出方: string
}

export type DispatchOption = {
  调度单: number
  队伍名称: string
  目标区域: string
  出动时间: string
  调度状态: string
  可执行: boolean
  演练占用: Array<{
    占用编号: string
    科目: string
    场地: string
    时段: string
    占用状态: string
    建议: string
  }>
  决策: string
  说明: string
}

export async function importSchedule(
  file: File,
  options: { resume?: boolean; scheduleNo?: string; actor?: string } = {},
): Promise<ImportResult> {
  const form = new FormData()
  form.append('file', file)
  form.append('resume', String(options.resume ?? true))
  if (options.scheduleNo) form.append('schedule_no', options.scheduleNo)
  if (options.actor) form.append('actor', options.actor)
  const response = await fetch('/api/training/import', { method: 'POST', body: form })
  const payload = await response.json()
  if (!response.ok) throw new Error(payload.detail ?? '排班导入失败')
  return payload
}

export async function listImports(): Promise<{ items: ImportBatch[] }> {
  return await fetchJson('/api/training/imports')
}

export async function readImport(batchId: number): Promise<ImportProgress> {
  return await fetchJson(`/api/training/imports/${batchId}`)
}

export async function submitImport(batchId: number): Promise<{
  ok: boolean
  message: string
  bookings: Booking[]
  error_rows: ImportRow[]
  effective?: number
  rejected?: number
}> {
  const response = await request(`/api/training/imports/${batchId}/submit`, {
    method: 'POST',
    body: JSON.stringify({}),
  })
  const payload = await response.json()
  if (!response.ok) throw new Error(payload.detail ?? '提交审批失败')
  return payload
}

export async function downloadScheduleTemplate(): Promise<void> {
  const response = await request('/api/training/schedule-template')
  if (!response.ok) throw new Error('模板下载失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = 'training_schedule_template.csv'
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function readBookingExecution(bookingId: number): Promise<BookingExecution> {
  return await fetchJson(`/api/training/bookings/${bookingId}/execution`)
}

export async function bookingAction(
  bookingId: number,
  payload: {
    action: string
    remark?: string
    new_date?: string
    new_start?: string
    new_end?: string
    reason?: string
  },
): Promise<{ ok: boolean; message: string; booking: Booking }> {
  const response = await request(`/api/training/bookings/${bookingId}/actions`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  const body = await response.json()
  if (!response.ok) throw new Error(body.detail ?? '占用联办理失败')
  return body
}

export async function readNoticeExecution(noticeId: number): Promise<NoticeExecution> {
  return await fetchJson(`/api/training/notices/${noticeId}/execution`)
}

export async function sendNotice(noticeId: number): Promise<{
  ok: boolean
  message: string
  notice: ImportNotice
  executable?: boolean
}> {
  const response = await request(`/api/training/notices/${noticeId}/send`, {
    method: 'POST',
    body: JSON.stringify({}),
  })
  const body = await response.json()
  if (!response.ok) throw new Error(body.detail ?? '通知发送失败')
  return body
}

export async function dispatchVehicle(rowId: number, vehicleNo = ''): Promise<{
  ok: boolean
  可派车: boolean
  message: string
}> {
  const response = await request(`/api/training/rows/${rowId}/dispatch-vehicle`, {
    method: 'POST',
    body: JSON.stringify({ vehicle_no: vehicleNo }),
  })
  const body = await response.json()
  if (!response.ok) throw new Error(body.detail ?? '派车失败')
  return body
}

export async function dispatchOptions(params: {
  team?: string
  deployId?: number
}): Promise<{ team: string | null; deploy_id: number | null; options: DispatchOption[] }> {
  const query = new URLSearchParams()
  if (params.team) query.set('team', params.team)
  if (params.deployId !== undefined) query.set('deploy_id', String(params.deployId))
  return await fetchJson(`/api/team_deploy/booking-options?${query.toString()}`)
}
