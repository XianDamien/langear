<script setup lang="ts">
import { computed, ref } from 'vue'
import { coachApi, type CoachCardDraft } from '@/services/coach'
import { fetchDeckTree, fieldLabels, resourceError, templateLabels, type DeckTreeRow } from '@/services/content'

const props = defineProps<{ messageId: string; draft: CoachCardDraft }>()
const emit = defineEmits<{ saved: [] }>()
const open = ref(false)
const fields = ref({ ...props.draft.fields })
const deckId = ref(props.draft.kind === 'create' ? props.draft.deck_id : undefined)
const decks = ref<DeckTreeRow[]>([])
const loading = ref(false)
const saving = ref(false)
const saved = ref(false)
const error = ref('')
const standardDecks = computed(() => decks.value.filter(deck => deck.kind === 'standard'))
const hasSaved = computed(() => saved.value || !!props.draft.saved)
const cardType = computed(() => props.draft.template_key === 'sentence_translation'
  ? '句子翻译卡'
  : `单词卡（${templateLabels[props.draft.template_key]}）`)
const deckNames = computed(() => new Map(decks.value.map(deck => [deck.id, deck.name])))

async function preview() {
  open.value = true
  if (props.draft.kind !== 'create' || decks.value.length) return
  loading.value = true
  error.value = ''
  try {
    decks.value = (await fetchDeckTree()).decks
    if (!standardDecks.value.some(deck => deck.id === deckId.value)) deckId.value = undefined
  } catch (cause) {
    error.value = resourceError(cause)
  } finally {
    loading.value = false
  }
}

async function save() {
  if (hasSaved.value || saving.value || (props.draft.kind === 'create' && !deckId.value)) return
  saving.value = true
  error.value = ''
  try {
    await coachApi.saveCardDraft(props.messageId, fields.value, deckId.value)
    saved.value = true
    emit('saved')
  } catch (cause) {
    error.value = resourceError(cause)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <section class="rounded-md border border-slate-200 bg-slate-50 p-3" aria-label="教练卡片草稿">
    <p v-if="hasSaved" role="status" class="text-sm text-slate-700">
      {{ draft.kind === 'create' ? '卡片已添加' : '卡片修改已保存' }}
    </p>
    <button
      v-else-if="!open"
      type="button"
      class="text-sm text-sky-800 underline"
      @click="preview"
    >
      {{ draft.kind === 'create' ? '预览新卡' : '预览修改' }} · {{ cardType }}
    </button>
    <form v-else class="space-y-3" @submit.prevent="save">
      <p class="font-medium">{{ draft.kind === 'create' ? '添加' : '编辑' }}{{ cardType }}</p>
      <p v-if="draft.kind === 'edit' && draft.original_prompt" class="break-words text-sm text-slate-700">
        {{ draft.original_prompt }}
      </p>
      <p v-if="draft.kind === 'edit' && draft.card_count > 1" class="text-xs text-slate-600">
        这条笔记生成了 {{ draft.card_count }} 张卡。保存后会更新这些卡片共享的内容。
      </p>
      <label v-if="draft.kind === 'create'" class="block text-sm">
        保存到牌组
        <select
          v-model="deckId"
          class="mt-1 block w-full rounded border border-slate-300 bg-white px-2 py-1"
          :disabled="loading || saving"
          required
        >
          <option :value="undefined" disabled>{{ loading ? '正在读取牌组…' : '选择牌组' }}</option>
          <option v-if="!decks.length && deckId" :value="deckId">本轮牌组</option>
          <option v-for="deck in standardDecks" :key="deck.id" :value="deck.id">
            {{ (deck.path || [deck.id]).map(id => deckNames.get(id)).filter(Boolean).join(' / ') || deck.name }}
          </option>
        </select>
      </label>
      <div v-for="(_, key) in draft.fields" :key="key">
        <p v-if="draft.kind === 'edit'" class="mb-1 whitespace-pre-wrap break-words text-xs text-slate-600">
          原{{ fieldLabels[key] }}：{{ draft.before[key] || '空' }}
        </p>
        <label class="block text-sm">
          {{ draft.kind === 'edit' ? '修改后的' : '' }}{{ fieldLabels[key] }}
          <textarea
            v-model="fields[key]"
            class="mt-1 block w-full rounded border border-slate-300 bg-white p-2"
            rows="2"
            maxlength="4000"
            :disabled="saving"
          />
        </label>
      </div>
      <p v-if="error" class="text-xs text-amber-800" role="alert">{{ error }}</p>
      <div class="flex items-center justify-end gap-3">
        <button type="button" class="text-slate-600" :disabled="saving" @click="open = false">收起</button>
        <button
          type="submit"
          class="rounded bg-slate-900 px-3 py-2 text-white disabled:opacity-40"
          :disabled="saving || loading || (draft.kind === 'create' && !deckId)"
        >
          {{ saving ? '保存中…' : '保存卡片' }}
        </button>
      </div>
    </form>
  </section>
</template>
