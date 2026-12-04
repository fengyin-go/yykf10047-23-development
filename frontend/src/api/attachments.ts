/** 观测附件单、上传回执、更正提交、证据台账与采用快照的接口封装。 */
import { request } from './client'
import { listEntries } from './backend-service'
import type { EntryRow } from '@/data/types'

export type SameNameSlot = {
  slip_id: number
  slip_no: string
  slot_id: string
  registered_name: string
  slot_status: string
}

export type AttFile = {
  file_id?: string
  slot_id?: string | null
  receipt_id?: number | null
  correction_id?: number | null
  name: string
  filename: string
  sha256?: string
  size?: number
  content_type?: string
  content_base64?: string
  revision_of?: string | null
  same_name_slots?: SameNameSlot[]
}

export type Receipt = {
  id: number
  receipt_no: string
  kind?: string
  slip_id: number
  slip_no?: string
  slot_id: string
  seq: number
  registered_name: string
  filename: string
  sha256: string
  size: number
  content_type: string
  actor: string
  submission_id: string
  verified: boolean
  verify_message: string
  created_at: string
  content_base64?: string
}

export type Slot = {
  slot_id: string
  seq: number
  name: string
  note?: string
  status: string
  receipt_id: number | null
  received_at: string | null
  sha256: string | null
  filename: string | null
  receipt?: Receipt
}

export type EvidencePackage = {
  id: number
  package_no: string
  slip_id: number
  slip_no?: string
  observation_id?: number
  conclusion_id?: number | null
  conclusion_no?: string
  version: number
  kind: string
  title: string
  based_on_package_id?: number | null
  correction_id?: number | null
  files: AttFile[]
  file_count: number
  complete: boolean
  built_at: string
  built_by?: string
  note?: string
}

export type SlipEvent = {
  at: string
  type: string
  actor: string
  detail: string
  receipt_no?: string
  package_no?: string
  correction_no?: string
}

export type AttachmentSlip = {
  id: number
  slip_no: string
  observation_id: number
  observation_snapshot?: Record<string, string>
  conclusion_id: number | null
  conclusion_no: string
  title: string
  registered_by: string
  status: string
  items: Slot[]
  receipt_ids: number[]
  package_id: number | null
  latest_package_id: number | null
  ledger_id: number | null
  created_at: string
  updated_at: string
  events?: SlipEvent[]
  received_count: number
  item_count: number
  package?: EvidencePackage | null
}

export type Correction = {
  id: number
  correction_no: string
  kind?: string
  observation_id: number
  conclusion_id?: number | null
  actor: string
  reason: string
  status: string
  files: AttFile[]
  overlap_notes: string[]
  created_at: string
}

export type LedgerHistoryItem = {
  at: string
  type: string
  detail: string
  package_id?: number
  package_no?: string
  version?: number
  kind?: string
  adoption_no?: string
}

export type LedgerEntry = {
  id: number
  ledger_no: string
  conclusion_id: number
  conclusion_no: string
  observation_id: number
  slip_id: number
  slip_no: string
  package_ids: number[]
  current_package_id: number | null
  adoption_id: number | null
  status: string
  item_count: number
  received_count: number
  created_at: string
  updated_at: string
  history: LedgerHistoryItem[]
  current_package?: EvidencePackage | null
  packages?: EvidencePackage[]
}

export type Adoption = {
  id: number
  adoption_no: string
  conclusion_id: number
  conclusion_no: string
  actor: string
  adopted_at: string
  package_id: number
  package_no: string
  version: number
  kind: string
  slip_ids: number[]
  ledger_ids: number[]
  packages: EvidencePackage[]
  note: string
}

export type ConclusionEvidence = {
  conclusion: EntryRow
  ledger: LedgerEntry[]
  adoptions: Adoption[]
  slips: AttachmentSlip[]
  ready: boolean
  blocked_reasons: string[]
}

export type WorkflowResult<T = Record<string, unknown>> = {
  ok: boolean
  message?: string
  duplicate?: boolean
  already_complete?: boolean
} & T

async function getJson<T>(path: string): Promise<T> {
  const response = await request(path)
  if (!response.ok) throw new Error(`接口返回 ${response.status}，数据未更新`)
  return (await response.json()) as T
}

async function postJson<T>(path: string, body: unknown = {}): Promise<T> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  const data = (await response.json()) as T
  return data
}

export function fileToBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => {
      const result = String(reader.result ?? '')
      resolve(result.includes(',') ? result.split(',')[1] : result)
    }
    reader.onerror = () => reject(reader.error ?? new Error('文件读取失败'))
    reader.readAsDataURL(file)
  })
}

export async function fetchContentBytes(path: string): Promise<Uint8Array> {
  const response = await request(path)
  if (!response.ok) throw new Error(`证据文件读取失败（${response.status}）`)
  const buffer = await response.arrayBuffer()
  return new Uint8Array(buffer)
}

export function listObservationRows(): Promise<EntryRow[]> {
  return listEntries('observation').then((page) => page.items)
}

export function listConclusionRows(): Promise<EntryRow[]> {
  return listEntries('conclusion').then((page) => page.items)
}

export function listSlips(params: { observation_id?: number | string; conclusion_id?: number | string } = {}) {
  const query = new URLSearchParams()
  if (params.observation_id !== undefined) query.set('observation_id', String(params.observation_id))
  if (params.conclusion_id !== undefined) query.set('conclusion_id', String(params.conclusion_id))
  const suffix = query.toString() ? `?${query.toString()}` : ''
  return getJson<{ ok: boolean; items: AttachmentSlip[]; total: number }>(
    `/api/observation-attachments/slips${suffix}`,
  ).then((r) => r.items)
}

export function createSlip(body: {
  observation_id: number | string
  items: Array<string | { name: string; note?: string }>
  conclusion_id?: number | string | null
  registered_by?: string
  title?: string
}): Promise<WorkflowResult<{ slip: AttachmentSlip }>> {
  return postJson(`/api/observation-attachments/slips`, body)
}

export function getSlip(id: number | string): Promise<AttachmentSlip> {
  return getJson<{ ok: boolean; slip: AttachmentSlip }>(
    `/api/observation-attachments/slips/${id}`,
  ).then((r) => r.slip)
}

export function getObservationSlip(observationId: number | string): Promise<AttachmentSlip | null> {
  return getJson<{ ok: boolean; slip: AttachmentSlip | null }>(
    `/api/observation-attachments/observations/${observationId}/slip`,
  ).then((r) => r.slip)
}

export function resumeSlip(id: number | string, actor?: string) {
  return postJson<{ ok: boolean; message: string; slip: AttachmentSlip; next_pending: Slot[] }>(
    `/api/observation-attachments/slips/${id}/resume`,
    { actor },
  )
}

export type ReceivePayload = {
  slot_id: string
  filename: string
  content_base64: string
  actor?: string
  idempotency_key?: string
}

export function receivePart(slipId: number | string, payload: ReceivePayload) {
  return postJson<WorkflowResult<{
    receipt: Receipt
    slip: AttachmentSlip
    package: EvidencePackage | null
    ledger: LedgerEntry | null
  }>>(`/api/observation-attachments/slips/${slipId}/receive`, payload)
}

export function completeSlip(id: number | string, actor?: string) {
  return postJson<WorkflowResult<{
    slip: AttachmentSlip
    package: EvidencePackage
    ledger: LedgerEntry | null
  }>>(`/api/observation-attachments/slips/${id}/complete`, { actor })
}

export function listCorrections(observationId?: number | string) {
  const suffix = observationId !== undefined ? `?observation_id=${observationId}` : ''
  return getJson<{ ok: boolean; items: Correction[]; total: number }>(
    `/api/observation-attachments/corrections${suffix}`,
  ).then((r) => r.items)
}

export function submitCorrection(body: {
  observation_id: number | string
  actor?: string
  reason?: string
  idempotency_key?: string
  files: Array<{ filename: string; content_base64: string }>
}) {
  return postJson<WorkflowResult<{ correction: Correction; overlap_notes: string[] }>>(
    `/api/observation-attachments/corrections`,
    body,
  )
}

export function getPackage(id: number | string): Promise<EvidencePackage> {
  return getJson<{ ok: boolean; package: EvidencePackage }>(
    `/api/observation-attachments/packages/${id}`,
  ).then((r) => r.package)
}

export function listPackages(params: {
  conclusion_id?: number | string
  observation_id?: number | string
  slip_id?: number | string
} = {}) {
  const query = new URLSearchParams()
  if (params.conclusion_id !== undefined) query.set('conclusion_id', String(params.conclusion_id))
  if (params.observation_id !== undefined) query.set('observation_id', String(params.observation_id))
  if (params.slip_id !== undefined) query.set('slip_id', String(params.slip_id))
  const suffix = query.toString() ? `?${query.toString()}` : ''
  return getJson<{ ok: boolean; items: EvidencePackage[]; total: number }>(
    `/api/observation-attachments/packages${suffix}`,
  ).then((r) => r.items)
}

export function listLedger(conclusionId?: number | string) {
  const suffix = conclusionId !== undefined ? `?conclusion_id=${conclusionId}` : ''
  return getJson<{ ok: boolean; items: LedgerEntry[]; total: number }>(
    `/api/observation-attachments/ledger${suffix}`,
  ).then((r) => r.items)
}

export function getConclusionEvidence(conclusionId: number | string): Promise<ConclusionEvidence> {
  return getJson<ConclusionEvidence>(`/api/conclusion/${conclusionId}/evidence`)
}

export function listAdoptions(conclusionId?: number | string) {
  const suffix = conclusionId !== undefined ? `?conclusion_id=${conclusionId}` : ''
  return getJson<{ ok: boolean; items: Adoption[]; total: number }>(
    `/api/observation-attachments/adoptions${suffix}`,
  ).then((r) => r.items)
}

export function getAdoption(id: number | string): Promise<Adoption> {
  return getJson<{ ok: boolean; adoption: Adoption }>(
    `/api/observation-attachments/adoptions/${id}`,
  ).then((r) => r.adoption)
}

export function revisePackage(
  packageId: number | string,
  body: { correction_id?: number | null; files?: Array<{ filename: string; content_base64: string }>; actor?: string; note?: string },
) {
  return postJson<WorkflowResult<{ package: EvidencePackage; base_package: EvidencePackage; ledger: LedgerEntry | null }>>(
    `/api/observation-attachments/packages/${packageId}/revise`,
    body,
  )
}

export const contentUrls = {
  receipt: (receiptId: number | string) =>
    `/api/observation-attachments/receipts/${receiptId}/content`,
  packageFile: (packageId: number | string, fileRef: string) =>
    `/api/observation-attachments/packages/${packageId}/files/${encodeURIComponent(fileRef)}/content`,
  correctionFile: (correctionId: number | string, fileRef: string) =>
    `/api/observation-attachments/corrections/${correctionId}/files/${encodeURIComponent(fileRef)}/content`,
  adoptionFile: (adoptionId: number | string, fileRef: string) =>
    `/api/observation-attachments/adoptions/${adoptionId}/files/${encodeURIComponent(fileRef)}/content`,
}
