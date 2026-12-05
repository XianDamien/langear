import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import CoachPanel from '@/components/coach/CoachPanel.vue'
import { coreHttp } from '@/services/coreApi'
vi.mock('@/services/coreApi', async original => ({ ...(await original<typeof import('@/services/coreApi')>()), coreHttp: { get: vi.fn(), post: vi.fn() } }))
beforeEach(() => {
  sessionStorage.clear()
  vi.mocked(coreHttp.get).mockResolvedValue({ data: { session_id: 'session', messages: [], executions: [], ended_at: null } })
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('event: status\ndata: {"status":"failed"}\n\n', { status: 200 })))
  vi.mocked(coreHttp.post).mockResolvedValue({ data: { id: 'run', status: 'pending', generation: 0 } })
})
it('keeps a draft and its Attempt binding across collapse and card changes', async () => {
  const wrapper = mount(CoachPanel, { props: { sessionId: 'session', attemptId: 'attempt-one', cardId: 'card-one', completed: false } })
  await flushPromises()
  await wrapper.get('[data-testid="coach-toggle"]').trigger('click')
  await wrapper.get('textarea').setValue('为什么用过去时？')
  await wrapper.setProps({ attemptId: 'attempt-two', cardId: 'card-two' })
  expect(wrapper.text()).toContain('讨论已绑定作答')
  await wrapper.get('[aria-label="收起口语教练"]').trigger('click')
  await wrapper.get('[data-testid="coach-toggle"]').trigger('click')
  expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe('为什么用过去时？')
  vi.mocked(coreHttp.post).mockRejectedValueOnce(new Error('offline'))
  await wrapper.get('[data-testid="coach-send"]').trigger('click')
  await flushPromises()
  expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe('为什么用过去时？')
  expect(vi.mocked(coreHttp.post).mock.calls[0]?.[1]).toMatchObject({
    text: '为什么用过去时？', target_attempt_id: 'attempt-one', target_card_id: 'card-one',
  })
  expect(wrapper.find('[aria-label*="语音"]').exists()).toBe(false)
  wrapper.unmount()
})

it('sends the draft on Enter and keeps Shift+Enter for newlines', async () => {
  const wrapper = mount(CoachPanel, { props: { sessionId: 'session', attemptId: 'attempt-one', completed: false } })
  await flushPromises()
  await wrapper.get('[data-testid="coach-toggle"]').trigger('click')
  const textarea = wrapper.get('textarea')
  await textarea.setValue('为什么用过去时？')
  await textarea.trigger('keydown', { key: 'Enter', shiftKey: true })
  expect(coreHttp.post).not.toHaveBeenCalled()
  await textarea.trigger('keydown', { key: 'Enter' })
  await flushPromises()
  expect(vi.mocked(coreHttp.post).mock.calls[0]?.[0]).toBe('/study-sessions/session/coach/executions')
  expect(vi.mocked(coreHttp.post).mock.calls[0]?.[1]).toMatchObject({ text: '为什么用过去时？' })
  wrapper.unmount()
})

it('keeps a newly edited question while the previous submit resolves', async () => {
  const wrapper = mount(CoachPanel, { props: { sessionId: 'session', attemptId: 'attempt-one', completed: false } })
  await flushPromises()
  await wrapper.get('[data-testid="coach-toggle"]').trigger('click')
  await wrapper.get('textarea').setValue('第一个问题')
  let resolve!: (value: { data: object }) => void
  vi.mocked(coreHttp.post).mockImplementationOnce(() => new Promise(done => { resolve = done }))
  await wrapper.get('[data-testid="coach-send"]').trigger('click')
  await wrapper.setProps({ attemptId: 'attempt-two' })
  await wrapper.get('textarea').setValue('第二个问题')
  resolve({ data: { id: 'run', status: 'failed', generation: 1 } })
  await flushPromises()
  expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe('第二个问题')
  wrapper.unmount()
})

it('keeps a concurrent draft bound to its original Attempt when the first send succeeds', async () => {
  const wrapper = mount(CoachPanel, { props: { sessionId: 'session', attemptId: 'attempt-one', completed: false } })
  await flushPromises()
  await wrapper.get('[data-testid="coach-toggle"]').trigger('click')
  await wrapper.get('textarea').setValue('第一个问题')
  let resolve!: (value: { data: object }) => void
  vi.mocked(coreHttp.post).mockImplementationOnce(() => new Promise(done => { resolve = done }))
  await wrapper.get('[data-testid="coach-send"]').trigger('click')
  await wrapper.get('textarea').setValue('后续问题')
  await wrapper.setProps({ attemptId: 'attempt-two' })
  resolve({ data: { id: 'run', status: 'failed', generation: 1 } })
  await flushPromises()
  expect(wrapper.text()).toContain('讨论已绑定作答')
  wrapper.unmount()
})

it('restores text and tool activity in their original event order', async () => {
  vi.mocked(coreHttp.get).mockResolvedValue({ data: { session_id: 'session', executions: [], ended_at: null, messages: [{
    id: 'answer', kind: 'assistant', text: '先分析。再解释。', references: [], details: { content_events: [
      { kind: 'text_delta', data: { text: '先分析。' } },
      { kind: 'tool_start', data: { call_id: 'read', label: '读取证据', status: 'running' } },
      { kind: 'tool_end', data: { call_id: 'read', label: '读取证据', status: 'completed', summary: '已读取' } },
      { kind: 'text_delta', data: { text: '再解释。' } },
    ] },
  }] } })
  const wrapper = mount(CoachPanel, { props: { sessionId: 'session', completed: false } })
  await flushPromises()
  const content = wrapper.get('[aria-live="polite"]').text()
  expect(content.indexOf('先分析。')).toBeLessThan(content.indexOf('读取证据'))
  expect(content.indexOf('读取证据')).toBeLessThan(content.indexOf('再解释。'))
  expect(wrapper.findAll('details')).toHaveLength(1)
  wrapper.unmount()
})

it('lists the batch and destination in text and saves only after a confirmation message', async () => {
  const reply = {
    id: 'draft', kind: 'assistant', text: '已整理草稿。', references: [], details: {
      card_batch_draft: {
        cards: [
          { template_key: 'vocabulary_english_to_chinese', fields: { word: 'apple', meaning: '苹果' } },
          { template_key: 'sentence_translation', fields: { english: 'I went home.', chinese: '我回家了。' } },
        ],
        deck_path: ['无耻之徒', '单词'], new_deck: { name: '单词', parent_path: ['无耻之徒'] },
      },
    },
  }
  const view = { session_id: 'session', executions: [], ended_at: null, messages: [reply] }
  vi.mocked(coreHttp.get).mockResolvedValue({ data: view })
  const wrapper = mount(CoachPanel, { props: { sessionId: 'session', completed: false } })
  await flushPromises()
  await wrapper.get('[data-testid="coach-toggle"]').trigger('click')
  expect(wrapper.text()).toContain('添加 2 张卡到新牌组「无耻之徒 / 单词」')
  expect(wrapper.text()).toContain('I went home.')
  expect(wrapper.text()).toContain('回复「确认」保存')
  expect(wrapper.find('select').exists()).toBe(false)
  expect(coreHttp.post).not.toHaveBeenCalled()

  const receipt = { deck_id: 'new', card_ids: ['one', 'two'] }
  vi.mocked(coreHttp.post).mockResolvedValueOnce({ data: receipt })
  vi.mocked(coreHttp.get).mockResolvedValue({ data: { ...view, messages: [{ ...reply,
    details: { ...reply.details, draft_confirmation: receipt },
  }] } })
  await wrapper.get('textarea').setValue('确认')
  await wrapper.get('[data-testid="coach-send"]').trigger('click')
  await flushPromises()
  expect(coreHttp.post).toHaveBeenCalledExactlyOnceWith('/coach/messages/draft/confirm', {}, { skipErrorMessage: true })
  expect(wrapper.get('[role="status"]').text()).toBe('已保存')
  expect(wrapper.get('textarea').element.value).toBe('')
  wrapper.unmount()
})

it('renders saved coach Markdown with semantic formatting and safe links after reopening', async () => {
  const text = [
    '### 下一步练习', '', '**重点**：练习 *过去时* 和 `came`。', '',
    '1. 先完整听一句。', '2. 再录音。', '', '> I came home.', '',
    '| 原形 | 过去式 |', '| --- | --- |', '| come | came |', '',
    '```text', '<script>alert(1)</script>', '```', '',
    '[参考](https://example.com/grammar)', '[危险](javascript:alert(1))',
    '<img src=x onerror=alert(1)>',
  ].join('\n')
  vi.mocked(coreHttp.get).mockResolvedValue({ data: { session_id: 'session', executions: [], ended_at: null, messages: [
    { id: 'question', kind: 'user', text: '**这是用户原文**', references: [], details: {} },
    { id: 'answer', kind: 'assistant', text, references: [], details: {} },
  ] } })
  const wrapper = mount(CoachPanel, { props: { sessionId: 'session', completed: false } })
  await flushPromises()
  expect(wrapper.get('h3').text()).toBe('下一步练习')
  expect(wrapper.get('.coach-markdown strong').text()).toBe('重点')
  expect(wrapper.get('em').text()).toBe('过去时')
  expect(wrapper.findAll('ol > li')).toHaveLength(2)
  expect(wrapper.get('blockquote').text()).toBe('I came home.')
  expect(wrapper.get('table').text()).toContain('come')
  expect(wrapper.get('pre code').text()).toContain('<script>')
  expect(wrapper.get('a').attributes()).toMatchObject({ href: 'https://example.com/grammar', target: '_blank', rel: 'noopener noreferrer' })
  expect(wrapper.find('a[href^="javascript:"]').exists()).toBe(false)
  expect(wrapper.find('script,img').exists()).toBe(false)
  expect(wrapper.text()).toContain('**这是用户原文**')
  wrapper.unmount()
})

it('renders Markdown across streamed text deltas while the answer is arriving', async () => {
  vi.mocked(coreHttp.get).mockResolvedValue({ data: { session_id: 'session', messages: [], ended_at: null, executions: [
    { id: 'run', status: 'running', generation: 1 },
  ] } })
  let stream!: ReadableStreamDefaultController<Uint8Array>
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(new ReadableStream<Uint8Array>({
    start(controller) { stream = controller },
  }))))
  const wrapper = mount(CoachPanel, { props: { sessionId: 'session', completed: false } })
  await flushPromises()
  await wrapper.get('[data-testid="coach-toggle"]').trigger('click')
  const delta = (sequence: number, text: string) => stream.enqueue(new TextEncoder().encode(
    'event: message\ndata: ' + JSON.stringify({ sequence, generation: 1, kind: 'text_delta', data: { text } }) + '\n\n',
  ))
  delta(1, '### 练习建议\n\n**先')
  await flushPromises()
  expect(wrapper.get('h3').text()).toBe('练习建议')
  expect(wrapper.text()).toContain('**先')
  delta(2, '听一句**，再录音。\n\n- 完整复述')
  await flushPromises()
  expect(wrapper.get('.coach-markdown strong').text()).toBe('先听一句')
  expect(wrapper.get('ul > li').text()).toBe('完整复述')
  expect(wrapper.text()).not.toContain('**先')
  wrapper.unmount()
  stream.enqueue(new TextEncoder().encode('event: status\ndata: {"status":"succeeded"}\n\n'))
  stream.close()
  await flushPromises()
})
