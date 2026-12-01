<template>
  <section class="schedule-panel" data-testid="training-schedule-panel">
    <header class="panel-head">
      <div>
        <h3>演练排班导入</h3>
        <p class="panel-desc">
          上传排班文件后逐行核查参演队、时段和科目；通过的行入队并签发演练占用联，错误行保留来源行号。
          同一排班号重复上传按续传处理，沿用原批次。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="download-template" type="button" @click="downloadTemplate">
          下载排班模板
        </button>
      </div>
    </header>

    <form class="upload-bar" @submit.prevent="upload">
      <label class="upload-item">
        <span>排班文件（CSV/XLSX）</span>
        <input
          ref="fileInput"
          data-testid="schedule-file"
          type="file"
          accept=".csv,.xlsx,.xlsm"
          @change="onFileChange"
        />
      </label>
      <label class="upload-item">
        <span>续传排班号（留空则取文件内排班号）</span>
        <input v-model="scheduleNo" data-testid="schedule-no" placeholder="如 PA-2026-1208" />
      </label>
      <button class="btn primary" data-testid="upload-schedule" type="submit" :disabled="uploading">
        {{ uploading ? '上传中…' : '上传并核查' }}
      </button>
    </form>

    <p v-if="message" class="notice-text" data-testid="schedule-message">{{ message }}</p>
    <p v-if="errorMessage" class="error-text" data-testid="schedule-error">{{ errorMessage }}</p>

    <div class="batch-row">
      <label class="upload-item">
        <span>导入批次</span>
        <select v-model.number="selectedBatchId" data-testid="batch-select" @change="loadBatch">
          <option :value="0" disabled>请选择批次</option>
          <option v-for="batch in batches" :key="batch.id" :value="batch.id">
            {{ batch.排班号 }}（{{ batch.导入状态 }}，上传{{ batch.上传次数 }}次）
          </option>
        </select>
      </label>
      <button class="btn" data-testid="reload-batch" type="button" @click="loadBatch">刷新进度</button>
      <button
        class="btn primary"
        data-testid="submit-approval"
        type="button"
        :disabled="!progress || submitting"
        @click="submitApproval"
      >
        提交审批并签发占用联
      </button>
    </div>

    <template v-if="progress">
      <div class="stat-row">
        <article v-for="(value, label) in progress.counts" :key="label" class="stat-card">
          <span class="stat-label">{{ label }}</span>
          <strong class="stat-value">{{ value }}</strong>
        </article>
      </div>

      <h4>逐行核查</h4>
      <table class="data-table" data-testid="import-rows">
        <thead>
          <tr>
            <th>来源</th>
            <th>参演队</th>
            <th>科目</th>
            <th>时段</th>
            <th>场地</th>
            <th>队伍核查</th>
            <th>时段核查</th>
            <th>科目核查</th>
            <th>行状态</th>
            <th>错误/冲突说明</th>
            <th>试派车辆</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="row in progress.rows"
            :key="row.id"
            :data-testid="`import-row-${row.来源行号}`"
            :data-row-state="row.行状态"
          >
            <td>{{ row.来源说明 }}</td>
            <td>{{ row.队伍名称 || '—' }}</td>
            <td>{{ row.科目 || '—' }}</td>
            <td>{{ row.时段 || `${row.演练日期 || ''} ${row.开始时间 || ''}-${row.结束时间 || ''}` }}</td>
            <td>{{ row.场地 || '—' }}</td>
            <td>{{ row.核查结果?.['参演队'] ?? '—' }}</td>
            <td>{{ row.核查结果?.['时段'] ?? '—' }}</td>
            <td>{{ row.核查结果?.['科目'] ?? '—' }}</td>
            <td>{{ row.行状态 }}<span v-if="row.冲突" class="conflict-tag">冲突</span></td>
            <td class="reason-cell">
              <span v-if="row.错误原因?.length">{{ row.错误原因.join('；') }}</span>
              <span v-else>{{ row.冲突说明 || '—' }}</span>
            </td>
            <td>
              <button
                class="link"
                type="button"
                :data-testid="`vehicle-${row.来源行号}`"
                @click="tryVehicle(row)"
              >
                试派车辆
              </button>
            </td>
          </tr>
          <tr v-if="!progress.rows.length">
            <td colspan="11" class="empty-state">该批次没有排班行</td>
          </tr>
        </tbody>
      </table>
      <p class="hint-text" data-testid="entered-lines">
        已入队来源行号：{{ progress.已入队行号.length ? progress.已入队行号.join('、') : '暂无' }}
      </p>

      <h4>演练占用联（交队伍调度实际排班）</h4>
      <table class="data-table" data-testid="booking-rows">
        <thead>
          <tr>
            <th>占用编号</th>
            <th>参演队</th>
            <th>科目</th>
            <th>时段</th>
            <th>占用状态</th>
            <th>说明</th>
            <th>可执行</th>
            <th>办理</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="booking in progress.bookings" :key="booking.id" :data-testid="`booking-${booking.占用编号}`">
            <td>{{ booking.占用编号 }}</td>
            <td>{{ booking.队伍名称 }}</td>
            <td>{{ booking.科目 }}</td>
            <td>{{ booking.时段 }}</td>
            <td :data-booking-state="booking.占用状态">{{ booking.占用状态 }}</td>
            <td class="reason-cell">{{ booking.变更说明 || '—' }}</td>
            <td>
              <button class="link" type="button" @click="showExecution(booking)">查看执行能力</button>
            </td>
            <td class="row-actions">
              <button
                v-if="booking.占用状态 === '待审批' || booking.占用状态 === '已驳回'"
                class="link"
                type="button"
                :data-testid="`approve-${booking.占用编号}`"
                @click="approve(booking)"
              >
                审批生效
              </button>
              <button
                v-if="booking.占用状态 !== '已解除'"
                class="link"
                type="button"
                :data-testid="`reschedule-${booking.占用编号}`"
                @click="openReschedule(booking)"
              >
                办理改期
              </button>
              <button
                v-if="booking.占用状态 !== '已解除'"
                class="link"
                type="button"
                :data-testid="`release-${booking.占用编号}`"
                @click="release(booking)"
              >
                解除占用
              </button>
            </td>
          </tr>
          <tr v-if="!progress.bookings.length">
            <td colspan="8" class="empty-state">还没有签发演练占用联</td>
          </tr>
        </tbody>
      </table>

      <h4>通信组场地和到场通知</h4>
      <table class="data-table" data-testid="notice-rows">
        <thead>
          <tr>
            <th>科目</th>
            <th>参演队</th>
            <th>场地</th>
            <th>通知人员</th>
            <th>时段</th>
            <th>通知状态</th>
            <th>通知内容</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="notice in progress.notices" :key="notice.id" :data-testid="`notice-${notice.id}`">
            <td>{{ notice.科目 }}</td>
            <td>{{ notice.队伍名称 }}</td>
            <td>{{ notice.场地 }}</td>
            <td>{{ notice.通知人员 }}</td>
            <td>{{ notice.时段 }}</td>
            <td :data-notice-state="notice.通知状态">{{ notice.通知状态 }}</td>
            <td class="reason-cell">{{ notice.通知内容 }}</td>
            <td class="row-actions">
              <button class="link" type="button" @click="checkNotice(notice)">检查可执行</button>
              <button class="link" type="button" :data-testid="`send-notice-${notice.id}`" @click="send(notice)">
                重发通知
              </button>
            </td>
          </tr>
          <tr v-if="!progress.notices.length">
            <td colspan="8" class="empty-state">通信搭建科目入队后才会生成场地和到场通知</td>
          </tr>
        </tbody>
      </table>

      <div v-if="execution" class="execution-card" data-testid="execution-card">
        <h4>执行能力核对</h4>
        <p><strong>{{ execution.占用联.占用编号 }}</strong>（{{ execution.占用联.科目 }}，{{ execution.占用联.时段 }}）</p>
        <p>{{ execution.整场说明 }}</p>
        <p>{{ execution.通知说明 }}</p>
        <p v-if="execution.占用联.被占用时段?.length" class="hint-text">
          被占用时刻：{{ execution.占用联.被占用时段.join('、') }}
        </p>
        <p v-if="execution.占用联.关联实战说明?.length" class="hint-text">
          关联实战单：{{ execution.占用联.关联实战说明.join('；') }}
        </p>
        <button class="btn ghost" type="button" @click="execution = null">收起</button>
      </div>
    </template>

    <div v-if="rescheduleTarget" class="modal-backdrop" data-testid="reschedule-modal">
      <form class="modal" @submit.prevent="submitReschedule">
        <h3>办理改期 · {{ rescheduleTarget.占用编号 }}</h3>
        <p class="hint-text">原时段：{{ rescheduleTarget.时段 }}</p>
        <label class="create-field">
          <span>新日期</span>
          <input v-model="rescheduleForm.new_date" data-testid="reschedule-date" required />
        </label>
        <label class="create-field">
          <span>新开始时间</span>
          <input v-model="rescheduleForm.new_start" data-testid="reschedule-start" required />
        </label>
        <label class="create-field">
          <span>新结束时间</span>
          <input v-model="rescheduleForm.new_end" data-testid="reschedule-end" required />
        </label>
        <label class="create-field">
          <span>变更原因（须说明整场或已通知科目还能否按原时段执行）</span>
          <input v-model="rescheduleForm.reason" data-testid="reschedule-reason" required />
        </label>
        <p v-if="rescheduleExecution" class="hint-text">
          {{ rescheduleExecution.整场说明 }}；{{ rescheduleExecution.通知说明 }}
        </p>
        <div class="page-actions">
          <button class="btn" type="button" @click="rescheduleTarget = null">取消</button>
          <button class="btn primary" data-testid="submit-reschedule" type="submit">确认改期</button>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'

import {
  bookingAction,
  dispatchVehicle,
  downloadScheduleTemplate,
  importSchedule,
  listImports,
  readBookingExecution,
  readImport,
  readNoticeExecution,
  sendNotice,
  submitImport,
} from '@/api/backend-service'
import type {
  Booking,
  BookingExecution,
  ImportBatch,
  ImportNotice,
  ImportProgress,
  ImportRow,
} from '@/api/backend-service'

const batches = ref<ImportBatch[]>([])
const selectedBatchId = ref(0)
const progress = ref<ImportProgress | null>(null)
const message = ref('')
const errorMessage = ref('')
const uploading = ref(false)
const submitting = ref(false)
const scheduleNo = ref('')
const fileInput = ref<HTMLInputElement | null>(null)
const selectedFile = ref<File | null>(null)
const execution = ref<BookingExecution | null>(null)
const rescheduleTarget = ref<Booking | null>(null)
const rescheduleExecution = ref<BookingExecution | null>(null)
const rescheduleForm = reactive({ new_date: '', new_start: '', new_end: '', reason: '' })

function onFileChange(event: Event) {
  const target = event.target as HTMLInputElement
  selectedFile.value = target.files?.[0] ?? null
}

async function refreshBatches() {
  const result = await listImports()
  batches.value = result.items
  if (!selectedBatchId.value && result.items.length) {
    selectedBatchId.value = result.items[0].id
    await loadBatch()
  }
}

async function upload() {
  errorMessage.value = ''
  message.value = ''
  if (!selectedFile.value) {
    errorMessage.value = '请先选择排班文件'
    return
  }
  uploading.value = true
  try {
    const result = await importSchedule(selectedFile.value, {
      resume: true,
      scheduleNo: scheduleNo.value.trim() || undefined,
    })
    message.value = result.message
    selectedBatchId.value = result.batch?.id ?? 0
    await refreshBatches()
    if (selectedBatchId.value) await loadBatch()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '排班导入失败'
  } finally {
    uploading.value = false
  }
}

async function loadBatch() {
  if (!selectedBatchId.value) return
  errorMessage.value = ''
  try {
    progress.value = await readImport(selectedBatchId.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导入进度读取失败'
  }
}

async function submitApproval() {
  if (!progress.value) return
  submitting.value = true
  errorMessage.value = ''
  try {
    const result = await submitImport(progress.value.batch.id)
    message.value = result.message
    await loadBatch()
    await refreshBatches()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '提交审批失败'
  } finally {
    submitting.value = false
  }
}

async function approve(booking: Booking) {
  errorMessage.value = ''
  try {
    const result = await bookingAction(booking.id, { action: '审批生效' })
    message.value = result.message
    await loadBatch()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '审批失败'
  }
}

async function release(booking: Booking) {
  errorMessage.value = ''
  try {
    const result = await bookingAction(booking.id, { action: '解除占用', remark: '演练管理员解除占用' })
    message.value = result.message
    await loadBatch()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '解除失败'
  }
}

async function showExecution(booking: Booking) {
  errorMessage.value = ''
  try {
    execution.value = await readBookingExecution(booking.id)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '执行能力读取失败'
  }
}

async function openReschedule(booking: Booking) {
  rescheduleTarget.value = booking
  rescheduleForm.new_date = booking.演练日期
  rescheduleForm.new_start = booking.开始时间
  rescheduleForm.new_end = booking.结束时间
  rescheduleForm.reason = ''
  try {
    rescheduleExecution.value = await readBookingExecution(booking.id)
  } catch {
    rescheduleExecution.value = null
  }
}

async function submitReschedule() {
  if (!rescheduleTarget.value) return
  errorMessage.value = ''
  try {
    const result = await bookingAction(rescheduleTarget.value.id, {
      action: '办理改期',
      new_date: rescheduleForm.new_date,
      new_start: rescheduleForm.new_start,
      new_end: rescheduleForm.new_end,
      reason: rescheduleForm.reason,
    })
    message.value = result.message
    rescheduleTarget.value = null
    await loadBatch()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '改期办理失败'
  }
}

async function checkNotice(notice: ImportNotice) {
  errorMessage.value = ''
  try {
    const view = await readNoticeExecution(notice.id)
    message.value = `${notice.科目}通知：${view.说明}`
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '通知检查失败'
  }
}

async function send(notice: ImportNotice) {
  errorMessage.value = ''
  try {
    const result = await sendNotice(notice.id)
    message.value = result.message
    if (!result.ok) errorMessage.value = result.message
    await loadBatch()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '通知发送失败'
  }
}

async function tryVehicle(row: ImportRow) {
  errorMessage.value = ''
  const vehicleNo = window.prompt('输入试派车辆编号（可留空）', '闽A-00000') ?? ''
  try {
    const result = await dispatchVehicle(row.id, vehicleNo)
    message.value = result.message
    if (!result.可派车) errorMessage.value = result.message
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '派车失败'
  }
}

async function downloadTemplate() {
  errorMessage.value = ''
  try {
    await downloadScheduleTemplate()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '模板下载失败'
  }
}

// 供人工登记的演练列表刷新时同步排班进度
defineExpose({ refresh: refreshBatches })

onMounted(async () => {
  try {
    await refreshBatches()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导入批次读取失败'
  }
})
</script>

<style scoped>
.schedule-panel { margin: 20px 0 28px; padding: 16px; background: #fff; border: 1px solid var(--border); border-radius: 10px; }
.panel-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }
.panel-head h3 { margin: 0; }
.panel-desc { color: var(--muted); font-size: 13px; margin: 4px 0 12px; }
.upload-bar, .batch-row { display: flex; flex-wrap: wrap; gap: 12px; align-items: flex-end; margin-bottom: 12px; }
.upload-item span { display: block; font-size: 12px; color: var(--muted); margin-bottom: 4px; }
.upload-item input, .upload-item select { border: 1px solid var(--border); border-radius: 6px; padding: 7px 9px; font-size: 13px; min-width: 220px; }
h4 { margin: 18px 0 8px; }
.reason-cell { max-width: 260px; font-size: 12px; color: #475569; }
.conflict-tag { margin-left: 6px; padding: 1px 6px; border-radius: 999px; background: #fee4e2; color: #b42318; font-size: 11px; }
.notice-text { color: #067647; font-size: 13px; }
.hint-text { color: var(--muted); font-size: 12px; }
.execution-card { margin-top: 16px; padding: 12px 14px; border: 1px solid var(--border); border-radius: 8px; background: #f8fafc; }
.execution-card p { margin: 4px 0; font-size: 13px; }
</style>
