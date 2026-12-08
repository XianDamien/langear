import { describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { createMemoryHistory, createRouter } from 'vue-router'
import DashboardView from '@/views/DashboardView.vue'
import RecentDecks from '@/components/dashboard/RecentDecks.vue'
import type { DeckTreeNode, DeckTreeRow } from '@/services/content'
import { mountWithApp } from '../../helpers/mountWithApp'

vi.mock('@/components/dashboard/ActivityChart.vue', () => ({ default: { template: '<div />' } }))

const joinedId = '01900000-0000-7000-8000-000000000001'
const otherId = '01900000-0000-7000-8000-000000000002'
const recentId = '01900000-0000-7000-8000-000000000003'
const cardId = '01900000-0000-7000-8000-000000000004'
const stats = {
  points: 10, reviewsPending: 4, streakDays: 3, dailyGoal: 20,
  dailyDone: 10, todayNew: 4, todayReview: 6, todayDone: 10,
}

function row(id: string, name: string, joined: boolean, reviewCards = 2, parents: string[] = []): DeckTreeRow {
  return {
    id, name, parent_id: parents.at(-1) ?? null, kind: 'standard', in_my_courses: joined,
    depth: parents.length, path: [...parents, id],
    stats: { note_count: 5, total_cards: 5, selected_cards: 5, new_cards: 2, learning_cards: 1, review_cards: reviewCards, completed_cards: 1, due_cards: 5 },
  }
}

async function mountDashboard(reviewCards = 2, withCourses = true, additionalRows: DeckTreeRow[] = []) {
  const rows = withCourses
    ? [row(joinedId, '已加入的牌组', true, reviewCards), row(otherId, '未加入的牌组', false), ...additionalRows]
    : []
  function buildTree(parentId: string | null): DeckTreeNode[] {
    return rows.filter(deck => deck.parent_id === parentId)
      .map(deck => ({ ...deck, children: buildTree(deck.id) }))
  }
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/dashboard', component: DashboardView },
      { path: '/review/:deckId', name: 'DeckReview', component: { template: '<div />' } },
      { path: '/cards/:cardId', name: 'CardDetail', component: { template: '<div />' } },
      { path: '/library', component: { template: '<div />' } },
    ],
  })
  await router.push('/dashboard')
  const wrapper = mountWithApp(DashboardView, {
    pinia: {
      initialState: {
        dashboard: { stats, weeklyTrend: [], heatmap: [], leaderboard: [], loading: false, error: null },
        decks: {
          rows,
          tree: buildTree(null),
          cardsByDeck: {}, loading: false, saving: false, error: null,
        },
      },
    },
    global: { plugins: [router] },
  })
  await flushPromises()
  return { wrapper, router }
}

describe('dashboard courses', () => {
  it('shows only joined core decks and starts their UUID review', async () => {
    const { wrapper, router } = await mountDashboard()
    const recent = wrapper.getComponent(RecentDecks)
    expect(recent.text()).toContain('已加入的牌组')
    expect(recent.text()).not.toContain('未加入的牌组')
    expect(recent.props('decks')).toMatchObject([{ id: joinedId, newCards: 2, reviewCards: 3, totalCards: 5 }])
    expect(recent.get('li').find('p').exists()).toBe(false)
    await recent.get('button').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe(`/review/${joinedId}`)
    wrapper.unmount()
  })

  it('puts the most recently practiced deck first and resumes its saved card', async () => {
    const root = row('root', '英语会话', true)
    const unit = row('unit', '单元一', false, 2, [root.id])
    const older = {
      ...row('older', '较早练习', true, 2, [otherId]),
      stats: {
        ...row('older', '', true).stats,
        last_practice: { at: '2026-12-06T14:00:00Z', card_id: cardId, template: 'sentence_translation', pending: false, resume_card_id: null, preview: null },
      },
    }
    const newer = {
      ...row(recentId, '最近练习', false, 2, [root.id, unit.id]),
      stats: {
        ...row(recentId, '', true).stats,
        total_cards: 30, selected_cards: 30, new_cards: 6, remaining_new_cards: 6,
        last_practice: { at: '2026-12-07T12:00:00Z', card_id: cardId, template: 'vocabulary_english_to_chinese', pending: true, resume_card_id: cardId, preview: 'journey' },
        practice_progress: { template: 'vocabulary_english_to_chinese', selected_cards: 10, remaining_new_cards: 2, review_cards: 1 },
      },
    }
    const hidden = row('hidden', '未加入的同级牌组', false, 2, [otherId])
    const { wrapper, router } = await mountDashboard(2, true, [root, unit, older, newer, hidden])
    const recent = wrapper.getComponent(RecentDecks)
    expect(recent.findAll('h3').map(title => title.text())).toEqual(['最近练习', '较早练习', '已加入的牌组'])
    const latest = recent.get('li')
    expect(latest.get('p').text()).toBe('英语会话 / 单元一')
    expect(recent.findAll('li')[1].get('p').text()).toBe('未加入的牌组')
    expect(latest.text()).toContain('待评分')
    expect(latest.text()).not.toContain('journey')
    expect(latest.text()).not.toContain('·')
    expect(recent.findAll('li a')).toHaveLength(0)
    expect(latest.text()).toContain('已学 8 / 10 张')
    expect(latest.text()).toContain('剩余新卡 2')
    expect(latest.text()).toContain('待复习 1')
    expect(latest.get('progress').attributes()).toMatchObject({ max: '10', value: '8' })
    await latest.get('button').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value).toMatchObject({
      path: `/review/${recentId}`, query: { template: 'vocabulary_english_to_chinese', card: cardId },
    })
    wrapper.unmount()
  })

  it('shows the empty state with a library entry point', async () => {
    const { wrapper } = await mountDashboard(2, false)
    const recent = wrapper.getComponent(RecentDecks)
    expect(recent.findAll('li')).toHaveLength(0)
    expect(recent.text()).toContain('还没有加入课程')
    expect(recent.get('a').attributes('href')).toBe('/library')
    wrapper.unmount()
  })

  it('lists lessons with due review cards in a dialog and starts one', async () => {
    const { wrapper, router } = await mountDashboard()
    const reviewAll = wrapper.findAll('button').find(item => item.text() === '立即复习')
    expect(reviewAll).toBeTruthy()
    await reviewAll!.trigger('click')
    const dialog = wrapper.get('[role="dialog"]')
    expect(dialog.text()).toContain('已加入的牌组')
    expect(dialog.text()).not.toContain('未加入的牌组')
    expect(dialog.text()).toContain('2')
    const start = dialog.findAll('button').find(item => item.text() === '开始复习')
    expect(start).toBeTruthy()
    await start!.trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe(`/review/${joinedId}`)
    expect(wrapper.find('[role="dialog"]').exists()).toBe(false)
    wrapper.unmount()
  })

  it('shows an empty dialog when nothing is due', async () => {
    const { wrapper } = await mountDashboard(0)
    const reviewAll = wrapper.findAll('button').find(item => item.text() === '立即复习')
    await reviewAll!.trigger('click')
    expect(wrapper.get('[role="dialog"]').text()).toContain('当前没有到期的复习卡片')
    wrapper.unmount()
  })
})
