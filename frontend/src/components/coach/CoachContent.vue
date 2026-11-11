<script setup lang="ts">
import { computed } from 'vue'
import MarkdownIt from 'markdown-it'
import type { CoachEvent } from '@/services/coach'
const props = withDefaults(defineProps<{ events: Pick<CoachEvent, 'kind' | 'data'>[]; markdown?: boolean }>(), { markdown: true })
const markdownRenderer = new MarkdownIt({ html: false, breaks: true, linkify: false })
markdownRenderer.disable('image')
const renderLink = markdownRenderer.renderer.rules.link_open
markdownRenderer.renderer.rules.link_open = (tokens, index, options, env, self) => {
  tokens[index]!.attrSet('target', '_blank')
  tokens[index]!.attrSet('rel', 'noopener noreferrer')
  return renderLink ? renderLink(tokens, index, options, env, self) : self.renderToken(tokens, index, options)
}
const blocks = computed(() => {
  const result: { kind: 'text' | 'tool'; text?: string; html?: string; data?: CoachEvent['data'] }[] = []
  for (const event of props.events) {
    if (event.kind === 'text_delta') {
      const last = result.at(-1)
      if (last?.kind === 'text') last.text = (last.text || '') + (event.data.text || '')
      else result.push({ kind: 'text', text: event.data.text || '' })
    } else if (event.kind.startsWith('tool_')) {
      const block = result.find(item => item.kind === 'tool' && item.data?.call_id === event.data.call_id)
      if (block) block.data = { ...block.data, ...event.data }
      else result.push({ kind: 'tool', data: { ...event.data } })
    }
  }
  return result.map(block => block.kind === 'text' && props.markdown
    ? { ...block, html: markdownRenderer.render(block.text || '') } : block)
})
</script>
<template>
  <template
    v-for="(block, index) in blocks"
    :key="index"
  >
    <!-- Raw HTML and image syntax are disabled; links use markdown-it's URL validation. -->
    <!-- eslint-disable vue/no-v-html -->
    <div
      v-if="block.kind === 'text' && markdown"
      class="coach-markdown min-w-0 break-words text-sm leading-6"
      v-html="block.html"
    />
    <!-- eslint-enable vue/no-v-html -->
    <p
      v-else-if="block.kind === 'text'"
      class="whitespace-pre-wrap break-words"
    >
      {{ block.text }}
    </p>
    <details
      v-else
      class="text-xs text-slate-500"
    >
      <summary class="cursor-pointer">
        › {{ block.data?.label }} · {{ block.data?.status === 'completed' ? '完成' : block.data?.status === 'failed' ? '失败' : '进行中' }}
      </summary>
      <p>{{ block.data?.summary || '正在读取授权证据。' }}</p>
    </details>
  </template>
</template>

<style scoped>
.coach-markdown { overflow-wrap: anywhere; }
.coach-markdown :deep(> :first-child) { margin-top: 0; }
.coach-markdown :deep(> :last-child) { margin-bottom: 0; }
.coach-markdown :deep(p) { margin: 0.65rem 0; }
.coach-markdown :deep(h1), .coach-markdown :deep(h2), .coach-markdown :deep(h3),
.coach-markdown :deep(h4), .coach-markdown :deep(h5), .coach-markdown :deep(h6) {
  margin: 1rem 0 0.5rem; font-weight: 700; line-height: 1.5;
}
.coach-markdown :deep(h1), .coach-markdown :deep(h2) { font-size: 1rem; }
.coach-markdown :deep(h3) { font-size: 0.925rem; }
.coach-markdown :deep(ul), .coach-markdown :deep(ol) { margin: 0.65rem 0; padding-left: 1.4rem; }
.coach-markdown :deep(ul) { list-style: disc; }
.coach-markdown :deep(ol) { list-style: decimal; }
.coach-markdown :deep(li) { margin: 0.25rem 0; }
.coach-markdown :deep(li > p) { margin: 0.25rem 0; }
.coach-markdown :deep(blockquote) {
  margin: 0.75rem 0; border-left: 3px solid #cbd5e1; padding-left: 0.75rem; color: #475569;
}
.coach-markdown :deep(code) { border-radius: 0.25rem; background: #f1f5f9; padding: 0.1rem 0.25rem; font-size: 0.85em; }
.coach-markdown :deep(pre) { max-width: 100%; overflow-x: auto; border-radius: 0.375rem; background: #f1f5f9; padding: 0.75rem; }
.coach-markdown :deep(pre code) { padding: 0; background: transparent; white-space: pre; }
.coach-markdown :deep(a) { color: #0369a1; text-decoration: underline; text-underline-offset: 2px; }
.coach-markdown :deep(table) { display: block; max-width: 100%; overflow-x: auto; border-collapse: collapse; margin: 0.75rem 0; }
.coach-markdown :deep(th), .coach-markdown :deep(td) { border: 1px solid #e2e8f0; padding: 0.35rem 0.5rem; text-align: left; }
.coach-markdown :deep(th) { background: #f8fafc; font-weight: 600; }
.coach-markdown :deep(hr) { margin: 1rem 0; border-top: 1px solid #e2e8f0; }
</style>
