<template>
  <section class="page attachment-page" data-testid="attachment-slips-page">
    <header class="page-head">
      <div>
        <h2>观测附件单</h2>
        <p class="page-desc">
          按登记清单逐件收件并生成上传回执；断线刷新后仍从原单接续，已收部分持久保留。
          同名更正走独立更正提交，不会顶替原单余件；收齐结果同步实验结论证据台账。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="create-slip" type="button" @click="openCreate()">
          登记观测附件清单
        </button>
      </div>
    </header>

    <p v-if="errorMessage" class="error-text" role="alert">{{ errorMessage }}</p>

    <!-- ============================ 附件单列表 ============================ -->
    <div v-if="!detail" class="table-scroll">
      <table class="data-table">
        <thead>
          <tr>
            <th>附件单号</th>
            <th>原观测</th>
            <th>关联结论</th>
            <th>收件进度</th>
            <th>状态</th>
            <th>最新证据</th>
            <th>登记人 / 时间</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="slip in slips"
            :key="slip.id"
            :data-testid="`slip-row-${slip.id}`"
            :data-status="slip.status"
          >
            <td><strong>{{ slip.slip_no }}</strong></td>
            <td>#{{ slip.observation_id }} {{ slip.observation_snapshot?.['观测指标'] ?? '—' }}</td>
            <td>{{ slip.conclusion_no || '未关联' }}</td>
            <td>
              <span :data-testid="`progress-${slip.id}`">{{ slip.received_count }} / {{ slip.item_count }}</span>
              <div class="mini-progress"><i :style="{ width: `${(slip.received_count / Math.max(slip.item_count, 1)) * 100}%` }"></i></div>
            </td>
            <td><span class="badge" :class="statusClass(slip.status)">{{ slip.status }}</span></td>
            <td>
              <template v-if="slip.package">{{ slip.package.package_no }} · v{{ slip.package.version }} · {{ slip.package.kind }}</template>
              <span v-else class="muted">未收齐</span>
            </td>
            <td>{{ slip.registered_by }}<br /><span class="muted">{{ slip.created_at }}</span></td>
            <td class="row-actions">
              <button class="link" type="button" :data-testid="`open-slip-${slip.id}`" @click="openDetail(slip.id)">
                打开原单 / 续收
              </button>
            </td>
          </tr>
          <tr v-if="!slips.length">
            <td colspan="8" class="empty-state">暂无观测附件单，点击右上角「登记观测附件清单」开始</td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- ============================ 原单详情与续收 ============================ -->
    <div v-else class="slip-detail" data-testid="slip-detail">
      <div class="detail-head card">
        <div class="detail-title">
          <button class="btn ghost back-btn" type="button" data-testid="back-to-slip-list" @click="backToList">
            ← 返回附件单列表
          </button>
          <div>
            <h3>
              <span data-testid="detail-slip-no">{{ detail.slip_no }}</span>
              <span class="badge" :class="statusClass(detail.status)" data-testid="detail-status">{{ detail.status }}</span>
            </h3>
            <p class="muted">{{ detail.title }}</p>
            <p class="muted">
              原观测 #{{ detail.observation_id }}：{{ detail.observation_snapshot?.['观测时间'] }}
              · {{ detail.observation_snapshot?.['观测指标'] }}
              · {{ detail.observation_snapshot?.['测量数值'] }}
              ｜ 关联结论：{{ detail.conclusion_no || '未关联（可在登记时选择）' }}
              ｜ 登记人：{{ detail.registered_by }}
            </p>
          </div>
        </div>
        <div class="detail-actions">
          <label class="actor-inline">
            <span>本次经办人</span>
            <input v-model="uploadActor" data-testid="upload-actor" />
          </label>
          <button class="btn" type="button" data-testid="refresh-slip" :disabled="detailLoading" @click="refreshDetail">
            刷新恢复原单
          </button>
          <button class="btn primary" type="button" data-testid="complete-slip" :disabled="completing" @click="completeAll">
            {{ completing ? '同步中…' : '收齐并同步证据台账' }}
          </button>
        </div>
      </div>

      <div class="progress-card card" data-testid="slip-progress-card">
        <div class="progress-label">
          <strong>清单收件进度：{{ detail.received_count }} / {{ detail.item_count }}</strong>
          <span v-if="detail.status === '已收齐'" class="ok-text" data-testid="package-ready">
            附件已收齐，完整证据 {{ detail.package?.package_no ?? '' }} 已同步结论证据台账
          </span>
          <span v-else class="muted">断线后可随时刷新，从未收件槽位继续</span>
        </div>
        <div class="progress-track">
          <div
            class="progress-fill"
            :style="{ width: `${(detail.received_count / Math.max(detail.item_count, 1)) * 100}%` }"
          ></div>
        </div>
      </div>

      <!-- 登记清单与逐件收件 -->
      <div class="card">
        <h4>登记附件清单（原单槽位）</h4>
        <div class="table-scroll">
          <table class="data-table slot-table">
            <thead>
              <tr>
                <th>序号</th><th>登记名称</th><th>状态</th><th>上传回执</th><th>收件人 / 时间</th><th>续收操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="slot in detail.items" :key="slot.slot_id" :data-testid="`slot-row-${slot.slot_id}`">
                <td>{{ slot.seq }}</td>
                <td>
                  <strong :data-testid="`slot-name-${slot.slot_id}`">{{ slot.name }}</strong>
                  <div v-if="slot.note" class="muted">{{ slot.note }}</div>
                  <div v-if="slot.sha256" class="hash muted">sha256 {{ slot.sha256.slice(0, 16) }}…</div>
                </td>
                <td>
                  <span class="badge" :class="slot.status === '已收件' ? 'ok' : 'pending'" :data-testid="`slot-state-${slot.slot_id}`">
                    {{ slot.status }}
                  </span>
                </td>
                <td>
                  <template v-if="slot.receipt">
                    <button class="link" type="button" :data-testid="`receipt-view-${slot.receipt.id}`" @click="previewReceipt(slot)">
                      {{ slot.receipt.receipt_no }}
                    </button>
                    <div class="muted">{{ slot.receipt.filename }}</div>
                  </template>
                  <span v-else class="muted">—</span>
                </td>
                <td>
                  <template v-if="slot.receipt">{{ slot.receipt.actor }}<br /><span class="muted">{{ slot.receipt.created_at }}</span></template>
                  <span v-else class="muted">—</span>
                </td>
                <td class="slot-upload-cell">
                  <template v-if="slot.status !== '已收件'">
                    <input
                      type="file"
                      :data-testid="`slot-file-${slot.slot_id}`"
                      @change="onSlotFileChange(slot.slot_id, $event)"
                    />
                    <button
                      class="btn primary small"
                      type="button"
                      :data-testid="`slot-upload-${slot.slot_id}`"
                      :disabled="uploadingSlot === slot.slot_id"
                      @click="uploadSlot(slot)"
                    >
                      {{ uploadingSlot === slot.slot_id ? '收件中…' : '上传此件取回执' }}
                    </button>
                    <p v-if="slotAcks[slot.slot_id]" class="ok-text slot-msg" data-testid="slot-ack">{{ slotAcks[slot.slot_id] }}</p>
                    <p v-if="slotErrors[slot.slot_id]" class="error-text slot-msg" role="alert">{{ slotErrors[slot.slot_id] }}</p>
                  </template>
                  <span v-else class="muted">已持久保留在原单</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <!-- 同名更正提交（独立通道） -->
      <div class="card correction-card" data-testid="correction-section">
        <h4>同名更正附件提交（独立收件，不并入原单余件）</h4>
        <p class="muted">
          另一位经办人可为同一条观测提交同名更正附件；系统每次核对原观测与本次内容并留存，
          但不会替换本单任何登记槽位。审核后的「补交更正版」可在下方证据包中生成新版本。
        </p>
        <form class="correction-form" data-testid="correction-form" @submit.prevent="submitCorrection">
          <label class="create-field">
            <span>提交人</span>
            <input v-model="corrActor" data-testid="correction-actor" />
          </label>
          <label class="create-field grow">
            <span>更正说明</span>
            <input v-model="corrReason" data-testid="correction-reason" placeholder="例如：同名附件更正" />
          </label>
          <label class="create-field grow">
            <span>更正文件（可与原登记同名）</span>
            <input type="file" data-testid="correction-file" @change="onCorrectionFileChange" />
          </label>
          <button class="btn primary" type="submit" data-testid="submit-correction" :disabled="submittingCorr">
            {{ submittingCorr ? '提交中…' : '提交更正附件' }}
          </button>
        </form>
        <p v-if="corrError" class="error-text" role="alert">{{ corrError }}</p>

        <div v-if="corrections.length" class="correction-list">
          <article
            v-for="corr in corrections"
            :key="corr.id"
            class="correction-item"
            :data-testid="`correction-${corr.id}`"
          >
            <div class="correction-head">
              <strong>{{ corr.correction_no }}</strong>
              <span class="badge correction">更正提交</span>
              <span>{{ corr.actor }} · {{ corr.created_at }}</span>
              <span class="muted">{{ corr.reason }}</span>
            </div>
            <ul class="overlap-notes">
              <li v-for="(note, i) in corr.overlap_notes" :key="i" class="warn-text">{{ note }}</li>
            </ul>
            <div class="correction-files">
              <button
                v-for="(f, i) in corr.files"
                :key="`${f.file_id}-${i}`"
                class="link"
                type="button"
                :data-testid="`correction-view-${corr.id}-${i}`"
                @click="previewCorrection(corr, f, i)"
              >
                查看 {{ f.filename }}（{{ f.size }} B）
              </button>
            </div>
          </article>
        </div>
        <p v-else class="muted">该观测暂无更正提交。</p>
      </div>

      <!-- 证据包版本 -->
      <div class="card">
        <h4>完整证据包与版本</h4>
        <div v-if="packages.length" class="package-list">
          <article v-for="pkg in packages" :key="pkg.id" class="package-item" :data-testid="`package-${pkg.id}`">
            <div class="package-head">
              <strong>{{ pkg.package_no }}</strong>
              <span class="badge" :class="pkg.kind === '更正版' ? 'correction' : 'ok'">v{{ pkg.version }} · {{ pkg.kind }}</span>
              <span class="muted">{{ pkg.built_at }} · {{ pkg.file_count }} 件</span>
              <span class="package-actions">
                <button class="btn small" type="button" :data-testid="`package-view-${pkg.id}`" @click="viewPackage(pkg)">
                  打开证据
                </button>
                <button
                  class="btn small primary"
                  type="button"
                  :data-testid="`revise-package-${pkg.id}`"
                  @click="openRevise(pkg)"
                >
                  补交更正版
                </button>
              </span>
            </div>
            <ul class="package-files">
              <li v-for="(f, i) in pkg.files" :key="`${f.file_id}-${i}`">
                <span>{{ f.name }} / {{ f.filename }}</span>
                <span class="muted">{{ f.sha256?.slice(0, 12) }}… · {{ f.size }} B</span>
              </li>
            </ul>
          </article>
        </div>
        <p v-else class="muted">清单全部收件后才会生成唯一完整证据包；重复完成不会生成第二份。</p>
      </div>

      <!-- 原单事件留痕 -->
      <div class="card">
        <h4>原单收件与核对记录</h4>
        <ol class="event-list" data-testid="slip-events">
          <li v-for="(evt, i) in detail.events ?? []" :key="i">
            <span class="muted">{{ evt.at }}</span>
            <strong>{{ evt.type }}</strong>
            <span>{{ evt.actor }}</span>
            <span>{{ evt.detail }}</span>
          </li>
        </ol>
      </div>
    </div>

    <!-- ============================ 登记弹窗 ============================ -->
    <div v-if="showCreate" class="modal-backdrop" data-testid="create-slip-modal" @click.self="showCreate = false">
      <form class="modal" data-testid="create-slip-form" @submit.prevent="submitCreate">
        <h3>登记观测附件清单（附件单）</h3>
        <label class="create-field">
          <span>原观测 *</span>
          <select v-model="createForm.observation_id" data-testid="create-slip-observation" required>
            <option value="" disabled>请选择要附证的观测记录</option>
            <option v-for="obs in observations" :key="String(obs.id)" :value="String(obs.id)">
              #{{ obs.id }} {{ obs['观测时间'] }} · {{ obs['观测指标'] }} · {{ obs['测量数值'] }}
            </option>
          </select>
        </label>
        <label class="create-field">
          <span>关联实验结论（收齐后同步证据台账）</span>
          <select v-model="createForm.conclusion_id" data-testid="create-slip-conclusion">
            <option value="">暂不关联</option>
            <option v-for="conc in conclusions" :key="String(conc.id)" :value="String(conc.id)">
              #{{ conc.id }} {{ conc['结论编号'] }} · {{ conc['结论摘要'] }}
            </option>
          </select>
        </label>
        <div class="create-grid">
          <label class="create-field">
            <span>单据标题</span>
            <input v-model="createForm.title" data-testid="create-slip-title" placeholder="例如：某观测两件附件清单" />
          </label>
          <label class="create-field">
            <span>登记经办人</span>
            <input v-model="createForm.registered_by" data-testid="create-slip-actor" />
          </label>
        </div>

        <div class="manifest-editor">
          <span class="manifest-title">登记附件名称（按清单逐件收件，至少一件）</span>
          <div v-for="(_, index) in manifestNames" :key="index" class="manifest-row">
            <span class="manifest-seq">第 {{ index + 1 }} 件</span>
            <input
              v-model="manifestNames[index]"
              :data-testid="`manifest-name-${index}`"
              :placeholder="`附件 ${index + 1} 的登记名称，例如 观测原图-甲.txt`"
              required
            />
            <button
              v-if="manifestNames.length > 1"
              class="btn ghost small"
              type="button"
              :data-testid="`manifest-remove-${index}`"
              @click="removeManifestRow(index)"
            >
              删除
            </button>
          </div>
          <button class="btn" type="button" data-testid="add-manifest" @click="addManifestRow">+ 添加一件</button>
        </div>

        <p v-if="createError" class="error-text" role="alert">{{ createError }}</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" type="submit" data-testid="submit-create-slip" :disabled="creating">
            {{ creating ? '登记中…' : '登记附件单' }}
          </button>
        </div>
      </form>
    </div>

    <FilePreviewModal
      :open="previewOpen"
      :title="previewTitle"
      :items="previewItems"
      @close="previewOpen = false"
    />
    <RevisePackageModal
      :open="reviseOpen"
      :package-id="reviseTarget?.id ?? 0"
      :package-no="reviseTarget?.package_no ?? ''"
      :observation-id="detail?.observation_id ?? 0"
      @close="reviseOpen = false"
      @done="onReviseDone"
    />
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import FilePreviewModal, { type PreviewItem } from '@/components/FilePreviewModal.vue'
import RevisePackageModal from '@/components/RevisePackageModal.vue'
import type { EntryRow } from '@/data/types'
import {
  completeSlip,
  createSlip,
  fileToBase64,
  getObservationSlip,
  getPackage,
  getSlip,
  listCorrections,
  listPackages,
  listSlips,
  listConclusionRows,
  listObservationRows,
  receivePart,
  submitCorrection as submitCorrectionApi,
  contentUrls,
  type AttachmentSlip,
  type AttFile,
  type Correction,
  type EvidencePackage,
  type Slot,
} from '@/api/attachments'

const route = useRoute()
const router = useRouter()

const slips = ref<AttachmentSlip[]>([])
const observations = ref<EntryRow[]>([])
const conclusions = ref<EntryRow[]>([])
const errorMessage = ref('')

const showCreate = ref(false)
const creating = ref(false)
const createError = ref('')
const createForm = ref({ observation_id: '', conclusion_id: '', title: '', registered_by: '结论经办人' })
const manifestNames = ref<string[]>(['', ''])

const detail = ref<AttachmentSlip | null>(null)
const detailLoading = ref(false)
const completing = ref(false)
const uploadActor = ref('结论经办人')
const slotFiles = ref<Record<string, File | null>>({})
const uploadingSlot = ref<string | null>(null)
const slotAcks = ref<Record<string, string>>({})
const slotErrors = ref<Record<string, string>>({})

const corrections = ref<Correction[]>([])
const corrActor = ref('另一个人')
const corrReason = ref('同名更正附件')
const corrFile = ref<File | null>(null)
const submittingCorr = ref(false)
const corrError = ref('')

const packages = ref<EvidencePackage[]>([])

const previewOpen = ref(false)
const previewTitle = ref('证据文件预览')
const previewItems = ref<PreviewItem[]>([])

const reviseOpen = ref(false)
const reviseTarget = ref<EvidencePackage | null>(null)

function statusClass(status: string): string {
  if (status === '已收齐' || status === '已收件' || status === '已确认') return 'ok'
  if (status === '收件中' || status === '待收件') return 'pending'
  return 'muted-badge'
}

async function loadBase() {
  errorMessage.value = ''
  try {
    const [slipItems, obsRows, concRows] = await Promise.all([
      listSlips(),
      listObservationRows(),
      listConclusionRows(),
    ])
    slips.value = slipItems
    observations.value = obsRows
    conclusions.value = concRows
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '附件单数据读取失败'
  }
}

function openCreate(prefillObservation?: number | string) {
  createForm.value = {
    observation_id: prefillObservation ? String(prefillObservation) : '',
    conclusion_id: '',
    title: '',
    registered_by: '结论经办人',
  }
  manifestNames.value = ['', '']
  createError.value = ''
  showCreate.value = true
}

function addManifestRow() {
  manifestNames.value.push('')
}

function removeManifestRow(index: number) {
  manifestNames.value = manifestNames.value.filter((_, i) => i !== index)
}

async function submitCreate() {
  createError.value = ''
  const names = manifestNames.value.map((n) => n.trim()).filter(Boolean)
  if (!createForm.value.observation_id) {
    createError.value = '请选择原观测记录'
    return
  }
  if (!names.length) {
    createError.value = '请至少登记一件附件名称'
    return
  }
  creating.value = true
  try {
    const result = await createSlip({
      observation_id: createForm.value.observation_id,
      items: names,
      conclusion_id: createForm.value.conclusion_id || null,
      registered_by: createForm.value.registered_by || '结论经办人',
      title: createForm.value.title || undefined,
    })
    if (!result.ok || !result.slip) throw new Error(result.message || '附件单登记失败')
    showCreate.value = false
    await loadBase()
    await openDetail(result.slip.id)
  } catch (error) {
    createError.value = error instanceof Error ? error.message : '附件单登记失败'
  } finally {
    creating.value = false
  }
}

async function openDetail(id: number | string) {
  detailLoading.value = true
  errorMessage.value = ''
  try {
    const slip = await getSlip(id)
    detail.value = slip
    uploadActor.value = slip.registered_by || '结论经办人'
    slotFiles.value = {}
    slotAcks.value = {}
    slotErrors.value = {}
    await Promise.all([loadCorrections(slip.observation_id), loadPackages(slip.id)])
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '附件单读取失败'
  } finally {
    detailLoading.value = false
  }
}

async function loadCorrections(observationId: number | string) {
  try {
    corrections.value = await listCorrections(observationId)
  } catch {
    corrections.value = []
  }
}

async function loadPackages(slipId: number | string) {
  packages.value = await listPackages({ slip_id: slipId })
}

async function refreshDetail() {
  if (!detail.value) return
  await openDetail(detail.value.id)
  await loadBase()
}

function backToList() {
  detail.value = null
  corrections.value = []
  packages.value = []
  void loadBase()
  if (route.query.observation_id || route.params.slipId) {
    void router.replace({ path: '/attachment-slips' })
  }
}

function onSlotFileChange(slotId: string, event: Event) {
  const target = event.target as HTMLInputElement
  slotFiles.value[slotId] = target.files?.[0] ?? null
  slotErrors.value[slotId] = ''
  slotAcks.value[slotId] = ''
}

async function uploadSlot(slot: Slot) {
  const file = slotFiles.value[slot.slot_id]
  if (!file) {
    slotErrors.value[slot.slot_id] = '请先选择该槽位对应的附件文件'
    return
  }
  if (!detail.value) return
  uploadingSlot.value = slot.slot_id
  slotErrors.value[slot.slot_id] = ''
  try {
    const content_base64 = await fileToBase64(file)
    const result = await receivePart(detail.value.id, {
      slot_id: slot.slot_id,
      filename: file.name,
      content_base64,
      actor: uploadActor.value || detail.value.registered_by,
      // 同一次提交（同名同大小的重试）复用幂等键，服务端只回原回执，不生成第二份附件。
      idempotency_key: `${detail.value.id}-${slot.slot_id}-${file.name}-${file.size}`,
    })
    if (!result.ok) throw new Error(result.message || '收件失败')
    slotAcks.value[slot.slot_id] = result.message || '附件收件成功，已生成上传回执'
    slotFiles.value[slot.slot_id] = null
    const input = document.querySelector<HTMLInputElement>(
      `[data-testid="slot-file-${slot.slot_id}"]`,
    )
    if (input) input.value = ''
    await refreshDetail()
  } catch (error) {
    slotErrors.value[slot.slot_id] = error instanceof Error ? error.message : '收件失败'
  } finally {
    uploadingSlot.value = null
  }
}

async function completeAll() {
  if (!detail.value) return
  completing.value = true
  errorMessage.value = ''
  try {
    const result = await completeSlip(detail.value.id, uploadActor.value)
    if (!result.ok) throw new Error(result.message || '收齐同步失败')
    await refreshDetail()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '收齐同步失败'
  } finally {
    completing.value = false
  }
}

function onCorrectionFileChange(event: Event) {
  const target = event.target as HTMLInputElement
  corrFile.value = target.files?.[0] ?? null
  corrError.value = ''
}

async function submitCorrection() {
  if (!detail.value) return
  if (!corrFile.value) {
    corrError.value = '请选择要提交的更正文件'
    return
  }
  submittingCorr.value = true
  corrError.value = ''
  try {
    const content_base64 = await fileToBase64(corrFile.value)
    const result = await submitCorrectionApi({
      observation_id: detail.value.observation_id,
      actor: corrActor.value || '另一个人',
      reason: corrReason.value,
      files: [{ filename: corrFile.value.name, content_base64 }],
    })
    if (!result.ok) throw new Error(result.message || '更正提交失败')
    corrFile.value = null
    const input = document.querySelector<HTMLInputElement>('[data-testid="correction-file"]')
    if (input) input.value = ''
    await refreshDetail()
  } catch (error) {
    corrError.value = error instanceof Error ? error.message : '更正提交失败'
  } finally {
    submittingCorr.value = false
  }
}

function openPreview(title: string, items: PreviewItem[]) {
  previewTitle.value = title
  previewItems.value = items
  previewOpen.value = true
}

function previewReceipt(slot: Slot) {
  if (!slot.receipt) return
  openPreview(`上传回执 ${slot.receipt.receipt_no}`, [{
    name: slot.receipt.filename || slot.name,
    url: contentUrls.receipt(slot.receipt.id),
    contentType: slot.receipt.content_type,
    sha256: slot.receipt.sha256,
    size: slot.receipt.size,
  }])
}

function previewCorrection(corr: Correction, file: AttFile, index: number) {
  const ref = file.file_id ?? String(index + 1)
  openPreview(`更正提交 ${corr.correction_no}`, [{
    name: file.filename || file.name,
    url: contentUrls.correctionFile(corr.id, ref),
    contentType: file.content_type,
    sha256: file.sha256,
    size: file.size,
  }])
}

async function viewPackage(pkg: EvidencePackage) {
  try {
    const full = await getPackage(pkg.id)
    openPreview(`${full.package_no} · v${full.version} · ${full.kind}`, full.files.map((f) => ({
      name: `${f.name}（${f.filename}）`,
      contentBase64: f.content_base64,
      contentType: f.content_type,
      sha256: f.sha256,
      size: f.size,
    })))
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '证据读取失败'
  }
}

function openRevise(pkg: EvidencePackage) {
  reviseTarget.value = pkg
  reviseOpen.value = true
}

async function onReviseDone() {
  reviseOpen.value = false
  if (detail.value) await refreshDetail()
}

onMounted(async () => {
  await loadBase()
  const paramSlip = route.params.slipId
  if (paramSlip) {
    await openDetail(String(paramSlip))
    return
  }
  const obsQuery = route.query.observation_id
  if (obsQuery) {
    const obsId = Number(obsQuery)
    const existing = await getObservationSlip(obsId).catch(() => null)
    if (existing) await openDetail(existing.id)
    else openCreate(obsId)
  }
})
</script>

<style scoped>
.muted { color: var(--muted, #50665e); font-size: 12px; }
.ok-text { color: #15803d; font-size: 12px; }
.warn-text { color: #b45309; font-size: 12px; }
.error-text { color: #b42318; font-size: 13px; }
.card { background: #fff; border: 1px solid var(--border, #cfdbd5); border-radius: 10px; padding: 16px; margin-bottom: 14px; }
.card h4 { margin: 0 0 10px; font-size: 15px; }
.badge { display: inline-block; padding: 2px 10px; border-radius: 999px; font-size: 12px; border: 1px solid var(--border, #cfdbd5); background: #f1f5f9; color: #334155; white-space: nowrap; }
.badge.ok { background: #e7f6ec; border-color: #b7e0c2; color: #166534; }
.badge.pending { background: #fff7e6; border-color: #f0d9a8; color: #92600a; }
.badge.correction { background: #eef2ff; border-color: #c7d2fe; color: #3730a3; }
.badge.muted-badge { background: #f1f5f9; }
.mini-progress { width: 90px; height: 6px; background: #e6ede7; border-radius: 4px; margin-top: 4px; overflow: hidden; }
.mini-progress i { display: block; height: 100%; background: #175849; }
.detail-head { display: flex; justify-content: space-between; gap: 16px; flex-wrap: wrap; align-items: flex-start; }
.detail-title { display: flex; gap: 12px; align-items: flex-start; }
.back-btn { min-height: 32px; padding: 4px 10px; font-size: 12px; white-space: nowrap; }
.detail-title h3 { margin: 0 0 6px; font-size: 20px; display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.detail-title p { margin: 2px 0; }
.detail-actions { display: flex; gap: 10px; align-items: flex-end; flex-wrap: wrap; }
.actor-inline { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted, #50665e); }
.actor-inline input { border: 1px solid #9eafa4; border-radius: 6px; padding: 7px 9px; font: inherit; min-width: 130px; }
.progress-label { display: flex; justify-content: space-between; gap: 12px; flex-wrap: wrap; margin-bottom: 8px; font-size: 14px; }
.progress-track { height: 12px; background: #e6ede7; border-radius: 8px; overflow: hidden; }
.progress-fill { height: 100%; background: linear-gradient(90deg, #175849, #2f8f6b); transition: width .3s; }
.slot-table td { vertical-align: top; }
.hash { word-break: break-all; max-width: 220px; }
.slot-upload-cell { display: flex; flex-direction: column; gap: 6px; align-items: flex-start; min-width: 220px; }
.slot-upload-cell input[type='file'] { font-size: 12px; max-width: 220px; }
.btn.small { min-height: 32px; padding: 4px 10px; font-size: 12px; }
.slot-msg { margin: 0; max-width: 260px; }
.correction-form { display: flex; gap: 12px; align-items: flex-end; flex-wrap: wrap; }
.correction-form .grow { flex: 1; min-width: 180px; }
.correction-form input[type='file'] { font-size: 12px; }
.correction-list { margin-top: 14px; display: flex; flex-direction: column; gap: 10px; }
.correction-item { border: 1px dashed #c7d2fe; background: #f8faff; border-radius: 8px; padding: 10px 12px; }
.correction-head { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; font-size: 13px; }
.overlap-notes { margin: 8px 0; padding-left: 18px; display: flex; flex-direction: column; gap: 2px; }
.correction-files { display: flex; gap: 14px; flex-wrap: wrap; }
.package-list { display: flex; flex-direction: column; gap: 10px; }
.package-item { border: 1px solid var(--border, #cfdbd5); border-radius: 8px; padding: 10px 12px; background: #fafcfb; }
.package-head { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; font-size: 13px; }
.package-actions { margin-left: auto; display: flex; gap: 8px; }
.package-files { margin: 8px 0 0; padding: 0; list-style: none; display: flex; flex-direction: column; gap: 4px; }
.package-files li { display: flex; justify-content: space-between; gap: 12px; font-size: 12px; border-top: 1px solid #eef2ef; padding-top: 4px; }
.event-list { margin: 0; padding-left: 0; list-style: none; display: flex; flex-direction: column; gap: 6px; }
.event-list li { display: grid; grid-template-columns: 150px 110px 110px 1fr; gap: 8px; font-size: 12px; border-bottom: 1px solid #f0f2f5; padding-bottom: 6px; }
.create-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.manifest-editor { border: 1px solid var(--border, #cfdbd5); border-radius: 8px; padding: 12px; margin-bottom: 12px; background: #fafcfb; }
.manifest-title { display: block; font-size: 13px; font-weight: 600; margin-bottom: 10px; }
.manifest-row { display: flex; gap: 8px; align-items: center; margin-bottom: 8px; }
.manifest-seq { font-size: 12px; color: var(--muted, #50665e); white-space: nowrap; width: 52px; }
.manifest-row input { flex: 1; border: 1px solid #9eafa4; border-radius: 6px; padding: 8px; font: inherit; }
.modal select { width: 100%; border: 1px solid #9eafa4; border-radius: 6px; padding: 8px; font: inherit; background: #fff; }
@media (max-width: 720px) {
  .event-list li { grid-template-columns: 1fr; }
  .create-grid { grid-template-columns: 1fr; }
  .package-actions { margin-left: 0; }
}
</style>
