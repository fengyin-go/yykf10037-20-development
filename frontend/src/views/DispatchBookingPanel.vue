<template>
  <section class="dispatch-panel" data-testid="dispatch-booking-panel">
    <header class="panel-head">
      <div>
        <h3>演练占用联核对</h3>
        <p class="panel-desc">
          队伍调度读演练占用联决定确认哪项出动：实战优先。同队同时段有已生效演练占用时，
          确认实战出动会让占用联自动让行。
        </p>
      </div>
      <div class="page-actions">
        <input v-model="team" data-testid="dispatch-team" placeholder="按队伍名称筛选" />
        <button class="btn" data-testid="load-dispatch" type="button" @click="load">读取占用联</button>
      </div>
    </header>

    <p v-if="message" class="notice-text" data-testid="dispatch-message">{{ message }}</p>
    <p v-if="errorMessage" class="error-text" data-testid="dispatch-error">{{ errorMessage }}</p>

    <table class="data-table" data-testid="dispatch-options">
      <thead>
        <tr>
          <th>调度单</th>
          <th>队伍</th>
          <th>出动时间</th>
          <th>调度状态</th>
          <th>演练占用</th>
          <th>决策</th>
          <th>说明</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="option in options" :key="option.调度单" :data-testid="`dispatch-${option.调度单}`">
          <td>{{ option.调度单 }}</td>
          <td>{{ option.队伍名称 }}</td>
          <td>{{ option.出动时间 }}</td>
          <td>{{ option.调度状态 }}</td>
          <td class="reason-cell">
            <span v-if="!option.演练占用.length">—</span>
            <span v-for="booking in option.演练占用" :key="booking.占用编号">
              {{ booking.占用编号 }}（{{ booking.科目 }}，{{ booking.时段 }}，{{ booking.占用状态 }}）：{{ booking.建议 }}
            </span>
          </td>
          <td>{{ option.决策 }}</td>
          <td class="reason-cell">{{ option.说明 || '—' }}</td>
          <td>
            <button
              class="link"
              type="button"
              :data-testid="`confirm-${option.调度单}`"
              @click="confirmDeploy(option.调度单)"
            >
              确认出动
            </button>
          </td>
        </tr>
        <tr v-if="!options.length">
          <td colspan="8" class="empty-state">没有可核对的调度单</td>
        </tr>
      </tbody>
    </table>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import { dispatchOptions, runAction } from '@/api/backend-service'
import type { DispatchOption } from '@/api/backend-service'

const emit = defineEmits<{ changed: [] }>()
const team = ref('')
const options = ref<DispatchOption[]>([])
const message = ref('')
const errorMessage = ref('')

async function load() {
  errorMessage.value = ''
  try {
    const result = await dispatchOptions({ team: team.value.trim() || undefined })
    options.value = result.options
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '占用联读取失败'
  }
}

async function confirmDeploy(deployId: number) {
  errorMessage.value = ''
  try {
    const result = await runAction('team_deploy', deployId, '确认出动')
    message.value = result.message
    if (!result.ok) errorMessage.value = result.message
    await load()
    emit('changed')
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '确认出动失败'
  }
}

onMounted(load)
</script>

<style scoped>
.dispatch-panel { margin: 20px 0 28px; padding: 16px; background: #fff; border: 1px solid var(--border); border-radius: 10px; }
.panel-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }
.panel-head h3 { margin: 0; }
.panel-desc { color: var(--muted); font-size: 13px; margin: 4px 0 12px; }
.reason-cell { max-width: 320px; font-size: 12px; color: #475569; }
.notice-text { color: #067647; font-size: 13px; }
</style>
