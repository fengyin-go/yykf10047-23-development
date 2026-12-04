<template>
  <div v-if="open" class="modal-backdrop" data-testid="revise-modal" @click.self="emit('close')">
    <form class="modal" data-testid="revise-form" @submit.prevent="submit">
      <h3>补交更正版证据</h3>
      <p class="muted">
        基于证据包 {{ packageNo }} 生成新版本；同名文件以更正内容合并，
        历史版本与结论审核时固化的采用快照保持不变。
      </p>

      <div class="revise-mode">
        <label class="revise-option">
          <input v-model="mode" type="radio" value="correction" data-testid="revise-mode-correction" />
          选用该观测已登记的更正提交
        </label>
        <label class="revise-option">
          <input v-model="mode" type="radio" value="file" data-testid="revise-mode-file" />
          直接上传更正文件
        </label>
      </div>

      <label v-if="mode === 'correction'" class="create-field">
        <span>更正提交</span>
        <select v-model="selectedCorrectionId" data-testid="revise-correction-select">
          <option :value="null" disabled>请选择更正提交</option>
          <option v-for="c in corrections" :key="c.id" :value="c.id">
            {{ c.correction_no }} · {{ c.actor }} · {{ c.files.map((f) => f.filename).join('、') }}
          </option>
        </select>
        <span v-if="!corrections.length" class="error-text">该观测还没有更正提交，可改用直接上传。</span>
      </label>

      <label v-else class="create-field">
        <span>更正文件（同名将替换证据集中的同名文件）</span>
        <input type="file" data-testid="revise-file" @change="onFileChange" />
        <span v-if="reviseFile" class="muted">已选择：{{ reviseFile.name }}（{{ formatSize(reviseFile.size) }}）</span>
      </label>

      <label class="create-field">
        <span>经办人</span>
        <input v-model="actor" data-testid="revise-actor" placeholder="结论经办人" />
      </label>
      <label class="create-field">
        <span>更正说明</span>
        <input v-model="note" data-testid="revise-note" placeholder="例如：审核后补交更正版" />
      </label>

      <p v-if="errorMessage" class="error-text" role="alert">{{ errorMessage }}</p>
      <div class="page-actions">
        <button class="btn" type="button" @click="emit('close')">取消</button>
        <button class="btn primary" data-testid="submit-revise" type="submit" :disabled="submitting">
          {{ submitting ? '提交中…' : '生成更正版证据' }}
        </button>
      </div>
    </form>
  </div>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import {
  fileToBase64,
  listCorrections,
  revisePackage,
  type Correction,
  type EvidencePackage,
} from '@/api/attachments'

const props = defineProps<{
  open: boolean
  packageId: number | string
  packageNo: string
  observationId: number | string
}>()

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'done', pkg: EvidencePackage): void
}>()

const mode = ref<'correction' | 'file'>('correction')
const corrections = ref<Correction[]>([])
const selectedCorrectionId = ref<number | null>(null)
const reviseFile = ref<File | null>(null)
const actor = ref('结论经办人')
const note = ref('')
const submitting = ref(false)
const errorMessage = ref('')

function formatSize(size: number): string {
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 / 1024).toFixed(2)} MB`
}

async function loadCorrections() {
  try {
    corrections.value = await listCorrections(props.observationId)
    if (corrections.value.length && selectedCorrectionId.value === null) {
      selectedCorrectionId.value = corrections.value[0].id
    }
  } catch {
    corrections.value = []
  }
}

watch(
  () => props.open,
  (open) => {
    if (open) {
      errorMessage.value = ''
      reviseFile.value = null
      note.value = ''
      mode.value = 'correction'
      selectedCorrectionId.value = null
      void loadCorrections()
    }
  },
)

function onFileChange(event: Event) {
  const target = event.target as HTMLInputElement
  reviseFile.value = target.files?.[0] ?? null
}

async function submit() {
  errorMessage.value = ''
  submitting.value = true
  try {
    if (mode.value === 'correction') {
      if (!selectedCorrectionId.value) throw new Error('请选择一条更正提交')
      const result = await revisePackage(props.packageId, {
        correction_id: selectedCorrectionId.value,
        actor: actor.value || '结论经办人',
        note: note.value,
      })
      if (!result.ok) throw new Error(result.message || '更正版生成失败')
      emit('done', result.package)
      emit('close')
    } else {
      if (!reviseFile.value) throw new Error('请选择要补交的更正文件')
      const content_base64 = await fileToBase64(reviseFile.value)
      const result = await revisePackage(props.packageId, {
        files: [{ filename: reviseFile.value.name, content_base64 }],
        actor: actor.value || '结论经办人',
        note: note.value,
      })
      if (!result.ok) throw new Error(result.message || '更正版生成失败')
      emit('done', result.package)
      emit('close')
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '更正版生成失败'
  } finally {
    submitting.value = false
  }
}
</script>

<style scoped>
.muted { color: var(--muted, #50665e); font-size: 12px; }
.revise-mode { display: flex; gap: 16px; margin: 12px 0; flex-wrap: wrap; }
.revise-option { display: flex; align-items: center; gap: 6px; font-size: 13px; }
.create-field select { width: 100%; border: 1px solid #9eafa4; border-radius: 6px; padding: 8px; font: inherit; }
</style>
