import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, expect, it, vi } from 'vitest'
import CoachCardPreview from '@/components/coach/CoachCardPreview.vue'
import { coreHttp } from '@/services/coreApi'

vi.mock('@/services/coreApi', async original => ({
  ...(await original<typeof import('@/services/coreApi')>()),
  coreHttp: { get: vi.fn(), post: vi.fn() },
}))

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(coreHttp.post).mockResolvedValue({ data: { note_id: 'note', card_ids: ['card'] } })
})

it('previews an editable sentence draft and saves to the selected deck', async () => {
  vi.mocked(coreHttp.get).mockResolvedValue({ data: { decks: [
    { id: 'current', kind: 'standard', name: '本轮牌组' },
    { id: 'target', kind: 'standard', name: '错题复习' },
    { id: 'filtered', kind: 'filtered', name: '筛选牌组' },
  ] } })
  const wrapper = mount(CoachCardPreview, { props: { messageId: 'message', draft: {
    kind: 'create', deck_id: 'current', template_key: 'sentence_translation',
    fields: { english: 'I went home.', chinese: '我回家了。' },
  } } })
  await wrapper.get('button').trigger('click')
  await flushPromises()
  expect(coreHttp.post).not.toHaveBeenCalled()
  expect(wrapper.text()).not.toContain('筛选牌组')
  await wrapper.get('select').setValue('target')
  await wrapper.get('textarea').setValue('I went home yesterday.')
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(coreHttp.post).toHaveBeenCalledOnce()
  expect(coreHttp.post).toHaveBeenCalledWith('/coach/messages/message/card-draft/save', {
    fields: { english: 'I went home yesterday.', chinese: '我回家了。' }, deck_id: 'target',
  }, { skipErrorMessage: true })
  expect(wrapper.get('[role="status"]').text()).toBe('卡片已添加')
})

it('shows the original edit values and the impact on cards sharing the note', async () => {
  const wrapper = mount(CoachCardPreview, { props: { messageId: 'message', draft: {
    kind: 'edit', card_count: 2, template_key: 'vocabulary_english_to_chinese',
    original_prompt: 'apple', before: { meaning: '旧解释' }, fields: { meaning: '新解释' },
  } } })
  await wrapper.get('button').trigger('click')
  expect(wrapper.text()).toContain('原释义：旧解释')
  expect(wrapper.text()).toContain('apple')
  expect(wrapper.text()).toContain('这条笔记生成了 2 张卡')
  expect(coreHttp.post).not.toHaveBeenCalled()
  await wrapper.get('form').trigger('submit')
  await flushPromises()
  expect(coreHttp.post).toHaveBeenCalledWith('/coach/messages/message/card-draft/save',
    { fields: { meaning: '新解释' } }, { skipErrorMessage: true })
  expect(wrapper.get('[role="status"]').text()).toBe('卡片修改已保存')
})
