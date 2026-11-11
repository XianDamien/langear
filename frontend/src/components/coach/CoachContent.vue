<script setup lang="ts">
import { computed } from 'vue'
import type { CoachEvent } from '@/services/coach'
const props = defineProps<{ events: Pick<CoachEvent, 'kind' | 'data'>[] }>()
const blocks = computed(() => {
  const result: { kind: 'text' | 'tool'; text?: string; data?: CoachEvent['data'] }[] = []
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
  return result
})
</script>
<template>
  <template
    v-for="(block, index) in blocks"
    :key="index"
  >
    <p
      v-if="block.kind === 'text'"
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
