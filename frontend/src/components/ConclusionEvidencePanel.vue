<template>
  <section class="conclusion-evidence-panel" data-testid="conclusion-evidence-panel">
    <div class="panel-head">
      <div>
        <h3>结论证据台账（观测附件）</h3>
        <p class="muted">
          观测附件单收齐后自动同步到这里；结论审核只能使用完整证据，审核时固化采用快照，
          此后补交更正版仍可打开原审核记录采用的旧证据。
        </p>
      </div>
      <button class="btn" type="button" data-testid="evidence-refresh" @click="loadSummary">刷新台账</button>
    </div>

    <p v-if="summaryError" class="error-text" role="alert">{{ summaryError }}</p>

    <div class="table-scroll">
      <table class="data-table">
        <thead>
          <tr>
            <th>结论编号</th>
            <th>关联方案</th>
            <th>台账附件单</th>
            <th>台账最新证据</th>
            <th>审核采用</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="conc in conclusions" :key="String(conc.id)" :data-testid="`evidence-row-${conc.id}`">
            <td><strong>{{ conc['结论编号'] }}</strong></td>
            <td>{{ conc['关联方案'] ?? '—' }}</td>
            <td>{{ ledgerOf(Number(conc.id)).length }} 张</td>
            <td>
              <template v-if="latestPackageOf(Number(conc.id))">
                {{ latestPackageOf(Number(conc.id))?.package_no }} · v{{ latestPackageOf(Number(conc.id))?.version }}
                · {{ latestPackageOf(Number(conc.id))?.kind }}
              </template>
              <span v-else class="muted">暂无完整证据</span>
            </td>
            <td>
              <template v-if="adoptionOf(Number(conc.id))">
                <span class="badge ok" :data-testid="`adopted-badge-${conc.id}`">
                  {{ adoptionOf(Number(conc.id))?.adoption_no }} · v{{ adoptionOf(Number(conc.id))?.version }}
                </span>
              </template>
              <span v-else class="muted">未审核采用</span>
            </td>
            <td class="row-actions">
              <button
                class="link"
                type="button"
                :data-testid="`evidence-open-${conc.id}`"
                @click="openModal(Number(conc.id))"
              >
                核对证据并审核
              </button>
            </td>
          </tr>
          <tr v-if="!conclusions.length">
            <td colspan="6" class="empty-state">暂无实验结论</td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- ====================== 证据核对 / 审核弹窗 ====================== -->
    <div
      v-if="modalId !== null"
      class="modal-backdrop"
      data-testid="conclusion-evidence-modal"
      @click.self="closeModal"
    >
      <div class="modal evidence-modal" role="dialog" aria-label="结论证据台账与审核">
        <header class="modal-head">
          <h3>
            证据台账 · {{ evidence?.conclusion['结论编号'] ?? `结论 ${modalId}` }}
            <span v-if="evidence" class="badge" :class="evidence.conclusion.status === '已确认' ? 'ok' : 'pending'">
              {{ evidence.conclusion.status }}
            </span>
          </h3>
          <button class="btn ghost" type="button" data-testid="evidence-modal-close" @click="closeModal">关闭</button>
        </header>

        <p v-if="modalLoading" class="muted" role="status">正在读取证据台账…</p>
        <p v-else-if="modalError" class="error-text" role="alert">{{ modalError }}</p>

        <template v-else-if="evidence">
          <!-- 门禁状态 -->
          <div
            class="gate-banner"
            :class="evidence.ready ? 'gate-ok' : 'gate-block'"
            data-testid="evidence-gate"
          >
            <template v-if="evidence.ready">✓ 关联观测附件已全部收齐，可执行结论审核（仅使用完整证据）。</template>
            <template v-else>
              <strong>结论审核只能使用完整证据，当前尚不能审核：</strong>
              <ul data-testid="evidence-blocked">
                <li v-for="(reason, i) in evidence.blocked_reasons" :key="i">{{ reason }}</li>
              </ul>
            </template>
          </div>

          <!-- 台账条目 -->
          <section v-for="entry in evidence.ledger" :key="entry.id" class="ledger-entry" :data-testid="`ledger-entry-${entry.id}`">
            <div class="ledger-head">
              <strong>{{ entry.ledger_no }} · {{ entry.slip_no }}</strong>
              <span class="muted">观测 #{{ entry.observation_id }} · 收件 {{ entry.received_count }}/{{ entry.item_count }}</span>
              <span v-if="entry.current_package" class="badge ok">
                当前 {{ entry.current_package.package_no }} · v{{ entry.current_package.version }} · {{ entry.current_package.kind }}
              </span>
              <button
                v-if="entry.current_package"
                class="btn small"
                type="button"
                :data-testid="`evidence-view-package-${entry.current_package.id}`"
                @click="viewPackage(entry.current_package!)"
              >
                核对并打开证据文件
              </button>
              <button
                v-if="entry.current_package"
                class="btn small primary"
                type="button"
                :data-testid="`conclusion-revise-${entry.current_package.id}`"
                @click="openRevise(entry.current_package!, entry.observation_id)"
              >
                补交更正版
              </button>
            </div>
            <ul class="ledger-files">
              <li v-for="f in entry.current_package?.files ?? []" :key="`${f.file_id}-${f.name}`">
                <span>{{ f.name }}（{{ f.filename }}）</span>
                <span class="muted">{{ f.size }} B · {{ f.sha256?.slice(0, 12) }}…</span>
              </li>
            </ul>
            <details class="ledger-history">
              <summary>台账同步记录（{{ entry.history.length }}）</summary>
              <ol>
                <li v-for="(h, i) in entry.history" :key="i">
                  <span class="muted">{{ h.at }}</span> {{ h.type }}：{{ h.detail }}
                </li>
              </ol>
            </details>
          </section>
          <p v-if="!evidence.ledger.length" class="muted">台账暂无收齐同步记录；请先在「观测附件单」登记并收齐附件。</p>

          <!-- 审核操作 -->
          <section class="audit-bar">
            <label class="actor-inline">
              <span>审核经办人</span>
              <input v-model="actor" data-testid="audit-actor" />
            </label>
            <button
              class="btn primary"
              type="button"
              data-testid="audit-conclusion"
              :disabled="auditing"
              @click="doAudit"
            >
              {{ auditing ? '审核中…' : '结论审核（采用完整证据）' }}
            </button>
          </section>
          <p v-if="auditMessage" class="audit-result" :class="auditOk ? 'ok-text' : 'error-text'" data-testid="audit-result" role="status">
            {{ auditMessage }}
          </p>

          <!-- 已采用快照：旧证据回查 -->
          <section v-for="adoption in evidence.adoptions" :key="adoption.id" class="adoption-card" :data-testid="`adopted-evidence-${adoption.id}`">
            <div class="adoption-head">
              <strong>已采用证据快照：{{ adoption.adoption_no }}</strong>
              <span class="badge ok">{{ adoption.package_no }} · v{{ adoption.version }} · {{ adoption.kind }}</span>
            </div>
            <p class="muted">
              审核人 {{ adoption.actor }} · 采用时间 {{ adoption.adopted_at }}。
              {{ adoption.note }}
            </p>
            <p v-if="hasNewerVersion(adoption)" class="warn-text" data-testid="newer-version-hint">
              台账此后已补交更新版本，但本结论审核采用的是 v{{ adoption.version }} 旧证据，快照内容不变，可随时回查。
            </p>
            <button class="btn primary" type="button" :data-testid="`open-adoption-${adoption.id}`" @click="viewAdoption(adoption)">
              打开原先采用的证据
            </button>
          </section>
        </template>
      </div>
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
      :observation-id="reviseObservationId"
      @close="reviseOpen = false"
      @done="onReviseDone"
    />
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import FilePreviewModal, { type PreviewItem } from '@/components/FilePreviewModal.vue'
import RevisePackageModal from '@/components/RevisePackageModal.vue'
import { runAction } from '@/api/backend-service'
import type { EntryRow } from '@/data/types'
import {
  getAdoption,
  getConclusionEvidence,
  getPackage,
  listConclusionRows,
  listLedger,
  listAdoptions,
  type Adoption,
  type EvidencePackage,
  type ConclusionEvidence,
  type LedgerEntry,
} from '@/api/attachments'

const emit = defineEmits<{ (e: 'changed'): void }>()

const conclusions = ref<EntryRow[]>([])
const ledger = ref<LedgerEntry[]>([])
const adoptions = ref<Adoption[]>([])
const summaryError = ref('')

const modalId = ref<number | null>(null)
const evidence = ref<ConclusionEvidence | null>(null)
const modalLoading = ref(false)
const modalError = ref('')
const actor = ref('结论经办人')
const auditing = ref(false)
const auditMessage = ref('')
const auditOk = ref(false)

const previewOpen = ref(false)
const previewTitle = ref('证据文件预览')
const previewItems = ref<PreviewItem[]>([])

const reviseOpen = ref(false)
const reviseTarget = ref<EvidencePackage | null>(null)
const reviseObservationId = ref<number | string>(0)

const ledgerByConclusion = computed(() => {
  const map = new Map<number, LedgerEntry[]>()
  for (const entry of ledger.value) {
    const list = map.get(entry.conclusion_id) ?? []
    list.push(entry)
    map.set(entry.conclusion_id, list)
  }
  return map
})

const adoptionByConclusion = computed(() => {
  const map = new Map<number, Adoption>()
  for (const adoption of adoptions.value) map.set(adoption.conclusion_id, adoption)
  return map
})

function ledgerOf(conclusionId: number): LedgerEntry[] {
  return ledgerByConclusion.value.get(conclusionId) ?? []
}

function latestPackageOf(conclusionId: number): EvidencePackage | null {
  const entries = ledgerOf(conclusionId)
  const withPkg = entries.filter((e) => e.current_package).map((e) => e.current_package as EvidencePackage)
  if (!withPkg.length) return null
  return withPkg.reduce((a, b) => (b.version > a.version ? b : a))
}

function adoptionOf(conclusionId: number): Adoption | undefined {
  return adoptionByConclusion.value.get(conclusionId)
}

async function loadSummary() {
  summaryError.value = ''
  try {
    const [concRows, ledgerItems, adoptionItems] = await Promise.all([
      listConclusionRows(),
      listLedger(),
      listAdoptions(),
    ])
    conclusions.value = concRows
    ledger.value = ledgerItems
    adoptions.value = adoptionItems
  } catch (error) {
    summaryError.value = error instanceof Error ? error.message : '证据台账读取失败'
  }
}

async function openModal(id: number) {
  modalId.value = id
  evidence.value = null
  modalError.value = ''
  auditMessage.value = ''
  auditOk.value = false
  actor.value = '结论经办人'
  modalLoading.value = true
  try {
    evidence.value = await getConclusionEvidence(id)
  } catch (error) {
    modalError.value = error instanceof Error ? error.message : '证据台账读取失败'
  } finally {
    modalLoading.value = false
  }
}

function closeModal() {
  modalId.value = null
  evidence.value = null
  reviseOpen.value = false
  previewOpen.value = false
  void loadSummary()
}

async function doAudit() {
  if (modalId.value === null) return
  auditing.value = true
  auditMessage.value = ''
  try {
    const result = await runAction('conclusion', modalId.value, '结论审核', actor.value || '结论经办人')
    auditOk.value = result.ok
    auditMessage.value = result.message
    if (result.ok) {
      emit('changed')
      await loadSummary()
      evidence.value = await getConclusionEvidence(modalId.value)
    }
  } catch (error) {
    auditOk.value = false
    auditMessage.value = error instanceof Error ? error.message : '结论审核失败'
  } finally {
    auditing.value = false
  }
}

async function viewPackage(pkg: EvidencePackage) {
  try {
    const full = await getPackage(pkg.id)
    previewTitle.value = `${full.package_no} · v${full.version} · ${full.kind}`
    previewItems.value = full.files.map((f) => ({
      name: `${f.name}（${f.filename}）`,
      contentBase64: f.content_base64,
      contentType: f.content_type,
      sha256: f.sha256,
      size: f.size,
    }))
    previewOpen.value = true
  } catch (error) {
    modalError.value = error instanceof Error ? error.message : '证据读取失败'
  }
}

async function viewAdoption(adoption: Adoption) {
  try {
    const full = await getAdoption(adoption.id)
    const items: PreviewItem[] = []
    for (const pkg of full.packages) {
      for (const f of pkg.files) {
        items.push({
          name: `${full.adoption_no} / ${pkg.package_no} v${pkg.version} / ${f.name}（${f.filename}）`,
          contentBase64: f.content_base64,
          contentType: f.content_type,
          sha256: f.sha256,
          size: f.size,
        })
      }
    }
    previewTitle.value = `原先采用的证据 · ${full.adoption_no}`
    previewItems.value = items
    previewOpen.value = true
  } catch (error) {
    modalError.value = error instanceof Error ? error.message : '采用证据读取失败'
  }
}

function hasNewerVersion(adoption: Adoption): boolean {
  const current = latestPackageOf(adoption.conclusion_id)
  return Boolean(current && current.version > adoption.version)
}

function openRevise(pkg: EvidencePackage, observationId: number | string) {
  reviseTarget.value = pkg
  reviseObservationId.value = observationId
  reviseOpen.value = true
}

async function onReviseDone() {
  reviseOpen.value = false
  emit('changed')
  await loadSummary()
  if (modalId.value !== null) {
    evidence.value = await getConclusionEvidence(modalId.value)
  }
}

onMounted(loadSummary)
</script>

<style scoped>
.conclusion-evidence-panel { margin: 18px 0 28px; }
.panel-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }
.panel-head h3 { margin: 0 0 4px; font-size: 18px; }
.muted { color: var(--muted, #50665e); font-size: 12px; }
.error-text { color: #b42318; font-size: 13px; }
.ok-text { color: #15803d; font-size: 13px; }
.warn-text { color: #b45309; font-size: 13px; }
.badge { display: inline-block; padding: 2px 10px; border-radius: 999px; font-size: 12px; border: 1px solid var(--border, #cfdbd5); background: #f1f5f9; color: #334155; white-space: nowrap; }
.badge.ok { background: #e7f6ec; border-color: #b7e0c2; color: #166534; }
.badge.pending { background: #fff7e6; border-color: #f0d9a8; color: #92600a; }
.evidence-modal { width: min(860px, 100%); }
.modal-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
.modal-head h3 { margin: 0; font-size: 18px; display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.gate-banner { border-radius: 8px; padding: 10px 14px; font-size: 13px; margin: 12px 0; }
.gate-ok { background: #e7f6ec; border: 1px solid #b7e0c2; color: #166534; }
.gate-block { background: #fef3f2; border: 1px solid #fecdca; color: #b42318; }
.gate-banner ul { margin: 6px 0 0; padding-left: 18px; }
.ledger-entry { border: 1px solid var(--border, #cfdbd5); border-radius: 10px; padding: 12px 14px; margin-bottom: 12px; background: #fafcfb; }
.ledger-head { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; font-size: 13px; }
.ledger-head .btn { margin-left: auto; }
.ledger-head .btn.primary { margin-left: 0; }
.btn.small { min-height: 32px; padding: 4px 10px; font-size: 12px; }
.ledger-files { list-style: none; margin: 8px 0; padding: 0; display: flex; flex-direction: column; gap: 4px; }
.ledger-files li { display: flex; justify-content: space-between; gap: 12px; font-size: 12px; border-top: 1px solid #eef2ef; padding-top: 4px; }
.ledger-history { font-size: 12px; color: var(--muted, #50665e); }
.ledger-history ol { margin: 6px 0 0; padding-left: 18px; display: flex; flex-direction: column; gap: 3px; }
.audit-bar { display: flex; gap: 12px; align-items: flex-end; flex-wrap: wrap; margin: 14px 0 6px; padding: 12px; background: #fff; border: 1px solid var(--border, #cfdbd5); border-radius: 10px; }
.actor-inline { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted, #50665e); }
.actor-inline input { border: 1px solid #9eafa4; border-radius: 6px; padding: 7px 9px; font: inherit; min-width: 150px; }
.audit-result { margin: 6px 0; }
.adoption-card { border: 1px solid #b7e0c2; background: #f3faf5; border-radius: 10px; padding: 12px 14px; margin-top: 12px; }
.adoption-head { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
.adoption-card .btn { margin-top: 6px; }
</style>
