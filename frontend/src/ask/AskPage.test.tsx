import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, getQuestion } from '../api/client'
import { ask } from '../api/sse'
import type { AnswerOut, AskEvent, Verdict } from '../api/types'
import { AskPage } from './AskPage'

vi.mock('../api/sse', () => ({ ask: vi.fn() }))
vi.mock('../api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../api/client')>()),
  getQuestion: vi.fn(),
}))

const stored: AnswerOut = {
  id: 'q9',
  question: 'What did I ask before?',
  answer: 'An old claim.',
  label: 'unsupported',
  paragraphs: [{ text: 'An old claim.', supported: false, citations: [], unmatched: [] }],
  citations: [],
  provider: 'ollama',
  model: 'qwen2.5:7b',
  duration_ms: 1200,
  follow_up_of: null,
  created_at: '2026-11-13T10:00:00Z',
}

const verdict: Verdict = {
  question_id: 'q1',
  label: 'supported',
  paragraphs: [{ text: 'Run it [1].', supported: true, citations: [1], unmatched: [] }],
  citations: [
    { n: 1, document_id: 'd1', document_title: 'guide.md', location: 'Install', url: null, excerpt: 'Run it.' },
  ],
}

function events(...items: AskEvent[]) {
  return async function* () {
    yield* items
  }
}

async function askQuestion(text = 'How do I run it?') {
  const user = userEvent.setup()
  await user.type(screen.getByLabelText('Question'), text)
  await user.click(screen.getByRole('button', { name: 'Ask' }))
  return user
}

beforeEach(() => {
  vi.resetAllMocks()
})

describe('AskPage', () => {
  it('streams tokens under verifying, then shows the verdict', async () => {
    let release!: () => void
    const gate = new Promise<void>((resolve) => (release = resolve))
    vi.mocked(ask).mockImplementation(async function* () {
      yield { type: 'token', text: 'Run ' }
      yield { type: 'token', text: 'it [1].' }
      await gate
      yield { type: 'verdict', verdict }
    })
    const onAnswered = vi.fn()
    render(<AskPage onAnswered={onAnswered} />)
    await askQuestion()
    expect(ask).toHaveBeenCalledWith('How do I run it?', expect.any(AbortSignal), undefined)
    expect(await screen.findByText('verifying…')).toBeInTheDocument()
    expect(screen.getByText('Run it [1].')).toBeInTheDocument()

    release()
    expect(await screen.findByText('Supported by sources')).toBeInTheDocument()
    expect(screen.queryByText('verifying…')).not.toBeInTheDocument()
    expect(screen.getByText('[1] guide.md — Install')).toBeInTheDocument()
    expect(onAnswered).toHaveBeenCalledWith('q1')
  })

  it('shows a waiting line until the first token', async () => {
    let first!: () => void
    const gate1 = new Promise<void>((resolve) => (first = resolve))
    let release!: () => void
    const gate2 = new Promise<void>((resolve) => (release = resolve))
    vi.mocked(ask).mockImplementation(async function* () {
      await gate1
      yield { type: 'token', text: 'Run it' }
      await gate2
      yield { type: 'verdict', verdict }
    })
    render(<AskPage onAnswered={vi.fn()} />)
    await askQuestion()
    expect(await screen.findByText('Waiting for the model…')).toBeInTheDocument()
    first()
    expect(await screen.findByText('Run it')).toBeInTheDocument()
    expect(screen.queryByText('Waiting for the model…')).not.toBeInTheDocument()
    release()
    expect(await screen.findByText('Supported by sources')).toBeInTheDocument()
  })

  it('the answer region announces itself', async () => {
    let release!: () => void
    const gate = new Promise<void>((resolve) => (release = resolve))
    vi.mocked(ask).mockImplementation(async function* () {
      yield { type: 'token', text: 'Run ' }
      await gate
      yield { type: 'verdict', verdict }
    })
    const { container } = render(<AskPage />)
    const region = container.querySelector('section.ask [aria-live="polite"]')
    expect(region).not.toBeNull()
    expect(region).toHaveAttribute('aria-busy', 'false')
    await askQuestion()
    await screen.findByText('verifying…')
    expect(region).toHaveAttribute('aria-busy', 'true')
    expect(region).toContainElement(screen.getByText('verifying…'))
    release()
    await screen.findByText('Supported by sources')
    expect(region).toHaveAttribute('aria-busy', 'false')
  })

  it('shows the detail of a rejected question', async () => {
    vi.mocked(ask).mockImplementation(async function* () {
      yield* []
      throw new ApiError(422, 'The question is too long')
    })
    render(<AskPage />)
    await askQuestion()
    expect(await screen.findByRole('alert')).toHaveTextContent('The question is too long')
  })

  it('shows an error event and no provisional text', async () => {
    vi.mocked(ask).mockImplementation(
      events({ type: 'token', text: 'Partial answer' }, { type: 'error', detail: 'Cannot reach Ollama' }),
    )
    render(<AskPage />)
    await askQuestion()
    expect(await screen.findByRole('alert')).toHaveTextContent('Cannot reach Ollama')
    expect(screen.queryByText('Partial answer')).not.toBeInTheDocument()
    expect(screen.queryByText('verifying…')).not.toBeInTheDocument()
  })

  it('the button is disabled for a blank question and while streaming', async () => {
    let release!: () => void
    const gate = new Promise<void>((resolve) => (release = resolve))
    vi.mocked(ask).mockImplementation(async function* () {
      yield { type: 'token', text: 'Run' }
      await gate
      yield { type: 'verdict', verdict }
    })
    render(<AskPage />)
    const button = screen.getByRole('button', { name: 'Ask' })
    expect(button).toBeDisabled()
    const user = userEvent.setup()
    await user.type(screen.getByLabelText('Question'), '   ')
    expect(button).toBeDisabled()
    await user.type(screen.getByLabelText('Question'), 'How?')
    expect(button).toBeEnabled()
    await user.click(button)
    expect(await screen.findByText('verifying…')).toBeInTheDocument()
    expect(button).toBeDisabled()
    release()
    await screen.findByText('Supported by sources')
    expect(button).toBeEnabled()
  })

  it('Ctrl+Enter asks', async () => {
    vi.mocked(ask).mockImplementation(events({ type: 'verdict', verdict }))
    render(<AskPage />)
    const user = userEvent.setup()
    await user.type(screen.getByLabelText('Question'), 'How?')
    await user.keyboard('{Control>}{Enter}{/Control}')
    expect(ask).toHaveBeenCalledWith('How?', expect.any(AbortSignal), undefined)
  })

  it('aborts the stream on unmount', async () => {
    let signal: AbortSignal | undefined
    vi.mocked(ask).mockImplementation(async function* (_q: string, s?: AbortSignal) {
      signal = s
      yield { type: 'token', text: 'Run' }
      await new Promise(() => {})
    })
    const { unmount } = render(<AskPage />)
    await askQuestion()
    await screen.findByText('verifying…')
    unmount()
    expect(signal?.aborted).toBe(true)
  })

  it('shows a stored answer for historyId', async () => {
    vi.mocked(getQuestion).mockResolvedValue(stored)
    render(<AskPage historyId="q9" />)
    expect(await screen.findByText('What did I ask before?')).toBeInTheDocument()
    expect(getQuestion).toHaveBeenCalledWith('q9')
    expect(screen.getByText('Not supported by sources')).toBeInTheDocument()
    expect(screen.getByText(/no source/)).toBeInTheDocument()
  })

  it('shows why a stored answer could not be loaded', async () => {
    vi.mocked(getQuestion).mockRejectedValue(new ApiError(404, 'Question not found'))
    render(<AskPage historyId="q9" />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Question not found')
  })

  it('announces a failure once', async () => {
    vi.mocked(ask).mockImplementation(events({ type: 'error', detail: 'The model is down' }))
    const { container } = render(<AskPage />)
    await askQuestion()
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('The model is down')
    expect(screen.getAllByRole('alert')).toHaveLength(1)
    // Inside the polite live region it would be read out twice.
    expect(container.querySelector('[aria-live] [role="alert"]')).toBeNull()
  })

  it('asking calls onAsk so the history selection is cleared', async () => {
    vi.mocked(ask).mockImplementation(events({ type: 'verdict', verdict }))
    const onAsk = vi.fn()
    render(<AskPage onAsk={onAsk} />)
    await askQuestion()
    expect(onAsk).toHaveBeenCalledTimes(1)
  })

  describe('follow-ups', () => {
    const followVerdict: Verdict = { ...verdict, question_id: 'q2' }

    it('Follow up shows a chip, focuses the question and sends the id', async () => {
      vi.mocked(ask)
        .mockImplementationOnce(events({ type: 'verdict', verdict }))
        .mockImplementationOnce(events({ type: 'verdict', verdict: followVerdict }))
      render(<AskPage />)
      const user = await askQuestion('Oolong?')
      await user.click(await screen.findByRole('button', { name: 'Follow up' }))
      expect(screen.getByText('Following up on: Oolong?')).toBeInTheDocument()
      const box = screen.getByLabelText<HTMLTextAreaElement>('Question')
      expect(box).toHaveFocus()
      // Selected, so typing the follow-up replaces the old question.
      expect([box.selectionStart, box.selectionEnd]).toEqual([0, 'Oolong?'.length])

      await user.clear(screen.getByLabelText('Question'))
      await user.type(screen.getByLabelText('Question'), 'And green?')
      await user.click(screen.getByRole('button', { name: 'Ask' }))
      expect(ask).toHaveBeenLastCalledWith('And green?', expect.any(AbortSignal), 'q1')
      expect(await screen.findByText('Follow-up to: Oolong?')).toBeInTheDocument()
      // Answered: the chip is gone, and the new answer can be followed up in turn.
      expect(screen.queryByText(/Following up on:/)).not.toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Follow up' })).toBeInTheDocument()
    })

    it('clears the follow-up chip when a history entry is opened', async () => {
      vi.mocked(ask).mockImplementation(events({ type: 'verdict', verdict }))
      vi.mocked(getQuestion).mockResolvedValue(stored)
      const { rerender } = render(<AskPage />)
      const user = await askQuestion('Oolong?')
      await user.click(await screen.findByRole('button', { name: 'Follow up' }))
      expect(screen.getByText('Following up on: Oolong?')).toBeInTheDocument()
      rerender(<AskPage historyId="q9" historyLoad={1} />)
      await screen.findByText('What did I ask before?')
      expect(screen.queryByText(/Following up on:/)).not.toBeInTheDocument()
    })

    it('drops the follow-up chip at once while a history entry is still loading', async () => {
      vi.mocked(ask).mockImplementation(events({ type: 'verdict', verdict }))
      vi.mocked(getQuestion).mockReturnValue(new Promise(() => {}))
      const { rerender } = render(<AskPage />)
      const user = await askQuestion('Oolong?')
      await user.click(await screen.findByRole('button', { name: 'Follow up' }))
      expect(screen.getByText('Following up on: Oolong?')).toBeInTheDocument()
      rerender(<AskPage historyId="q9" historyLoad={1} />)
      expect(screen.queryByText(/Following up on:/)).not.toBeInTheDocument()
      // Not sent as a follow-up of the wrong question either.
      await user.click(screen.getByRole('button', { name: 'Ask' }))
      expect(ask).toHaveBeenLastCalledWith('Oolong?', expect.any(AbortSignal), undefined)
    })

    it('the chip can be cancelled', async () => {
      vi.mocked(ask).mockImplementation(events({ type: 'verdict', verdict }))
      render(<AskPage />)
      const user = await askQuestion('Oolong?')
      await user.click(await screen.findByRole('button', { name: 'Follow up' }))
      await user.click(screen.getByRole('button', { name: 'Cancel follow-up' }))
      expect(screen.queryByText(/Following up on:/)).not.toBeInTheDocument()
      await user.click(screen.getByRole('button', { name: 'Ask' }))
      expect(ask).toHaveBeenLastCalledWith('Oolong?', expect.any(AbortSignal), undefined)
    })

    it('a follow-up to a history answer uses its id', async () => {
      vi.mocked(getQuestion).mockResolvedValue(stored)
      vi.mocked(ask).mockImplementation(events({ type: 'verdict', verdict: followVerdict }))
      render(<AskPage historyId="q9" />)
      const user = userEvent.setup()
      await user.click(await screen.findByRole('button', { name: 'Follow up' }))
      expect(screen.getByText('Following up on: What did I ask before?')).toBeInTheDocument()
      await user.type(screen.getByLabelText('Question'), 'Why?')
      await user.click(screen.getByRole('button', { name: 'Ask' }))
      expect(ask).toHaveBeenLastCalledWith('Why?', expect.any(AbortSignal), 'q9')
    })

    it('a history follow-up shows the question it follows', async () => {
      const parent: AnswerOut = { ...stored, id: 'q8', question: 'Oolong?' }
      vi.mocked(getQuestion).mockImplementation(async (id) =>
        id === 'q9' ? { ...stored, follow_up_of: 'q8' } : parent,
      )
      render(<AskPage historyId="q9" />)
      expect(await screen.findByText('Follow-up to: Oolong?')).toBeInTheDocument()
      expect(getQuestion).toHaveBeenCalledWith('q8')
    })

    it('a history follow-up whose parent is gone shows no link', async () => {
      vi.mocked(getQuestion).mockImplementation(async (id) => {
        if (id === 'q9') return { ...stored, follow_up_of: 'q8' }
        throw new ApiError(404, 'Question not found')
      })
      render(<AskPage historyId="q9" />)
      await screen.findByText('What did I ask before?')
      await vi.waitFor(() => expect(getQuestion).toHaveBeenCalledWith('q8'))
      expect(screen.queryByText(/Follow-up to:/)).not.toBeInTheDocument()
      expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    })
  })

  describe('suggestions', () => {
    const suggestions = [
      { question: 'What temperature should I use for oolong tea?', followUp: 'And for green tea?' },
      { question: 'What is the capital of France?' },
    ]

    it('are shown on an empty page and hidden once an answer is shown', async () => {
      vi.mocked(ask).mockImplementation(events({ type: 'verdict', verdict }))
      render(<AskPage suggestions={suggestions} />)
      expect(screen.getByText('Try one of these:')).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'What is the capital of France?' })).toBeInTheDocument()
      await askQuestion()
      await screen.findByText('Supported by sources')
      expect(screen.queryByText('Try one of these:')).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'What is the capital of France?' })).not.toBeInTheDocument()
    })

    it('clicking a suggestion asks it', async () => {
      vi.mocked(ask).mockImplementation(events({ type: 'verdict', verdict }))
      render(<AskPage suggestions={suggestions} />)
      await userEvent.setup().click(screen.getByRole('button', { name: 'What is the capital of France?' }))
      expect(ask).toHaveBeenCalledWith('What is the capital of France?', expect.any(AbortSignal), undefined)
      expect(await screen.findByText('Supported by sources')).toBeInTheDocument()
    })

    it('the suggested follow-up asks with the answer as parent', async () => {
      vi.mocked(ask).mockImplementation(events({ type: 'verdict', verdict }))
      render(<AskPage suggestions={suggestions} />)
      const user = userEvent.setup()
      await user.click(screen.getByRole('button', { name: 'What temperature should I use for oolong tea?' }))
      await user.click(await screen.findByRole('button', { name: 'Ask the follow-up: “And for green tea?”' }))
      expect(ask).toHaveBeenLastCalledWith('And for green tea?', expect.any(AbortSignal), 'q1')
    })

    it('no suggestions prop shows nothing', () => {
      render(<AskPage />)
      expect(screen.queryByText('Try one of these:')).not.toBeInTheDocument()
    })
  })
})
