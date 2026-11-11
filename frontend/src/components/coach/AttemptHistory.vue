<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { reviewHttp, reviewKey, type FlippedReview, type Rating, type ReviewAttempt } from '@/services/review'
import type { ResourceCard } from '@/services/content'
import { extractApiError } from '@/services/coreApi'
import PracticeFields from '@/components/study/modules/PracticeFields.vue'
import ReviewAttemptStatus from '@/components/review/ReviewAttemptStatus.vue'
import SentencePracticeCard from '@/components/review/SentencePracticeCard.vue'
import ReviewPracticeCard from '@/components/review/ReviewPracticeCard.vue'
import ReviewCardBack from '@/components/review/ReviewCardBack.vue'
import ReviewRatingButtons from '@/components/review/ReviewRatingButtons.vue'
const props = defineProps<{ attemptId: string }>()
const emit = defineEmits<{ close: []; corrected: [] }>()
interface History extends FlippedReview { card: ResourceCard; correction: { allowed: boolean; reason: string | null } }
const history = ref<History>()
const busy = ref(false)
const error = ref('')
const write = ref<{ key: string; body: { rating: Rating; expected_rating: Rating | null; rating_revision?: number; card_schedule_revision: number } }>()
let generation = 0
const card = computed<ResourceCard | undefined>(() => history.value ? {
  ...history.value.card, front: history.value.attempt.front_snapshot, back: history.value.attempt.back_snapshot,
} : undefined)
const isSentence = computed(() => card.value?.card_template_key.startsWith('sentence_'))
const wordAnswer = computed(() => ({
  english: card.value?.back.word || '', chinese: card.value?.back.meaning, note: card.value?.back.note,
  phonetic: card.value?.back.phonetic, mnemonic: card.value?.back.mnemonic,
}))
const wordMedia = computed(() => Object.fromEntries(Object.entries(card.value?.back || {}).filter(([key]) => key === 'reference_audio' || key === 'image')))
watch(() => props.attemptId, async id => {
  const request = ++generation
  history.value = undefined
  busy.value = false
  error.value = ''
  write.value = undefined
  try {
    const { data } = await reviewHttp.get<History>('/attempts/' + id + '/history', { skipErrorMessage: true })
    if (request !== generation) return
    history.value = data
  } catch (cause) { if (request === generation) error.value = extractApiError(cause).message }
}, { immediate: true })
async function correct(rating: Rating) {
  const current = history.value
  if (busy.value || !current?.correction.allowed || current.attempt.rating === rating) return
  if (write.value?.body.rating !== rating) write.value = { key: reviewKey(), body: { rating, expected_rating: current.attempt.rating,
    rating_revision: current.attempt.rating_revision, card_schedule_revision: current.card_schedule_revision } }
  const request = generation
  busy.value = true
  error.value = ''
  try {
    await reviewHttp.put('/attempts/' + current.attempt.id + '/rating-correction', write.value.body,
      { headers: { 'Idempotency-Key': write.value.key }, skipErrorMessage: true })
    if (request === generation) emit('corrected')
  } catch (cause) { if (request === generation) error.value = extractApiError(cause).message }
  finally { if (request === generation) busy.value = false }
}
async function retryFeedback() {
  if (!history.value) return
  const request = generation
  const id = props.attemptId
  try {
    const { data } = await reviewHttp.post<ReviewAttempt>('/attempts/' + id + '/retry', {}, { skipErrorMessage: true })
    if (request === generation && history.value) history.value.attempt = data
  } catch (cause) { if (request === generation) error.value = extractApiError(cause).message }
}
</script>
<template>
  <section
    class="mx-auto flex min-h-0 w-full max-w-6xl flex-1 flex-col px-4 py-4"
    aria-label="历史作答"
    data-testid="attempt-history"
  >
    <header class="mb-3 flex shrink-0 items-center justify-between">
      <h2 class="font-semibold">
        回看本次练习
      </h2>
      <button
        type="button"
        :disabled="busy"
        class="text-sm underline"
        @click="emit('close')"
      >
        返回当前练习
      </button>
    </header>
    <p
      v-if="error"
      role="alert"
      class="mb-3 shrink-0 text-amber-700"
    >
      {{ error }}
    </p>
    <template v-if="history && card">
      <SentencePracticeCard
        v-if="isSentence"
        :key="history.attempt.id"
        :card="card"
        :is-flipped="true"
        :attempt="history.attempt"
        :busy="busy"
        class="min-h-0 flex-1"
      >
        <template #processing>
          <ReviewAttemptStatus
            :attempt="history.attempt"
            :show-details="false"
            @retry="retryFeedback"
          />
        </template>
        <template #feedback>
          <ReviewAttemptStatus
            v-if="card.card_template_key !== 'sentence_retelling'"
            :attempt="history.attempt"
            @retry="retryFeedback"
          />
        </template>
        <template #rating>
          <p
            v-if="history.correction.reason"
            class="mb-2 text-sm text-slate-500"
          >
            {{ history.correction.reason }}
          </p>
          <ReviewRatingButtons
            :options="history.rating_options"
            :selected="history.attempt.rating || undefined"
            :disabled="busy || !history.correction.allowed"
            @rate="correct"
          />
        </template>
      </SentencePracticeCard>
      <ReviewPracticeCard
        v-else
        :is-flipped="true"
        class="mx-auto"
      >
        <template #back>
          <ReviewCardBack :back-snapshot="wordAnswer" />
          <PracticeFields
            v-if="Object.keys(wordMedia).length"
            :fields="wordMedia"
          />
        </template>
        <template #actions>
          <p
            v-if="history.correction.reason"
            class="mb-2 text-sm text-slate-500"
          >
            {{ history.correction.reason }}
          </p>
          <ReviewRatingButtons
            :options="history.rating_options"
            :selected="history.attempt.rating || undefined"
            :disabled="busy || !history.correction.allowed"
            @rate="correct"
          />
        </template>
      </ReviewPracticeCard>
      <button
        v-if="error && write"
        type="button"
        class="mt-2 shrink-0 text-sm underline"
        :disabled="busy"
        @click="correct(write.body.rating)"
      >
        重试保存更正
      </button>
    </template>
    <p
      v-else-if="!error"
      role="status"
    >
      正在读取这次作答…
    </p>
  </section>
</template>
