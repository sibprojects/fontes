import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, getQuestion } from '../api/client'
import type { AnswerOut } from '../api/types'
import { OWN_HISTORY_MAX, forgetQuestion, loadOwnHistory, ownQuestionIds, rememberQuestion } from './ownHistory'

vi.mock('../api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../api/client')>()),
  getQuestion: vi.fn(),
}))

function answer(id: string): AnswerOut {
  return {
    id,
    question: `Question ${id}?`,
    answer: 'A [1].',
    label: 'supported',
    paragraphs: [],
    citations: [],
    provider: 'anthropic',
    model: 'haiku',
    duration_ms: 1,
    follow_up_of: null,
    created_at: '2026-11-13T10:00:00Z',
  }
}

beforeEach(() => {
  vi.resetAllMocks()
  localStorage.clear()
})

afterEach(() => {
  vi.restoreAllMocks()
})

describe('ownHistory', () => {
  it('remembers ids newest first', () => {
    rememberQuestion('a')
    rememberQuestion('b')
    expect(ownQuestionIds()).toEqual(['b', 'a'])
  })

  it('keeps at most 30', () => {
    for (let i = 0; i < OWN_HISTORY_MAX + 5; i++) rememberQuestion(`q${i}`)
    const ids = ownQuestionIds()
    expect(ids).toHaveLength(OWN_HISTORY_MAX)
    expect(ids[0]).toBe(`q${OWN_HISTORY_MAX + 4}`)
  })

  it('moves a duplicate to the front', () => {
    rememberQuestion('a')
    rememberQuestion('b')
    rememberQuestion('a')
    expect(ownQuestionIds()).toEqual(['a', 'b'])
  })

  it('forgets an id', () => {
    rememberQuestion('a')
    rememberQuestion('b')
    forgetQuestion('a')
    expect(ownQuestionIds()).toEqual(['b'])
  })

  it('gives [] for a bad stored value', () => {
    localStorage.setItem('fontes.questions', '{not json')
    expect(ownQuestionIds()).toEqual([])
    localStorage.setItem('fontes.questions', '{"a":1}')
    expect(ownQuestionIds()).toEqual([])
  })

  it('survives a throwing localStorage', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('denied')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('quota')
    })
    expect(ownQuestionIds()).toEqual([])
    expect(() => rememberQuestion('a')).not.toThrow()
    expect(() => forgetQuestion('a')).not.toThrow()
  })

  it('loadOwnHistory drops and forgets a 404 id and keeps the others in order', async () => {
    rememberQuestion('c')
    rememberQuestion('b')
    rememberQuestion('a')
    vi.mocked(getQuestion).mockImplementation(async (id) => {
      if (id === 'b') throw new ApiError(404, 'Not found')
      return answer(id)
    })
    const loaded = await loadOwnHistory()
    expect(loaded.map((q) => q.id)).toEqual(['a', 'c'])
    expect(ownQuestionIds()).toEqual(['a', 'c'])
  })

  it('loadOwnHistory rejects on any other error', async () => {
    rememberQuestion('a')
    vi.mocked(getQuestion).mockRejectedValue(new ApiError(502, 'HTTP 502'))
    await expect(loadOwnHistory()).rejects.toThrow('HTTP 502')
    expect(ownQuestionIds()).toEqual(['a'])
  })
})
