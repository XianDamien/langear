import { flushPromises, mount } from '@vue/test-utils'
import { expect, it, vi } from 'vitest'
import AttemptHistory from '@/components/coach/AttemptHistory.vue'
import { coreHttp } from '@/services/coreApi'
vi.mock('@/services/coreApi', async original => ({ ...(await original<typeof import('@/services/coreApi')>()), coreHttp: { get: vi.fn(), put: vi.fn() } }))
it('marks only the previous Rating and returns after saving without a success message', async () => {
  vi.mocked(coreHttp.get).mockResolvedValue({ data: {
    attempt: { id: 'attempt', rating: 'good', rating_revision: 1, front_snapshot: { english: 'I came home.' }, back_snapshot: {}, input_snapshot: { type: 'none' }, asr_status: 'skipped', ai_status: 'skipped' },
    card: {}, card_schedule_revision: 1, correction: { allowed: true, reason: null },
    rating_options: ['again', 'hard', 'good', 'easy'].map(rating => ({ rating, display_interval: '15m' })),
  } })
  vi.mocked(coreHttp.put).mockResolvedValue({ data: {} })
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
