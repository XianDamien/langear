import { test, expect } from '@playwright/test'
import { execFileSync } from 'node:child_process'

test('教练浮窗草稿、历史回看和评分更正保留当前未评分背面', async ({ page }) => {
  const errors: string[] = []
  page.on('pageerror', error => errors.push(error.message))
  await page.goto('/login')
  await page.evaluate(async () => {
    const response = await fetch('/api/v1/auth/register', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email: 'coach-' + Date.now() + '@example.test', password: 'coach-test-password' }) })
    if (!response.ok) throw new Error(await response.text())
  })
  const identity = await page.evaluate(async () => fetch('/api/v1/auth/me').then(r => r.json()))
  const media = JSON.parse(execFileSync('../backend/.venv/bin/python', ['-c', [
    'import json,sys', 'from uuid import UUID', 'from sqlalchemy import create_engine',
    'from sqlalchemy.orm import Session', 'from core.models import MediaAsset,utcnow',
    'engine=create_engine("postgresql+psycopg:///lan30_test_speaking_coach")',
    'with Session(engine) as db, db.begin():',
    ' assets=[MediaAsset(collection_id=UUID(sys.argv[1]),object_key="browser/"+str(i)+"/"+sys.argv[1],kind="audio",lifecycle="temporary" if i else "ready",uploaded_at=utcnow()) for i in range(3)]',
    ' db.add_all(assets)', ' db.flush()', ' print(json.dumps([str(a.id) for a in assets]))',
  ].join('\n'), identity.collection.id], { env: { ...process.env, PYTHONPATH: '../backend' } }).toString()) as string[]
  const setup = await page.evaluate(async (media) => {
    const send = async (method: string, path: string, body?: unknown, key?: string) => {
      const csrf = await fetch('/api/v1/auth/csrf').then(r => r.json())
      const response = await fetch('/api/v1' + path, { method, headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf.csrf_token || '', ...(key ? { 'Idempotency-Key': key } : {}) }, ...(body ? { body: JSON.stringify(body) } : {}) })
      const result = await response.json()
      if (!response.ok) throw new Error(JSON.stringify(result))
      return result
    }
    const decks = await send('GET', '/decks')
    const deckId = decks.decks[0].id
    const key = () => {
      const bytes = crypto.getRandomValues(new Uint8Array(16)); let stamp = Date.now()
      for (let i = 5; i >= 0; i--) { bytes[i] = stamp % 256; stamp = Math.floor(stamp / 256) }
      bytes[6] = (bytes[6]! & 15) | 112; bytes[8] = (bytes[8]! & 63) | 128
      const h = [...bytes].map(v => v.toString(16).padStart(2, '0')).join('')
      return h.slice(0, 8) + '-' + h.slice(8, 12) + '-' + h.slice(12, 16) + '-' + h.slice(16, 20) + '-' + h.slice(20)
    }
    for (const [english, chinese] of [['I came home.', '我回家了。'], ['The river is deep.', '这条河很深。']]) {
      await send('POST', '/notes', { deck_id: deckId, note_type_key: 'sentence', card_template_key: 'sentence_retelling', fields: { english, chinese, reference_audio: media[0] } })
    }
    const queue = await send('POST', '/review/queues', { scope: { deck_id: deckId, include_descendants: true, exclude_imported: true, card_template_keys: ['sentence_retelling'] } })
    const first = await send('GET', '/review/queues/' + queue.queue_id + '/next')
    const flipped = await send('POST', '/review/queues/' + queue.queue_id + '/flip', { card_id: first.card.id, review_token: first.review_token, input: { type: 'audio', temporary_media_asset_id: media[1] } }, key())
    await send('PUT', '/review/queues/' + queue.queue_id + '/attempts/' + flipped.attempt.id + '/rating', { rating: 'good', card_schedule_revision: flipped.card_schedule_revision }, key())
    const second = await send('GET', '/review/queues/' + queue.queue_id + '/next')
    const current = await send('POST', '/review/queues/' + queue.queue_id + '/flip', { card_id: second.card.id, review_token: second.review_token, input: { type: 'audio', temporary_media_asset_id: media[2] } }, key())
    return { deckId, firstId: flipped.attempt.id, currentId: current.attempt.id, sessionId: first.study_session_id }
  }, media)
  await page.route('**/api/v1/media-assets/*/url', route => route.fulfill({ json: { url: '/mock/audio/2001-recording.wav' } }))
  await page.goto('/review/' + setup.deckId + '?practice=1&template=sentence_retelling')
  await expect(page.getByTestId('coach-toggle')).toBeVisible()
  await page.getByTestId('coach-toggle').click()
  await page.getByRole('textbox', { name: '输入教练问题' }).fill('为什么这里要用过去时？')
  await page.getByLabel('收起口语教练').click()
  await page.getByTestId('coach-toggle').click()
  await expect(page.getByRole('textbox', { name: '输入教练问题' })).toHaveValue('为什么这里要用过去时？')
  const refButton = page.getByRole('button', { name: '回看', exact: true })
  const currentNotes = page.getByPlaceholder('记录易错点或理解要点...')
  await currentNotes.fill('当前练习尚未完成的笔记')
  await refButton.click()
  await expect(page.getByTestId('attempt-history')).toBeVisible()
  const historical = page.getByTestId('attempt-history')
  await expect(historical.getByTestId('card-back-container')).toBeVisible()
  await expect(historical.getByTestId('transcription-result')).toHaveCount(1)
  await expect(historical.getByTestId('feedback-panel')).toHaveCount(1)
  await expect(historical.getByTestId('study-rating-bar')).toBeVisible()
  await expect(historical.getByTestId('practice-fields')).toHaveCount(0)
  await expect(historical.getByTestId('record-toggle')).toHaveCount(0)
  await page.getByRole('button', { name: '返回当前练习', exact: true }).click()
  await expect(currentNotes).toHaveValue('当前练习尚未完成的笔记')
  await page.getByRole('button', { name: '回看对应练习 →' }).first().click()
  await expect(page.getByTestId('attempt-history').getByTestId('rate-good')).toHaveAttribute('aria-pressed', 'true')
  await page.getByLabel('收起口语教练').click()
  await page.getByTestId('attempt-history').getByTestId('rate-again').click()
  await expect(page.getByTestId('attempt-history')).toHaveCount(0)
  await expect(page.getByTestId('rate-good')).toBeEnabled()
  const result = await page.evaluate(async id => fetch('/api/v1/attempts/' + id).then(r => r.json()), setup.currentId)
  expect(result.rating).toBeNull()
  await page.reload()
  await page.getByTestId('coach-toggle').click()
  await expect(page.getByRole('textbox', { name: '输入教练问题' })).toHaveValue('为什么这里要用过去时？')
  expect(errors).toEqual([])
})
