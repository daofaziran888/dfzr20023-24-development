<template>
  <section class="page" data-module="reprint_request">
    <header class="page-head">
      <div>
        <h2>打码恢复台</h2>
        <p class="page-desc">
          出纸结果未知时按产品批次恢复中断打码，生成补打凭据号；恢复只续原任务、不另占新码，
          待核箱交接核对责任，核实结论同步收获待放行清单。
        </p>
      </div>
    </header>

    <div class="stat-row">
      <article class="stat-card">
        <span class="stat-label">补打申请总数</span>
        <strong class="stat-value">{{ requests.length }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">待核申请</span>
        <strong class="stat-value">{{ pendingCount }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">待核箱总数</span>
        <strong class="stat-value">{{ pendingBoxCount }}</strong>
      </article>
    </div>

    <!-- 1. 恢复中断打码入口 -->
    <div class="recovery-panel">
      <h3>按产品批次恢复中断打码</h3>
      <form class="recovery-form" @submit.prevent="submitRecover">
        <label class="create-field">
          <span>产品批次</span>
          <input v-model="recoverForm.batch" data-testid="recover-batch" placeholder="如 H52" required />
        </label>
        <label class="create-field">
          <span>操作员</span>
          <input v-model="recoverForm.applicant" data-testid="recover-applicant" placeholder="当班/接班操作员" />
        </label>
        <label class="create-field">
          <span>中断原因</span>
          <input v-model="recoverForm.reason" data-testid="recover-reason" />
        </label>
        <button class="btn primary" data-testid="submit-recover" type="submit" :disabled="loading">
          {{ loading ? '恢复中…' : '恢复打码并取补打凭据号' }}
        </button>
      </form>
    </div>

    <p v-if="message" class="notice" :class="messageOk ? 'notice-ok' : 'notice-err'" data-testid="notice">
      {{ message }}
    </p>

    <!-- 2. 补打申请列表 -->
    <div v-for="req in requests" :key="req.补打凭据号" class="credential-card"
         :data-testid="`credential-${req.补打凭据号}`" :data-status="req.status">
      <div class="credential-head">
        <div>
          <span class="credential-no">补打凭据号 {{ req.补打凭据号 }}</span>
          <span class="badge" :class="req.status === '待核' ? 'badge-pending' : 'badge-closed'">
            {{ req.status }}
          </span>
        </div>
        <div class="credential-meta">
          <span>产品批次 <strong>{{ req.产品批次 }}</strong></span>
          <span>溯源码 <strong>{{ req.溯源码 }}</strong></span>
          <span>累计印量 <strong>{{ req.累计印量 }}</strong></span>
          <span>刷新 {{ req.刷新次数 }} 次</span>
          <span>接班核对人 <strong>{{ req.接班核对人 || '未领取' }}</strong></span>
        </div>
      </div>

      <div class="credential-summary">
        <span>申请 {{ req.申请箱数 }} 箱</span>
        <span class="text-ok">已出纸 {{ req.已出纸箱数 }} 箱</span>
        <span :class="{ 'text-pending': req.待核箱数 > 0 }">待核 {{ req.待核箱数 }} 箱</span>
        <button class="btn" data-testid="refresh" type="button" @click="submitRefresh(req.补打凭据号)">
          重启刷新（同步放行清单）
        </button>
      </div>

      <!-- 箱子明细：待核箱明确标识，不能视作已打码放行 -->
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr>
              <th>箱序号</th><th>溯源码</th><th>出纸状态</th><th>查验凭据号</th>
              <th>锁定批次</th><th>可发箱</th><th>核实操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="box in req.箱子明细" :key="box.箱序号"
                :data-testid="`box-${box.箱序号}`" :data-print-status="box.出纸状态">
              <td>{{ box.箱序号 }}</td>
              <td>{{ box.溯源码 }}</td>
              <td>
                <span class="badge" :class="statusBadge(box.出纸状态)">{{ box.出纸状态 }}</span>
              </td>
              <td>{{ box.查验凭据号 || '—' }}</td>
              <td>{{ box.锁定批次 }}</td>
              <td>{{ box.可发箱 ? '是' : '否' }}</td>
              <td class="row-actions">
                <template v-if="box.出纸状态 === '待核' || box.出纸状态 === '已取消'">
                  <button class="link" data-testid="verify-printed" type="button"
                          @click="submitVerify(req, box, true)">核实确已出纸</button>
                  <button class="link" data-testid="verify-missing" type="button"
                          @click="submitVerify(req, box, false)">核实未出纸</button>
                </template>
                <span v-else class="muted">已锁定</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- 交接责任与剩余数量处置 -->
      <div class="credential-actions">
        <form class="inline-form" @submit.prevent="submitClaim(req)">
          <input v-model="claimName[req.补打凭据号]" data-testid="claim-name"
                 placeholder="接班核对人姓名" />
          <button class="btn" data-testid="submit-claim" type="submit">领取待核箱核对责任</button>
        </form>
        <form class="inline-form" @submit.prevent="submitAdjust(req)">
          <input v-model.number="adjustValue[req.补打凭据号]" data-testid="adjust-value"
                 type="number" min="0" placeholder="剩余数量" />
          <button class="btn" data-testid="submit-adjust" type="button"
                  @click="submitAdjust(req)">处置剩余数量变更</button>
        </form>
        <button class="link" data-testid="trace-origin" type="button"
                @click="submitTraceOrigin(req.溯源码)">
          反查溯源码 {{ req.溯源码 }} 最初批次
        </button>
      </div>
    </div>

    <!-- 3. 收获待放行清单 -->
    <div class="release-panel">
      <h3>收获待放行清单（按补打凭据号确认可发箱）</h3>
      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr>
              <th>补打凭据号</th><th>产品批次</th><th>溯源码</th><th>总箱数</th>
              <th>可发箱数</th><th>待核箱数</th><th>接班核对人</th><th>放行操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in releaseItems" :key="item.补打凭据号"
                :data-testid="`release-${item.补打凭据号}`">
              <td>{{ item.补打凭据号 }}</td>
              <td>{{ item.产品批次 }}</td>
              <td>{{ item.溯源码 }}</td>
              <td>{{ item.总箱数 }}</td>
              <td class="text-ok">{{ item.可发箱数 }}</td>
              <td :class="{ 'text-pending': item.待核箱数 > 0 }">{{ item.待核箱数 }}</td>
              <td>{{ item.接班核对人 || '未领取' }}</td>
              <td class="row-actions">
                <button class="link" data-testid="confirm-release" type="button"
                        @click="submitRelease(item)">确认可发箱数</button>
              </td>
            </tr>
            <tr v-if="!releaseItems.length">
              <td colspan="8" class="empty-state">暂无待放行清单</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="hint">
        规则：只能确认已出纸且有查验凭据的箱子；存在待核箱时按实际可发箱数确认，
        核实出纸后再补确认，确认总数永远不超过批次实际箱数。
      </p>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'

import {
  adjustRemaining,
  claimVerification,
  confirmHarvestRelease,
  fetchReleaseList,
  fetchTraceCodeOrigin,
  listEntries,
  recoverPrinting,
  refreshRecovery,
  verifyBox,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

type BoxRow = {
  箱序号: string
  溯源码: string
  出纸状态: string
  查验凭据号: string
  可发箱: boolean
  锁定批次: string
}

type RecoveryRow = EntryRow & {
  补打凭据号: string
  产品批次: string
  溯源码: string
  申请箱数: number
  已出纸箱数: number
  待核箱数: number
  累计印量: number
  刷新次数: number
  接班核对人: string
  箱子明细: BoxRow[]
}

type ReleaseItem = {
  补打凭据号: string
  产品批次: string
  溯源码: string
  总箱数: number
  可发箱数: number
  待核箱数: number
  接班核对人: string
}

const requests = ref<RecoveryRow[]>([])
const releaseItems = ref<ReleaseItem[]>([])
const loading = ref(false)
const message = ref('')
const messageOk = ref(true)
const recoverForm = reactive({ batch: 'H52', applicant: '', reason: '设备响应中断、出纸回执丢失' })
const claimName = reactive<Record<string, string>>({})
const adjustValue = reactive<Record<string, number>>({})

const pendingCount = computed(() => requests.value.filter((r) => r.status === '待核').length)
const pendingBoxCount = computed(() =>
  requests.value.reduce((sum, r) => sum + Number(r.待核箱数 || 0), 0),
)

function notify(text: string, ok = true) {
  message.value = text
  messageOk.value = ok
}

function statusBadge(status: string): string {
  if (status === '已出纸') return 'badge-ok'
  if (status === '待核') return 'badge-pending'
  if (status === '未出纸') return 'badge-missing'
  return 'badge-closed'
}

async function reload() {
  const [listResult, releaseResult] = await Promise.all([
    listEntries('reprint_request'),
    fetchReleaseList(),
  ])
  requests.value = listResult.items as unknown as RecoveryRow[]
  releaseItems.value = releaseResult.items
}

async function submitRecover() {
  loading.value = true
  try {
    const result = await recoverPrinting(
      recoverForm.batch.trim(),
      recoverForm.applicant.trim(),
      recoverForm.reason.trim(),
    )
    notify(result.message, result.ok)
    if (result.ok) await reload()
  } catch (error) {
    notify(error instanceof Error ? error.message : '恢复失败', false)
  } finally {
    loading.value = false
  }
}

async function submitRefresh(credentialNo: string) {
  const result = await refreshRecovery(credentialNo)
  notify(result.message, result.ok)
  await reload()
}

async function submitVerify(req: RecoveryRow, box: BoxRow, printed: boolean) {
  const verifier = claimName[req.补打凭据号]?.trim() || req.接班核对人 || ''
  const result = await verifyBox(req.补打凭据号, box.箱序号, printed, verifier)
  notify(result.message, result.ok)
  if (result.ok) await reload()
}

async function submitClaim(req: RecoveryRow) {
  const verifier = claimName[req.补打凭据号]?.trim() || ''
  const result = await claimVerification(req.补打凭据号, verifier)
  notify(result.message, result.ok)
  if (result.ok) await reload()
}

async function submitAdjust(req: RecoveryRow) {
  const value = adjustValue[req.补打凭据号]
  if (value === undefined || Number.isNaN(value)) {
    notify('请填写剩余数量', false)
    return
  }
  const result = await adjustRemaining(req.补打凭据号, value)
  notify(result.message, result.ok)
  if (result.ok) await reload()
}

async function submitTraceOrigin(traceCode: string) {
  try {
    const origin = await fetchTraceCodeOrigin(traceCode)
    notify(
      `溯源码 ${traceCode} 最初归属批次 ${origin.最初产品批次}，占用 ${origin.占用次数} 次（重复恢复不新占码）`,
      origin.ok,
    )
  } catch (error) {
    notify(error instanceof Error ? error.message : '反查失败', false)
  }
}

async function submitRelease(item: ReleaseItem) {
  // 收获批次 id 与产品批次的对应关系由后端种子/登记保证，这里按批次找到对应收获批次
  const harvestList = await listEntries('harvest', { 产品批次: item.产品批次 })
  const target = harvestList.items[0]
  if (!target) {
    notify(`产品批次 ${item.产品批次} 没有对应的收获批次，无法确认放行`, false)
    return
  }
  const result = await confirmHarvestRelease(Number(target.id))
  notify(result.message, result.ok)
  if (result.ok) await reload()
}

onMounted(() => {
  reload().catch((error) =>
    notify(error instanceof Error ? error.message : '恢复台数据读取失败', false),
  )
})
</script>

<style scoped>
.recovery-panel,
.credential-card,
.release-panel {
  background: #fff;
  border: 1px solid #e4e7ed;
  border-radius: 10px;
  padding: 16px 18px;
  margin-bottom: 18px;
}

.recovery-form,
.inline-form {
  display: flex;
  gap: 12px;
  align-items: flex-end;
  flex-wrap: wrap;
}

.create-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 13px;
}

.create-field input,
.inline-form input {
  padding: 7px 10px;
  border: 1px solid #dcdfe6;
  border-radius: 6px;
  min-width: 160px;
}

.credential-card {
  border-left: 4px solid #409eff;
}

.credential-card[data-status='待核'] {
  border-left-color: #e6a23c;
}

.credential-head {
  display: flex;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 10px;
}

.credential-no {
  font-weight: 700;
  font-size: 15px;
  margin-right: 10px;
}

.credential-meta {
  display: flex;
  gap: 16px;
  font-size: 13px;
  color: #606266;
  flex-wrap: wrap;
}

.credential-summary {
  display: flex;
  gap: 18px;
  align-items: center;
  margin-bottom: 12px;
  font-size: 14px;
  flex-wrap: wrap;
}

.credential-actions {
  display: flex;
  gap: 18px;
  flex-wrap: wrap;
  margin-top: 12px;
  align-items: center;
}

.badge {
  display: inline-block;
  padding: 2px 9px;
  border-radius: 10px;
  font-size: 12px;
}

.badge-pending {
  background: #fdf6ec;
  color: #e6a23c;
  border: 1px solid #f5dab1;
}

.badge-ok {
  background: #f0f9eb;
  color: #67c23a;
  border: 1px solid #c2e7b0;
}

.badge-missing {
  background: #fef0f0;
  color: #f56c6c;
  border: 1px solid #fbc4c4;
}

.badge-closed {
  background: #f4f4f5;
  color: #909399;
  border: 1px solid #e9e9eb;
}

.text-ok {
  color: #67c23a;
  font-weight: 600;
}

.text-pending {
  color: #e6a23c;
  font-weight: 700;
}

.notice {
  padding: 10px 14px;
  border-radius: 8px;
  margin-bottom: 14px;
  font-size: 14px;
}

.notice-ok {
  background: #f0f9eb;
  color: #529b2e;
  border: 1px solid #c2e7b0;
}

.notice-err {
  background: #fef0f0;
  color: #c45656;
  border: 1px solid #fbc4c4;
}

.hint {
  margin-top: 10px;
  font-size: 12px;
  color: #909399;
}

.muted {
  color: #c0c4cc;
  font-size: 13px;
}
</style>
