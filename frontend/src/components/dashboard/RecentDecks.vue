<script setup lang="ts">
import { Play } from 'lucide-vue-next'
import { templateLabels } from '@/services/content'
import type { DeckView } from '@/stores/decks'

export type RecentDeck = DeckView & { parentPath: string }

defineProps<{
  decks: RecentDeck[]
  loading?: boolean
  error?: string | null
}>()

const emit = defineEmits<{
  play: [deck: DeckView]
  retry: []
}>()

const practiceTime = new Intl.DateTimeFormat('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false })

function selectedCards(deck: DeckView) {
  return deck.practiceProgress?.selected_cards ?? deck.selectedCards ?? deck.totalCards
}

function newCards(deck: DeckView) {
  return deck.practiceProgress?.remaining_new_cards ?? deck.remainingNewCards ?? deck.newCards
}

function learnedCards(deck: DeckView) {
  return Math.max(0, selectedCards(deck) - newCards(deck))
}
</script>

<template>
  <div>
    <h2 class="text-2xl font-bold mb-4 uppercase text-brand-accent">
      学习中
    </h2>
    <p v-if="loading" role="status" class="p-4 text-slate-500">课程加载中...</p>
    <div v-else-if="error" role="alert" class="border border-amber-400 p-4">
      <p>{{ error }}</p>
      <button type="button" class="mt-3 underline" @click="emit('retry')">重试</button>
    </div>
    <div v-else-if="!decks.length" class="border border-dashed border-slate-200 p-6 text-slate-500">
      <p>还没有加入课程</p>
      <RouterLink to="/library" class="mt-3 inline-block text-brand-accent underline">去课程资源添加课程</RouterLink>
    </div>
    <ul v-else class="space-y-3">
      <li
        v-for="deck in decks"
        :key="deck.id"
        class="space-y-3 border border-slate-200 bg-white p-4 transition-colors hover:border-brand-accent focus-within:border-brand-accent"
      >
        <p v-if="deck.parentPath" class="break-words text-xs text-slate-600">{{ deck.parentPath }}</p>
        <div class="flex items-start justify-between gap-3">
          <div class="min-w-0 space-y-1">
            <h3 class="break-words text-base font-bold leading-snug text-slate-900">{{ deck.name }}</h3>
            <p v-if="deck.lastPractice" class="flex flex-wrap gap-x-2 text-xs text-slate-600">
              <span>{{ deck.lastPractice.pending ? '待评分' : '上次练习' }}</span>
              <span>{{ templateLabels[deck.lastPractice.template] }}</span>
              <time :datetime="deck.lastPractice.at">{{ practiceTime.format(new Date(deck.lastPractice.at)) }}</time>
            </p>
            <p v-else-if="deck.practiceProgress?.template" class="text-xs text-slate-600">
              {{ templateLabels[deck.practiceProgress.template] }}
            </p>
          </div>
          <button
            type="button"
            class="inline-flex shrink-0 items-center gap-1.5 border border-slate-200 px-2 py-1.5 text-xs font-semibold text-brand-accent hover:border-brand-accent focus-visible:outline focus-visible:outline-2 focus-visible:outline-brand-accent sm:px-3"
            @click="emit('play', deck)"
          >
            <Play class="h-3 w-3" fill="currentColor" aria-hidden="true" />
            {{ deck.lastPractice ? '继续练习' : '开始练习' }}
          </button>
        </div>
        <template v-if="selectedCards(deck) > 0">
          <div class="flex flex-wrap justify-between gap-x-3 gap-y-1 text-xs text-slate-600">
            <span>已学 {{ learnedCards(deck) }} / {{ selectedCards(deck) }} 张</span>
            <span class="inline-flex flex-wrap gap-x-3 gap-y-1">
              <span>剩余新卡 <strong class="font-semibold tabular-nums text-blue-600">{{ newCards(deck) }}</strong></span>
              <span>待复习 <strong class="font-semibold tabular-nums text-emerald-600">{{ deck.practiceProgress?.review_cards ?? deck.reviewCards }}</strong></span>
            </span>
          </div>
          <progress
            class="block h-1.5 w-full overflow-hidden rounded-full [&::-webkit-progress-bar]:bg-slate-100 [&::-webkit-progress-value]:bg-brand-accent [&::-moz-progress-bar]:bg-brand-accent"
            :aria-label="`${deck.name}学习进度`"
            :max="selectedCards(deck)"
            :value="learnedCards(deck)"
          />
        </template>
        <p v-else class="text-xs text-slate-500">暂无选中的卡片</p>
      </li>
    </ul>
  </div>
</template>
