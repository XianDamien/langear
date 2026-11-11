<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { reviewHttp, reviewKey, type FlippedReview, type Rating, type ReviewAttempt } from '@/services/review'
import type { ResourceCard } from '@/services/content'
import { extractApiError } from '@/services/coreApi'
import PracticeFields from '@/components/study/modules/PracticeFields.vue'
import ReviewAttemptStatus from '@/components/review/ReviewAttemptStatus.vue'
import AIFeedbackPanel from '@/components/study/modules/AIFeedbackPanel.vue'
import ReviewRatingButtons from '@/components/review/ReviewRatingButtons.vue'
const props = defineProps<{ attemptId: string }>()
const emit = defineEmits<{ close: []; corrected: [] }>()
interface History extends FlippedReview { card: ResourceCard; correction: { allowed: boolean; reason: string | null } }
const history = ref<History>()
const busy = ref(false)
const error = ref('')
const recordingUrl = ref<string>()
const recordingError = ref(false)
const write = ref<{ key: string; body: { rating: Rating; expected_rating: Rating | null; rating_revision?: number; card_schedule_revision: number } }>()
let generation = 0
const fields = computed(() => Object.fromEntries(Object.entries({ ...history.value?.attempt.front_snapshot, ...history.value?.attempt.back_snapshot })))
async function loadRecording(attempt: ReviewAttempt, request: number) {
  recordingError.value = false
  if (!attempt.media_asset_id) return
  try {
    const { data } = await reviewHttp.get<{ url: string }>('/media-assets/' + attempt.media_asset_id + '/url', { skipErrorMessage: true })
    if (request === generation) recordingUrl.value = data.url
  } catch { if (request === generation) recordingError.value = true }
}
watch(() => props.attemptId, async id => {
  const request = ++generation
  history.value = undefined
  busy.value = false
  recordingUrl.value = undefined
  error.value = ''
  write.value = undefined
  try {
    const { data } = await reviewHttp.get<History>('/attempts/' + id + '/history', { skipErrorMessage: true })
    if (request !== generation) return
    history.value = data
    void loadRecording(data.attempt, request)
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
    class="mx-auto flex min-h-0 w-full max-w-4xl flex-1 flex-col rounded-lg border border-slate-200 bg-white p-5"
    aria-label="历史作答"
    data-testid="attempt-history"
  >
    <header class="mb-4 flex items-center justify-between">
      <h2 class="font-semibold">
        回看本次练习
      </h2><button
        type="button"
        :disabled="busy"
        class="text-sm underline"
        @click="emit('close')"
      >
        返回当前练习
      </button>
    </header>
    <div class="min-h-0 flex-1 space-y-4 overflow-auto">
      <p
        v-if="error"
        role="alert"
        class="text-amber-700"
      >
        {{ error }}
      </p>
      <template v-if="history">
        <PracticeFields :fields="fields" />
        <p
          v-if="history.attempt.input_snapshot.type === 'text'"
          class="whitespace-pre-wrap text-sm"
        >
          本次作答：{{ history.attempt.input_snapshot.text }}
        </p>
        <audio
          v-if="recordingUrl"
          :src="recordingUrl"
          controls
          preload="metadata"
          class="w-full"
        />
        <p
          v-if="recordingError"
          class="text-sm text-amber-700"
        >
          本次录音暂时无法播放。<button
            type="button"
            class="underline"
            @click="loadRecording(history.attempt, generation)"
          >
            重试
          </button>
        </p>
        <ReviewAttemptStatus
          :attempt="history.attempt"
          @retry="retryFeedback"
        />
        <AIFeedbackPanel
          v-if="history.attempt.ai_feedback"
          :feedback="{ feedback: { ...history.attempt.ai_feedback, issues: history.attempt.ai_feedback.issues || [] } }"
          :loading="false"
        />
        <p
          v-if="history.correction.reason"
          class="text-sm text-slate-500"
        >
          {{ history.correction.reason }}
        </p>
        <ReviewRatingButtons
          :options="history.rating_options"
          :selected="history.attempt.rating || undefined"
          :disabled="busy || !history.correction.allowed"
          @rate="correct"
        />
        <button
          v-if="error && write"
          type="button"
          class="text-sm underline"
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
    </div>
  </section>
</template>
