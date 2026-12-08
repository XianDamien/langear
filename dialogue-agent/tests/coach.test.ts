import { createServer } from 'node:http'
import { once } from 'node:events'
import { expect, it } from 'vitest'
import { createCoachRunner } from '../src/coach.js'

it.each(['list_session_records', 'list_lesson_cards', 'create_card_draft', 'edit_card_draft', 'create_deck_draft', 'create_cards_draft'])('Pi forwards %s results to the Python Gemini bridge', async (toolName) => {
  const requests: { path: string; body: any }[] = []
  const lessonTool = toolName === 'list_lesson_cards'
  const draftTool = !lessonTool && toolName !== 'list_session_records'
  const args = draftTool ? { fields: { word: 'home' } } : { offset: 0, limit: 10 }
  const parameters = { type: 'object', properties: draftTool ? { fields: { type: 'object' } }
    : { offset: { type: 'integer' }, limit: { type: 'integer' } } }
  const evidence = lessonTool ? { cards: [{ note_id: 'n1', fields: { english: 'I came home.' } }], next_offset: null, total: 1 }
    : { records: [{ attempt_id: 'a1', feedback: { summary: '过去时' } }], next_offset: null, total: 1 }
  const expectedToolText = lessonTool ? 'I came home.' : draftTool ? 'home' : '过去时'
  const backend = createServer(async (req, res) => {
    let raw = ''
    for await (const chunk of req) raw += chunk
    const body = raw ? JSON.parse(raw) : {}
    requests.push({ path: req.url!, body })
    if (req.headers['x-coach-capability'] !== 'execution-secret') { res.writeHead(403).end(); return }
    if (req.url?.endsWith('/context')) res.end(JSON.stringify({ system_prompt: 'Use evidence. Submit via respond.',
      question: '解释这个错误', intent: 'question', history: [],
      tools: draftTool || lessonTool ? [{ name: toolName, description: 'Authorized tool', parameters }] : [],
      snapshot: { recent_feedback: [{ feedback: { summary: '过去时' } }] } }))
    else if (req.url?.endsWith('/tool')) res.end(JSON.stringify(draftTool ? { fields: args.fields } : evidence))
    else {
      const final = body.context.messages.some((m: any) => m.role === 'toolResult' && m.toolName === 'respond')
      if (final) {
        res.write(JSON.stringify({ kind: 'delta', text: 'came ' }) + '\n')
        res.write(JSON.stringify({ kind: 'delta', text: '表示过去。' }) + '\n')
        res.end(JSON.stringify({ kind: 'message', content: [{ type: 'text', text: 'came 表示过去。' }], model: 'gemini-3.8-flash' }) + '\n')
        return
      }
      const second = body.context.messages.some((m: any) => m.role === 'toolResult')
      const part = second
        ? { type: 'toolCall', id: 'answer', name: 'respond', arguments: { attempt_ids: lessonTool ? [] : ['a1'], is_summary: false } }
        : { type: 'toolCall', id: 'read', name: toolName, arguments: args, thoughtSignature: 'c2ln' }
      res.end(JSON.stringify({ kind: 'message', content: [part], model: 'gemini-3.8-flash', usage: {} }) + '\n')
    }
  }).listen(0, '127.0.0.1')
  await once(backend, 'listening')
  const address = backend.address() as { port: number }
  const events: { kind: string; data: any }[] = []
  try {
    const result = await createCoachRunner()({ execution_id: 'run1', capability: 'execution-secret', callback_url: 'http://127.0.0.1:' + address.port },
      event => { events.push(event) }, new AbortController().signal)
    expect(result.text).toBe('came 表示过去。')
    expect(result.attempt_ids).toEqual(lessonTool ? [] : ['a1'])
    expect(events.filter(e => e.kind === 'text_delta').map(e => e.data.text)).toEqual(['came ', '表示过去。'])
    expect(events.filter(e => e.kind === 'tool_start').map(e => e.data.name)).toEqual([toolName])
    expect(events.find(e => e.kind === 'tool_end')?.data.status).toBe('completed')
    expect(requests.find(r => r.path.endsWith('/tool'))?.body).toEqual({ name: toolName, arguments: args })
    const calls = requests.filter(r => r.path.endsWith('/model'))
    expect(calls).toHaveLength(3)
    expect(calls[1]!.body.context.messages.find((m: any) => m.role === 'toolResult').content[0].text).toContain(expectedToolText)
    expect(calls[1]!.body.context.messages.find((m: any) => m.role === 'assistant').content[0].thoughtSignature).toBe('c2ln')
  } finally { backend.closeAllConnections(); backend.close() }
})
