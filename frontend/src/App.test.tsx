import { act, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, getConfig, getQuestion, listDocuments, listQuestions } from './api/client'
import { ask } from './api/sse'
import type { AnswerOut, QuestionSummaryOut, Verdict } from './api/types'
import App from './App'

vi.mock('./api/sse', () => ({ ask: vi.fn() }))
vi.mock('./api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('./api/client')>()),
  getConfig: vi.fn(),
  listDocuments: vi.fn(),
  listQuestions: vi.fn(),
  getQuestion: vi.fn(),
}))

const q1: QuestionSummaryOut = {
  id: 'q1',
  question: 'Older question?',
  label: 'supported',
  follow_up_of: null,
  created_at: '2026-11-13T10:00:00Z',
}
const q2: QuestionSummaryOut = {
  id: 'q2',
  question: 'How do I run it?',
  label: 'supported',
  follow_up_of: null,
  created_at: '2026-11-14T10:00:00Z',
}

const stored: AnswerOut = {
  id: 'q1',
  question: 'Older question?',
  answer: 'An old claim [1].',
  label: 'supported',
  paragraphs: [{ text: 'An old claim [1].', supported: true, citations: [1], unmatched: [] }],
  citations: [
    { n: 1, document_id: 'd1', document_title: 'guide.md', location: 'Install', url: null, excerpt: 'Old.' },
  ],
  provider: 'ollama',
  model: 'qwen2.5:7b',
  duration_ms: 1200,
  follow_up_of: null,
  created_at: '2026-11-13T10:00:00Z',
}

const verdict: Verdict = {
  question_id: 'q2',
  label: 'supported',
  paragraphs: [{ text: 'Run it [1].', supported: true, citations: [1], unmatched: [] }],
  citations: [
    { n: 1, document_id: 'd1', document_title: 'guide.md', location: 'Install', url: null, excerpt: 'Run it.' },
  ],
}

async function openAsk() {
  const user = userEvent.setup()
  render(<App />)
  await user.click(await screen.findByRole('button', { name: 'Ask', pressed: false }))
  return user
}

const demoConfig = { demo: true, provider: 'claude', model: 'claude-haiku', question_max_chars: 2000 }

beforeEach(() => {
  vi.resetAllMocks()
  localStorage.clear()
  vi.mocked(getConfig).mockResolvedValue({
    demo: false,
    provider: 'ollama',
    model: 'qwen2.5:7b',
    question_max_chars: 2000,
  })
  vi.mocked(listDocuments).mockResolvedValue([])
  vi.mocked(listQuestions).mockResolvedValue([])
})

describe('App', () => {
  it('demo mode opens on Ask with the banner and no upload form', async () => {
    vi.mocked(getConfig).mockResolvedValue(demoConfig)
    render(<App />)
    expect(await screen.findByRole('note')).toHaveTextContent(/Demo of Fontes/)
    expect(screen.getByRole('link', { name: 'Source on GitHub' })).toHaveAttribute(
      'href',
      'https://github.com/sibprojects/fontes',
    )
    expect(screen.getByRole('button', { name: 'Ask', pressed: true })).toBeInTheDocument()
    expect(screen.queryByLabelText('File')).not.toBeInTheDocument()
    expect(listQuestions).not.toHaveBeenCalled()
  })

  it('banner names a local model', async () => {
    vi.mocked(getConfig).mockResolvedValue({ ...demoConfig, provider: 'ollama', model: 'qwen2.5:3b' })
    render(<App />)
    const note = await screen.findByRole('note')
    expect(note).toHaveTextContent(
      "Questions are answered by qwen2.5:3b, a small open model running on this server's CPU, so an answer takes up to a minute.",
    )
    expect(note).toHaveTextContent('Source on GitHub')
    expect(note).not.toHaveTextContent('Claude')
  })

  it('banner names a claude model', async () => {
    vi.mocked(getConfig).mockResolvedValue({ ...demoConfig, provider: 'claude', model: 'claude-haiku-5-5' })
    render(<App />)
    const note = await screen.findByRole('note')
    expect(note).toHaveTextContent('Questions are answered by claude-haiku-5-5.')
    expect(note).not.toHaveTextContent('CPU')
  })

  it('outside demo nothing changes', async () => {
    render(<App />)
    expect(await screen.findByRole('button', { name: 'Documents', pressed: true })).toBeInTheDocument()
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
    expect(screen.getByLabelText('File')).toBeInTheDocument()
  })

  it('a transient config failure is retried and the demo still shows', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      vi.mocked(getConfig).mockRejectedValueOnce(new ApiError(502, 'HTTP 502')).mockResolvedValue(demoConfig)
      render(<App />)
      expect(await screen.findByRole('note')).toHaveTextContent(/Demo of Fontes/)
      expect(getConfig).toHaveBeenCalledTimes(2)
      expect(screen.getByRole('button', { name: 'Ask', pressed: true })).toBeInTheDocument()
    } finally {
      vi.useRealTimers()
    }
  })

  it('a config that keeps failing falls back to the normal app after three tries', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      vi.mocked(getConfig).mockRejectedValue(new ApiError(502, 'HTTP 502'))
      render(<App />)
      await act(() => vi.advanceTimersByTimeAsync(1500))
      expect(await screen.findByRole('button', { name: 'Documents', pressed: true })).toBeInTheDocument()
      expect(getConfig).toHaveBeenCalledTimes(3)
      expect(screen.queryByRole('note')).not.toBeInTheDocument()
    } finally {
      vi.useRealTimers()
    }
  })

  it('the question box takes its limit from the config', async () => {
    vi.mocked(getConfig).mockResolvedValue({ ...demoConfig, question_max_chars: 500 })
    render(<App />)
    expect(await screen.findByLabelText('Question')).toHaveAttribute('maxlength', '500')
  })

  it('the question box keeps the default limit when the config is unavailable', async () => {
    vi.mocked(getConfig).mockRejectedValue(new ApiError(502, 'HTTP 502'))
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      render(<App />)
      await act(() => vi.advanceTimersByTimeAsync(1500))
      expect(await screen.findByLabelText('Question')).toHaveAttribute('maxlength', '2000')
    } finally {
      vi.useRealTimers()
    }
  })

  it('an answered question is remembered', async () => {
    vi.mocked(getConfig).mockResolvedValue(demoConfig)
    vi.mocked(getQuestion).mockResolvedValue({ ...stored, id: 'q2', question: 'How do I run it?' })
    vi.mocked(ask).mockImplementation(async function* () {
      yield { type: 'verdict', verdict }
    })
    const user = userEvent.setup()
    render(<App />)
    await user.type(await screen.findByLabelText('Question'), 'How do I run it?')
    await user.click(within(screen.getByLabelText('Question').closest('form')!).getByRole('button', { name: 'Ask' }))
    expect(await screen.findByText('How do I run it?', { selector: '.history-question' })).toBeInTheDocument()
    expect(localStorage.getItem('fontes.questions')).toBe('["q2"]')
  })

  it('clicking the same history entry again reloads it', async () => {
    vi.mocked(listQuestions).mockResolvedValue([q1])
    vi.mocked(getQuestion).mockRejectedValueOnce(new ApiError(502, 'HTTP 502')).mockResolvedValue(stored)
    const user = await openAsk()
    await user.click(await screen.findByText('Older question?'))
    expect(await screen.findByRole('alert')).toHaveTextContent('HTTP 502')
    await user.click(screen.getByText('Older question?'))
    expect(await screen.findByRole('heading', { name: 'Older question?' })).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(getQuestion).toHaveBeenCalledTimes(2)
  })

  it('a new answer is the current history entry', async () => {
    vi.mocked(listQuestions).mockResolvedValueOnce([q1]).mockResolvedValue([q2, q1])
    vi.mocked(ask).mockImplementation(async function* () {
      yield { type: 'verdict', verdict }
    })
    const user = await openAsk()
    await screen.findByText('Older question?')
    await user.type(screen.getByLabelText('Question'), 'How do I run it?')
    await user.click(within(screen.getByLabelText('Question').closest('form')!).getByRole('button', { name: 'Ask' }))
    const entry = await screen.findByText('How do I run it?', { selector: '.history-question' })
    expect(entry.closest('button')).toHaveAttribute('aria-current', 'true')
    expect(screen.getByText('Older question?').closest('button')).not.toHaveAttribute('aria-current')
    expect(getQuestion).not.toHaveBeenCalled()
  })
})
