<script setup lang="ts">
import { computed } from 'vue'
import type { CoachDraftDetails } from '@/services/coach'
import { fieldLabels, templateLabels } from '@/services/content'

const props = defineProps<{ details: CoachDraftDetails; latest: boolean }>()
const batch = computed(() => props.details.card_batch_draft)
const deck = computed(() => props.details.deck_draft)
const card = computed(() => props.details.card_draft)
const saved = computed(() => props.details.draft_confirmation || card.value?.saved || deck.value?.saved)
const cards = computed(() => batch.value?.cards ?? (card.value ? [card.value] : []))
const destination = computed(() => {
  if (batch.value) return batch.value.deck_path.join(' / ') || '当前牌组'
  if (deck.value) return [...deck.value.parent_path, deck.value.name].join(' / ')
  return '当前牌组'
})
</script>

<template>
  <div class="space-y-2 break-words">
    <p v-if="deck">新建牌组「{{ destination }}」</p>
    <p v-else-if="card?.kind === 'edit'">编辑{{ templateLabels[card.template_key] }}「{{ card.original_prompt }}」</p>
    <p v-else>
      添加 {{ cards.length }} 张卡到{{ batch?.new_deck ? '新牌组' : '' }}「{{ destination }}」
    </p>
    <ol v-if="cards.length" class="list-inside list-decimal space-y-2">
      <li v-for="(item, index) in cards" :key="index">
        <strong v-if="card?.kind !== 'edit'">{{ templateLabels[item.template_key] }}</strong>
        <div v-for="(value, field) in item.fields" :key="field" class="whitespace-pre-wrap">
          {{ fieldLabels[field] }}：<template v-if="card?.kind === 'edit'">{{ card.before[field] || '空' }} → </template>{{ value }}
        </div>
      </li>
    </ol>
    <p v-if="card?.kind === 'edit' && card.card_count > 1">
      同一条笔记的 {{ card.card_count }} 张卡会一起更新。
    </p>
    <p v-if="saved" role="status">已保存</p>
    <p v-else-if="latest">回复「确认」保存。</p>
  </div>
</template>
