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
  const wrapper = mount(CoachPanel, { props: { sessionId: 'session', attemptId: 'attempt-one', completed: false } })
  await flushPromises()
  await wrapper.get('[data-testid="coach-toggle"]').trigger('click')
  await wrapper.get('textarea').setValue('为什么用过去时？')
  await wrapper.setProps({ attemptId: 'attempt-two' })
  expect(wrapper.text()).toContain('讨论已绑定作答')
  await wrapper.get('[aria-label="收起口语教练"]').trigger('click')
  await wrapper.get('[data-testid="coach-toggle"]').trigger('click')
  expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe('为什么用过去时？')
  vi.mocked(coreHttp.post).mockRejectedValueOnce(new Error('offline'))
  await wrapper.get('[data-testid="coach-send"]').trigger('click')
  await flushPromises()
  expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe('为什么用过去时？')
  expect(vi.mocked(coreHttp.post).mock.calls[0]?.[1]).toMatchObject({ text: '为什么用过去时？', target_attempt_id: 'attempt-one' })
  expect(wrapper.find('[aria-label*="语音"]').exists()).toBe(false)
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
