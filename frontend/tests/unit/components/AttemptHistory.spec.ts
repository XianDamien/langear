import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import AttemptHistory from '@/components/coach/AttemptHistory.vue'
import { coreHttp } from '@/services/coreApi'
vi.mock('@/services/coreApi', async original => ({ ...(await original<typeof import('@/services/coreApi')>()), coreHttp: { get: vi.fn(), put: vi.fn(), post: vi.fn() } }))
beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(coreHttp.get).mockResolvedValue({ data: {
    attempt: { id: 'attempt', rating: 'good', rating_revision: 1, front_snapshot: { word: 'home' }, back_snapshot: { word: 'home', meaning: '家' }, input_snapshot: { type: 'none' }, asr_status: 'skipped', ai_status: 'skipped' },
    card: { id: 'card', card_template_key: 'vocabulary_english_to_chinese', front: { word: 'home' }, back: { word: 'home', meaning: '家' } }, card_schedule_revision: 1, correction: { allowed: true, reason: null },
    rating_options: ['again', 'hard', 'good', 'easy'].map(rating => ({ rating, display_interval: '15m' })),
  } })
  vi.mocked(coreHttp.put).mockResolvedValue({ data: {} })
})

it('opens the original retelling back with transcript comparison, paired audio and one feedback panel', async () => {
  const initial = (await vi.mocked(coreHttp.get)('/attempts/attempt/history')).data
  vi.mocked(coreHttp.get).mockImplementation(async url => ({ data: String(url).includes('/media-assets/') ? { url: '/audio.wav' } : {
    ...initial, card: { id: 'card', card_template_key: 'sentence_retelling', front: { reference_audio: 'new-reference' }, back: { english: 'Edited after practice.' } },
    attempt: { ...initial.attempt, front_snapshot: { reference_audio: 'original-reference' },
      back_snapshot: { english: 'I came home.', chinese: '我回家了。' }, media_asset_id: 'recording',
      input_snapshot: { type: 'audio' }, asr_status: 'succeeded', asr_result: { text: 'I come home.' },
      ai_status: 'succeeded', ai_feedback: { completeness: '注意过去时', pronunciation: '发音清晰', fluency: '语流自然' } },
  } }))
  const wrapper = mount(AttemptHistory, { props: { attemptId: 'attempt' } })
  await flushPromises()
  expect(wrapper.find('[data-testid="card-back-container"]').exists()).toBe(true)
  expect(wrapper.text()).toContain('I came home.')
  expect(wrapper.text()).toContain('I come home.')
  expect(wrapper.text()).not.toContain('Edited after practice.')
  expect(wrapper.text()).toContain('原音频')
  expect(wrapper.text()).toContain('我的录音')
  expect(wrapper.text().match(/注意过去时/g)).toHaveLength(1)
  expect(wrapper.find('[data-testid="study-rating-bar"]').exists()).toBe(true)
  expect(wrapper.find('[data-testid="record-toggle"]').exists()).toBe(false)
  wrapper.unmount()
})
it.each(['original-reference', 'recording'])('lets learners retry a failed %s URL on the historical back', async failedId => {
  const initial = (await vi.mocked(coreHttp.get)('/attempts/attempt/history')).data
  let failed = false
  vi.mocked(coreHttp.get).mockImplementation(async url => {
    if (String(url).includes('/media-assets/')) {
      if (String(url).includes('/' + failedId + '/') && !failed) { failed = true; throw new Error('offline') }
      return { data: { url: String(url).includes('/recording/') ? '/recording.wav' : '/reference.wav' } }
    }
    return { data: { ...initial, card: { ...initial.card, card_template_key: 'sentence_retelling' },
      attempt: { ...initial.attempt, front_snapshot: { reference_audio: 'original-reference' },
        back_snapshot: { english: 'I came home.' }, media_asset_id: 'recording', input_snapshot: { type: 'audio' } },
    } }
  })
  const wrapper = mount(AttemptHistory, { props: { attemptId: 'attempt' } })
  await flushPromises()
  expect(wrapper.get('[role="alert"]').text()).toContain('音频加载失败')
  await wrapper.get('[role="alert"] button').trigger('click')
  await flushPromises()
  expect(wrapper.find('[role="alert"]').exists()).toBe(false)
  expect(wrapper.get('button[aria-label="播放我的录音"]').attributes('disabled')).toBeUndefined()
  expect(wrapper.get('button[aria-label="播放原音频"]').attributes('disabled')).toBeUndefined()
  expect(wrapper.findAll('audio').map(audio => audio.attributes('src'))).toEqual(expect.arrayContaining(['/recording.wav', '/reference.wav']))
  wrapper.unmount()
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
  initial.card.card_template_key = 'sentence_retelling'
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
