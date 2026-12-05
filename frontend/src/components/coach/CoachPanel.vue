<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { coachApi, followCoach, type AttemptReference, type CoachDraftDetails, type CoachEvent, type CoachExecution, type CoachQuestion, type CoachView } from '@/services/coach'
import { reviewKey } from '@/services/review'
import { extractApiError } from '@/services/coreApi'
import CoachContent from './CoachContent.vue'
import CoachDraftText from './CoachDraftText.vue'
const props = defineProps<{ sessionId: string; attemptId?: string; cardId?: string; completed: boolean }>()
const emit = defineEmits<{ reference: [value: AttemptReference]; newRound: [] }>()
const open = ref(false)
const draft = ref('')
const target = ref<string>()
const targetCard = ref<string>()
const view = ref<CoachView>()
const error = ref('')
const sending = ref(false)
const events = ref<CoachEvent[]>([])
const active = ref<CoachExecution>()
const pending = ref<CoachQuestion & { key: string }>()
let connection: AbortController | undefined
let timer: ReturnType<typeof setTimeout> | undefined
let generation = 0
let disposed = false
const key = () => 'langear:coach-draft:' + props.sessionId
const busy = computed(() => sending.value || ['pending', 'running'].includes(active.value?.status || ''))
const streamVisible = computed(() => active.value && !view.value?.messages.some(m => m.kind === 'assistant' && m.details.execution_id === active.value?.id))
const latestReply = computed(() => view.value?.messages.filter(message => message.kind === 'assistant').at(-1))
function persist() {
  try { sessionStorage.setItem(key(), JSON.stringify({ draft: draft.value, target: target.value, targetCard: targetCard.value, pending: pending.value })) } catch { /* Server messages remain recoverable. */ }
}
function edit(value: string) {
  if (!draft.value && !pending.value && value.trim()) {
    target.value = props.attemptId
    targetCard.value = props.cardId
  }
  draft.value = value
  if (!value && !pending.value) {
    target.value = undefined
    targetCard.value = undefined
  }
  persist()
}
function draftKeydown(event: KeyboardEvent) {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return
  event.preventDefault()
  void send()
}
async function refresh() {
  const request = generation
  try {
    const result = await coachApi.view(props.sessionId)
    if (request !== generation) return
    view.value = result
    const running = result.executions.find(e => ['pending', 'running'].includes(e.status))
    if (running && !active.value) {
      active.value = running
      if (running.status === 'running') void connect(running, request, false)
      else error.value = '问题已保存，点击重试继续。'
    }
    else if (active.value) active.value = result.executions.find(e => e.id === active.value?.id) || active.value
    else {
      const last = result.executions.at(-1)
      if (last && ['failed', 'cancelled'].includes(last.status)) {
        active.value = last
        error.value = '上次回复未完成，可重试恢复。'
      }
    }
  } catch (cause) { if (request === generation) error.value = extractApiError(cause).message }
}
async function connect(run: CoachExecution, request = generation, start = true) {
  connection?.abort()
  const controller = new AbortController()
  connection = controller
  try {
    const started = start ? await coachApi.run(run.id) : run
    if (request !== generation || controller.signal.aborted) return
    active.value = started
    const after = events.value.at(-1)?.sequence || 0
    const status = await followCoach(run.id, after, controller.signal, event => {
      if (request !== generation || events.value.some(e => e.sequence === event.sequence)) return
      if (event.generation !== active.value?.generation) return
      events.value.push(event)
    })
    if (request !== generation) return
    active.value = { ...started, status }
    if (status === 'failed') error.value = '回复未完成，问题已保存，可重试。'
    await refresh()
  } catch (cause) {
    if (!controller.signal.aborted && request === generation) error.value = extractApiError(cause).message
  }
}
async function send(intent = 'question') {
  if (busy.value || (!draft.value.trim() && intent !== 'summary')) return
  if (intent === 'question' && !pending.value && /^确认(?:保存)?[。！!]?$/.test(draft.value.trim())) {
    const reply = latestReply.value
    if (!reply || !(reply.details.card_batch_draft || reply.details.deck_draft || reply.details.card_draft)) {
      error.value = '当前没有可确认的草稿。'
      return
    }
    const request = generation
    const text = draft.value
    sending.value = true
    error.value = ''
    try {
      await coachApi.confirmDraft(reply.id)
      if (request !== generation) return
      if (draft.value === text) edit('')
      await refresh()
    } catch (cause) {
      if (request === generation) error.value = extractApiError(cause).message
    } finally {
      if (request === generation) sending.value = false
    }
    return
  }
  if (intent === 'summary' && pending.value) { error.value = '请先重试尚未提交的问题。'; return }
  const submitted = pending.value || { key: reviewKey(), text: intent === 'summary' ? '请总结本轮练习。' : draft.value.trim(),
    intent, ...(target.value ? { target_attempt_id: target.value } : {}),
    ...(intent === 'question' && targetCard.value ? { target_card_id: targetCard.value } : {}) }
  pending.value = submitted
  persist()
  const originalDraft = draft.value
  const request = generation
  sending.value = true
  error.value = ''
  try {
    const { key: requestKey, ...question } = submitted
    const run = await coachApi.send(props.sessionId, question, requestKey)
    if (request !== generation) return
    if (intent !== 'summary' && draft.value === originalDraft && draft.value.trim() === submitted.text) {
      draft.value = ''
      target.value = undefined
      targetCard.value = undefined
    }
    pending.value = undefined
    active.value = run
    events.value = []
    persist()
    await refresh()
    void connect(run, request)
  } catch (cause) { if (request === generation) error.value = extractApiError(cause).message }
  finally { if (request === generation) sending.value = false }
}
async function retry() {
  error.value = ''
  if (pending.value) return send(pending.value.intent)
  if (!active.value) return refresh()
  try {
    if (['failed', 'cancelled'].includes(active.value.status)) {
      active.value = await coachApi.retry(active.value.id)
      events.value = []
    }
    void connect(active.value)
  } catch (cause) { error.value = extractApiError(cause).message }
}
async function cancel() {
  if (!active.value) return
  try {
    await coachApi.cancel(active.value.id)
    connection?.abort()
    active.value.status = 'cancelled'
    await refresh()
  } catch (cause) { error.value = extractApiError(cause).message }
}
async function finish() {
  try { await coachApi.finish(props.sessionId); await refresh() }
  catch (cause) { error.value = extractApiError(cause).message }
}
function messageEvents(details: Record<string, unknown>, text: string): Pick<CoachEvent, 'kind' | 'data'>[] {
  return details.content_events as CoachEvent[] || [
    ...(details.tool_events as CoachEvent[] || []), { kind: 'text_delta', data: { text } },
  ]
}
function poll() {
  timer = setTimeout(async () => { if (!disposed) { await refresh(); poll() } }, 5000)
}
watch(() => props.sessionId, () => {
  generation++
  connection?.abort()
  clearTimeout(timer)
  active.value = undefined
  sending.value = false
  error.value = ''
  events.value = []
  pending.value = undefined
  draft.value = ''
  target.value = undefined
  targetCard.value = undefined
  view.value = undefined
  try {
    const saved = JSON.parse(sessionStorage.getItem(key()) || 'null')
    if (saved) {
      draft.value = saved.draft || ''
      target.value = saved.target
      targetCard.value = saved.targetCard
      pending.value = saved.pending
    }
  } catch { /* An invalid local draft never prevents server recovery. */ }
  void refresh()
  poll()
}, { immediate: true })
onBeforeUnmount(() => { disposed = true; generation++; connection?.abort(); clearTimeout(timer) })
</script>

<template>
  <button
    type="button"
    data-testid="coach-toggle"
    class="fixed bottom-6 right-5 z-30 rounded-full bg-slate-900 px-5 py-3 text-sm text-white shadow-lg"
    @click="open = !open"
  >
    口语教练
  </button>
  <aside
    v-show="open"
    aria-label="口语教练"
    class="fixed bottom-20 right-3 z-30 flex h-[min(75dvh,680px)] w-[min(420px,calc(100vw-24px))] flex-col rounded-xl border border-slate-200 bg-white text-slate-800 shadow-xl"
  >
    <header class="flex items-center justify-between border-b px-4 py-3">
      <strong>口语教练</strong><button
        type="button"
        aria-label="收起口语教练"
        @click="open = false"
      >
        收起
      </button>
    </header>
    <div
      class="min-h-0 flex-1 space-y-4 overflow-y-auto p-4"
      aria-live="polite"
    >
      <p
        v-if="!view?.messages.length"
        class="text-sm text-slate-500"
      >
        完成练习后可在这里追问，反馈会随本轮保留。
      </p>
      <div
        v-for="message in view?.messages"
        :key="message.id"
        class="space-y-2 rounded-md p-2 text-sm"
        :class="message.kind === 'user' ? 'ml-6 bg-slate-50' : ''"
      >
        <CoachContent
          :events="messageEvents(message.details, message.text)"
          :markdown="message.kind !== 'user'"
        />
        <CoachDraftText
          v-if="message.kind === 'assistant' && (message.details.card_draft || message.details.deck_draft || message.details.card_batch_draft)"
          :details="message.details as CoachDraftDetails"
          :latest="message.id === latestReply?.id"
        />
        <button
          v-for="reference in message.references"
          :key="reference.attempt_id"
          type="button"
          class="mr-2 text-xs text-sky-700 underline"
          @click="emit('reference', reference)"
        >
          回看对应练习 →
        </button>
      </div>
      <div
        v-if="streamVisible"
        class="space-y-2 text-sm"
      >
        <CoachContent :events="events" />
        <p
          v-if="busy"
          class="text-xs text-slate-400"
        >
          正在回复… <button
            type="button"
            class="underline"
            @click="cancel"
          >
            取消
          </button>
        </p>
      </div>
      <div
        v-if="error"
        role="alert"
        class="text-sm text-amber-700"
      >
        {{ error }} <button
          type="button"
          class="underline"
          @click="retry"
        >
          重试
        </button>
      </div>
    </div>
    <div class="space-y-2 border-t p-3">
      <p
        v-if="target"
        class="text-xs text-slate-500"
      >
        讨论已绑定作答 <button
          type="button"
          class="underline"
          @click="emit('reference', { attempt_id: target, card_id: '', deck_id: '', type: 'attempt' })"
        >
          回看
        </button>
      </p>
      <textarea
        :value="draft"
        aria-label="输入教练问题"
        rows="2"
        placeholder="提问，或请教练建卡、改卡、新建牌组"
        class="w-full resize-none rounded border border-slate-200 p-2 text-sm"
        @input="edit(($event.target as HTMLTextAreaElement).value)"
        @keydown="draftKeydown"
      />
      <div class="flex items-center justify-between gap-2 text-xs">
        <button
          type="button"
          :disabled="busy"
          class="text-slate-600 disabled:opacity-50"
          @click="send('summary')"
        >
          总结本轮
        </button>
        <button
          v-if="!view?.ended_at"
          type="button"
          :disabled="busy"
          class="text-slate-500"
          @click="finish"
        >
          结束本轮
        </button>
        <button
          v-else
          type="button"
          class="text-slate-600"
          @click="emit('newRound')"
        >
          开始新一轮
        </button>
        <button
          type="button"
          data-testid="coach-send"
          :disabled="busy || !draft.trim()"
          class="rounded bg-slate-900 px-4 py-2 text-white disabled:opacity-40"
          @click="send()"
        >
          发送
        </button>
      </div>
    </div>
  </aside>
</template>
