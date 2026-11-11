import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import AttemptHistory from '@/components/coach/AttemptHistory.vue'
import { coreHttp } from '@/services/coreApi'
vi.mock('@/services/coreApi', async original => ({ ...(await original<typeof import('@/services/coreApi')>()), coreHttp: { get: vi.fn(), put: vi.fn(), post: vi.fn() } }))
beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(coreHttp.get).mockResolvedValue({ data: {
    attempt: { id: 'attempt', rating: 'good', rating_revision: 1, front_snapshot: { english: 'I came home.' }, back_snapshot: {}, input_snapshot: { type: 'none' }, asr_status: 'skipped', ai_status: 'skipped' },
    card: {}, card_schedule_revision: 1, correction: { allowed: true, reason: null },
    rating_options: ['again', 'hard', 'good', 'easy'].map(rating => ({ rating, display_interval: '15m' })),
  } })
  vi.mocked(coreHttp.put).mockResolvedValue({ data: {} })
})
it('marks only the previous Rating and returns after saving without a success message', async () => {
  const wrapper = mount(AttemptHistory, { props: { attemptId: 'attempt' } })
  await flushPromises()
  expect(wrapper.get('[data-testid="rate-good"]').attributes('aria-pressed')).toBe('true')
  expect(wrapper.get('[data-testid="rate-again"]').attributes('aria-pressed')).toBe('false')
  await wrapper.get('[data-testid="rate-again"]').trigger('click')
  await flushPromises()
  expect(wrapper.emitted('corrected')).toHaveLength(1)
  expect(wrapper.text()).not.toContain('更正成功')
  expect(vi.mocked(coreHttp.put).mock.calls[0]?.[1]).toMatchObject({ expected_rating: 'good', rating: 'again', rating_revision: 1 })
  wrapper.unmount()
})

it('allows closing a different history while the previous correction is pending', async () => {
  let done!: (value: object) => void
  vi.mocked(coreHttp.put).mockImplementationOnce(() => new Promise(resolve => { done = resolve }))
  const wrapper = mount(AttemptHistory, { props: { attemptId: 'attempt' } })
  await flushPromises()
  await wrapper.get('[data-testid="rate-again"]').trigger('click')
  await wrapper.setProps({ attemptId: 'other' })
  await flushPromises()
  expect(wrapper.get('header button').attributes('disabled')).toBeUndefined()
  done({ data: {} })
  await flushPromises()
  expect(wrapper.emitted('corrected')).toBeUndefined()
  wrapper.unmount()
})

it('saves the newly selected Rating after a failed correction', async () => {
  vi.mocked(coreHttp.put).mockClear().mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({ data: {} })
  const wrapper = mount(AttemptHistory, { props: { attemptId: 'attempt' } })
  await flushPromises()
  await wrapper.get('[data-testid="rate-again"]').trigger('click')
  await flushPromises()
  await wrapper.get('[data-testid="rate-easy"]').trigger('click')
  await flushPromises()
  expect(vi.mocked(coreHttp.put).mock.calls[1]?.[1]).toMatchObject({ rating: 'easy' })
  expect(vi.mocked(coreHttp.put).mock.calls[1]?.[2]?.headers?.['Idempotency-Key']).not.toBe(vi.mocked(coreHttp.put).mock.calls[0]?.[2]?.headers?.['Idempotency-Key'])
  wrapper.unmount()
})

it('ignores a delayed feedback retry after opening another Attempt', async () => {
  const initial = (await vi.mocked(coreHttp.get)('/attempts/attempt/history')).data
  vi.mocked(coreHttp.get).mockResolvedValueOnce({ data: { ...initial, attempt: { ...initial.attempt, ai_status: 'failed' } } })
    .mockResolvedValueOnce({ data: { ...initial, attempt: { ...initial.attempt, id: 'other', rating: 'easy' } } })
  let done!: (value: object) => void
  vi.mocked(coreHttp.post).mockImplementationOnce(() => new Promise(resolve => { done = resolve }))
  const wrapper = mount(AttemptHistory, { props: { attemptId: 'attempt' } })
  await flushPromises()
  await wrapper.get('section[aria-label="作答处理状态"] button').trigger('click')
  await wrapper.setProps({ attemptId: 'other' })
  await flushPromises()
  done({ data: initial.attempt })
  await flushPromises()
  expect(wrapper.get('[data-testid="rate-easy"]').attributes('aria-pressed')).toBe('true')
  wrapper.unmount()
})
