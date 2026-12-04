<template>
  <div
    v-if="open"
    class="modal-backdrop file-preview-backdrop"
    data-testid="file-preview-modal"
    @click.self="emit('close')"
  >
    <div class="modal file-preview-modal" role="dialog" aria-label="证据文件预览">
      <header class="preview-head">
        <h3>{{ title }}</h3>
        <button class="btn ghost" type="button" data-testid="file-preview-close" @click="emit('close')">
          关闭
        </button>
      </header>

      <p v-if="loading" class="muted" role="status">正在读取证据文件…</p>
      <p v-else-if="error" class="error-text" role="alert">{{ error }}</p>

      <div v-else class="preview-list">
        <article v-for="(item, index) in resolved" :key="index" class="preview-item" :data-testid="`preview-item-${index}`">
          <div class="preview-meta">
            <strong :data-testid="`preview-name-${index}`">{{ item.name }}</strong>
            <span class="muted">
              <template v-if="item.size">{{ formatSize(item.size) }} · </template>
              <template v-if="item.sha256">sha256 {{ item.sha256.slice(0, 12) }}…</template>
            </span>
            <button class="btn" type="button" :data-testid="`preview-download-${index}`" @click="download(item, index)">
              下载原文件
            </button>
          </div>
          <pre v-if="item.text !== null" class="preview-text" :data-testid="`preview-text-${index}`">{{ item.text }}</pre>
          <p v-else class="preview-binary muted">
            该文件为二进制内容（{{ item.contentType || 'application/octet-stream' }}），已完整留存并可下载核对。
          </p>
        </article>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, watch } from 'vue'
import { fetchContentBytes } from '@/api/attachments'

export type PreviewItem = {
  name: string
  contentBase64?: string
  url?: string
  contentType?: string
  sha256?: string
  size?: number
  text?: string | null
  bytes?: Uint8Array
}

const props = defineProps<{
  open: boolean
  title: string
  items: PreviewItem[]
}>()

const emit = defineEmits<{ (e: 'close'): void }>()

const loading = ref(false)
const error = ref('')
const resolved = ref<PreviewItem[]>([])

function formatSize(size: number): string {
  if (size < 1024) return `${size} B`
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`
  return `${(size / 1024 / 1024).toFixed(2)} MB`
}

function base64ToBytes(base64: string): Uint8Array {
  const binary = atob(base64)
  const bytes = new Uint8Array(binary.length)
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i)
  return bytes
}

function decodeText(bytes: Uint8Array, contentType?: string): string | null {
  const maybeTextType = /text|json|xml|csv|yaml|javascript|markdown|plain/i.test(contentType ?? '')
  try {
    const text = new TextDecoder('utf-8', { fatal: true }).decode(bytes)
    const hasControl = /[\x00-\x08\x0b\x0c\x0e-\x1f]/.test(text)
    if (!hasControl || maybeTextType) return text
  } catch {
    return null
  }
  return null
}

async function resolveItems() {
  if (!props.open) return
  loading.value = true
  error.value = ''
  try {
    const next: PreviewItem[] = []
    for (const item of props.items) {
      let bytes: Uint8Array
      if (item.bytes) {
        bytes = item.bytes
      } else if (item.contentBase64) {
        bytes = base64ToBytes(item.contentBase64)
      } else if (item.url) {
        bytes = await fetchContentBytes(item.url)
      } else {
        throw new Error(`文件「${item.name}」没有可读取的内容`)
      }
      next.push({
        ...item,
        bytes,
        size: item.size ?? bytes.length,
        text: decodeText(bytes, item.contentType),
      })
    }
    resolved.value = next
  } catch (e) {
    error.value = e instanceof Error ? e.message : '证据文件读取失败'
    resolved.value = []
  } finally {
    loading.value = false
  }
}

watch(
  () => [props.open, props.items],
  () => {
    if (props.open) void resolveItems()
  },
  { immediate: true, deep: true },
)

function download(item: PreviewItem, index: number) {
  const bytes = resolved.value[index]?.bytes ?? item.bytes
  if (!bytes) return
  const buffer = bytes.buffer.slice(
    bytes.byteOffset,
    bytes.byteOffset + bytes.byteLength,
  ) as ArrayBuffer
  const blob = new Blob([buffer], { type: item.contentType || 'application/octet-stream' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = item.name
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}
</script>

<style scoped>
.file-preview-modal { width: min(760px, 100%); }
.preview-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
.preview-head h3 { margin: 0; font-size: 18px; }
.preview-list { display: flex; flex-direction: column; gap: 14px; margin-top: 12px; }
.preview-item { border: 1px solid var(--border, #cfdbd5); border-radius: 8px; padding: 10px 12px; background: #fafcfb; }
.preview-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; margin-bottom: 8px; font-size: 13px; }
.preview-meta strong { font-size: 14px; }
.preview-meta .btn { margin-left: auto; min-height: 32px; padding: 4px 10px; font-size: 12px; }
.preview-text {
  margin: 0; max-height: 320px; overflow: auto; background: #1e293b; color: #e2e8f0;
  border-radius: 6px; padding: 12px; font-family: 'IBM Plex Mono', ui-monospace, monospace;
  font-size: 12px; line-height: 1.6; white-space: pre-wrap; word-break: break-all;
}
.preview-binary { margin: 0; font-size: 13px; }
.muted { color: var(--muted, #50665e); font-size: 12px; }
</style>
