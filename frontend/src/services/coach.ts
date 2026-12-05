import { API_BASE_URL, coreHttp } from './coreApi'
export interface AttemptReference { attempt_id: string; card_id: string; deck_id: string; type: string }
export interface CoachMessage { id: string; kind: string; text: string; references: AttemptReference[]; details: Record<string, unknown>; created_at: string }
export interface CoachExecution { id: string; question: string; status: string; generation: number; error_code?: string }
export interface CoachView { session_id: string; ended_at: string | null; messages: CoachMessage[]; executions: CoachExecution[] }
export interface CoachEvent { sequence: number; generation: number; kind: string; data: { text?: string; call_id?: string; name?: string; label?: string; status?: string; summary?: string } }
type CoachDraftReceipt = { deck_id?: string; card_ids?: string[] }
export type CoachCardFields = { fields: Record<string, string>; template_key: string }
export type CoachCardDraft = CoachCardFields & { saved?: CoachDraftReceipt } & (
  { kind: 'create'; deck_id: string } |
  { kind: 'edit'; before: Record<string, string>; card_count: number; original_prompt: string }
)
export type CoachDeckDraft = { name: string; parent_path: string[]; saved?: CoachDraftReceipt }
export type CoachCardBatchDraft = { cards: CoachCardFields[]; deck_path: string[]; new_deck: CoachDeckDraft | null }
export type CoachDraftDetails = {
  card_draft?: CoachCardDraft
  deck_draft?: CoachDeckDraft
  card_batch_draft?: CoachCardBatchDraft
  draft_confirmation?: CoachDraftReceipt
}
export interface CoachQuestion { text: string; intent: string; target_attempt_id?: string; target_card_id?: string }

export const coachApi = {
  view: async (id: string) => (await coreHttp.get<CoachView>('/study-sessions/' + id + '/coach', { skipErrorMessage: true })).data,
  send: async (id: string, body: CoachQuestion, key: string) =>
    (await coreHttp.post<CoachExecution>('/study-sessions/' + id + '/coach/executions', body, { headers: { 'Idempotency-Key': key }, skipErrorMessage: true })).data,
  confirmDraft: async (messageId: string) =>
    (await coreHttp.post<CoachDraftReceipt>(`/coach/messages/${messageId}/confirm`, {}, { skipErrorMessage: true })).data,
  run: async (id: string) => (await coreHttp.post<CoachExecution>('/coach/executions/' + id + '/run', {}, { skipErrorMessage: true })).data,
  retry: async (id: string) => (await coreHttp.post<CoachExecution>('/coach/executions/' + id + '/retry', {}, { skipErrorMessage: true })).data,
  cancel: async (id: string) => (await coreHttp.post('/coach/executions/' + id + '/cancel', {}, { skipErrorMessage: true })).data,
  finish: async (id: string) => (await coreHttp.post('/study-sessions/' + id + '/finish', {}, { skipErrorMessage: true })).data,
}

export async function followCoach(id: string, after: number, signal: AbortSignal, event: (item: CoachEvent) => void): Promise<string> {
  const response = await fetch(API_BASE_URL + '/coach/executions/' + id + '/events?after=' + after, { credentials: 'include', signal })
  if (!response.ok || !response.body) throw new Error('回复连接中断，可重试恢复。')
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let pending = ''
  let status = ''
  try {
    while (true) {
      const chunk = await reader.read()
      if (chunk.done) break
      pending += decoder.decode(chunk.value, { stream: true })
      let end: number
      while ((end = pending.indexOf('\n\n')) >= 0) {
        const block = pending.slice(0, end); pending = pending.slice(end + 2)
        const data = block.split('\n').find(line => line.startsWith('data: '))?.slice(6)
        if (!data) continue
        if (block.includes('event: status')) status = (JSON.parse(data) as { status: string }).status
        else event(JSON.parse(data) as CoachEvent)
      }
    }
    if (!status) throw new Error('回复连接中断，可重试恢复。')
    return status
  } finally { await reader.cancel().catch(() => {}); reader.releaseLock() }
}
