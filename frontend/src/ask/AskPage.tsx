import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from 'react'
import { getQuestion } from '../api/client'
import { ask } from '../api/sse'
import type { Verdict } from '../api/types'
import { errorText } from '../format'
import { AnswerView } from './AnswerView'
import type { Suggestion } from './suggestions'

/** The default of QUESTION_MAX_CHARS on the backend, used until /config says otherwise; the API
 * rejects longer questions anyway. */
const DEFAULT_MAX_CHARS = 2000

// One union instead of several flags, so that, say, "streaming" with a verdict cannot exist.
type View =
  | { kind: 'idle' }
  | { kind: 'streaming'; question: string; text: string }
  // followsUp: the question this answer follows up on, when known.
  // suggestion: the suggested question this answer came from, whose follow-up can be offered.
  | { kind: 'answered'; question: string; verdict: Verdict; followsUp?: string | null; suggestion?: Suggestion }
  | { kind: 'failed'; question: string; detail: string }

type Props = {
  /** A past question to show from the history; null shows the current one. */
  historyId?: string | null
  /** Changes on every click in the history, so the same entry clicked again is reloaded. */
  historyLoad?: number
  /** Called when a new question is sent, so the parent can clear the history selection. */
  onAsk?: () => void
  onAnswered?: (questionId: string) => void
  /** Questions offered while the page is empty (the demo). */
  suggestions?: Suggestion[]
  /** The longest question the API accepts (from /config). */
  maxChars?: number
}

/** What to ask when it is not simply the box and the follow-up chip. */
type Asked = { question: string; parent: { id: string; question: string } | null; suggestion?: Suggestion }

export function AskPage({ historyId = null, historyLoad = 0, onAsk, onAnswered, suggestions, maxChars = DEFAULT_MAX_CHARS }: Props) {
  const [question, setQuestion] = useState('')
  const [view, setView] = useState<View>({ kind: 'idle' })
  // The stored question the next one follows up on, shown as a chip above the box.
  const [followUp, setFollowUp] = useState<{ id: string; question: string } | null>(null)
  // Opening a history entry drops the chip at once, not when the entry has loaded: until then
  // a send would follow up on the wrong question. Adjusted during render, not in an effect.
  const loadKey = `${historyId}:${historyLoad}`
  const [prevLoadKey, setPrevLoadKey] = useState(loadKey)
  if (prevLoadKey !== loadKey) {
    setPrevLoadKey(loadKey)
    if (historyId) setFollowUp(null)
  }
  const controller = useRef<AbortController | null>(null)
  const box = useRef<HTMLTextAreaElement | null>(null)

  // Leaving the page stops the answer; the API then stores nothing.
  useEffect(() => () => controller.current?.abort(), [])

  // Opening a past question replaces whatever is shown, a running answer included.
  useEffect(() => {
    if (!historyId) return
    controller.current?.abort()
    let current = true
    getQuestion(historyId).then(
      (answer) => {
        if (!current) return
        setView({
          kind: 'answered',
          question: answer.question,
          verdict: {
            question_id: answer.id,
            label: answer.label,
            paragraphs: answer.paragraphs,
            citations: answer.citations,
          },
        })
        if (!answer.follow_up_of) return
        // Only a nicety: if the earlier question is gone, the answer shows without the link.
        getQuestion(answer.follow_up_of).then(
          (parent) =>
            current &&
            setView((v) =>
              v.kind === 'answered' && v.verdict.question_id === answer.id
                ? { ...v, followsUp: parent.question }
                : v,
            ),
          () => {},
        )
      },
      (e: unknown) => current && setView({ kind: 'failed', question: '', detail: errorText(e) }),
    )
    return () => {
      current = false
    }
  }, [historyId, historyLoad])

  const streaming = view.kind === 'streaming'

  async function submit(override?: Asked) {
    const asked = (override ? override.question : question).trim()
    if (!asked || streaming) return
    const current = new AbortController()
    controller.current = current
    const parent = override ? override.parent : followUp
    const suggestion = override?.suggestion
    onAsk?.()
    setView({ kind: 'streaming', question: asked, text: '' })
    try {
      for await (const event of ask(asked, current.signal, parent?.id)) {
        if (event.type === 'token') {
          setView((v) => (v.kind === 'streaming' ? { ...v, text: v.text + event.text } : v))
        } else if (event.type === 'verdict') {
          setView({
            kind: 'answered',
            question: asked,
            verdict: event.verdict,
            followsUp: parent?.question,
            suggestion,
          })
          // Kept on a failure, so the same follow-up can be asked again.
          if (parent) setFollowUp((f) => (f === parent ? null : f))
          onAnswered?.(event.verdict.question_id)
        } else {
          setView({ kind: 'failed', question: asked, detail: event.detail })
        }
      }
    } catch (e) {
      if (!current.signal.aborted) setView({ kind: 'failed', question: asked, detail: errorText(e) })
    }
  }

  function onSubmit(event: FormEvent) {
    event.preventDefault()
    void submit()
  }

  function askSuggested(asked: Asked) {
    setQuestion(asked.question)
    setFollowUp(null)
    void submit(asked)
  }

  function startFollowUp(id: string, asked: string) {
    setFollowUp({ id, question: asked })
    // Focused and selected: typing the follow-up replaces the question still in the box.
    box.current?.focus()
    box.current?.select()
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
      event.preventDefault()
      void submit()
    }
  }

  return (
    <section className="ask">
      <form onSubmit={onSubmit} className="ask-form">
        <label htmlFor="question">Question</label>
        {followUp && (
          <p className="follow-up-chip">
            <span>Following up on: {followUp.question}</span>
            <button type="button" aria-label="Cancel follow-up" onClick={() => setFollowUp(null)}>
              ×
            </button>
          </p>
        )}
        <textarea
          ref={box}
          id="question"
          rows={3}
          maxLength={maxChars}
          placeholder="Ask about your documents (Ctrl+Enter to send)"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={onKeyDown}
        />
        <button type="submit" disabled={streaming || !question.trim()}>
          Ask
        </button>
      </form>

      {suggestions && suggestions.length > 0 && (view.kind === 'idle' || view.kind === 'failed') && (
        <div className="suggestions">
          <p>Try one of these:</p>
          <ul>
            {suggestions.map((s) => (
              <li key={s.question}>
                <button type="button" onClick={() => askSuggested({ question: s.question, parent: null, suggestion: s })}>
                  {s.question}
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Screen readers announce the answer once it settles, not every streamed token. */}
      <div aria-live="polite" aria-busy={streaming}>
        {view.kind === 'streaming' && (
          <article className="answer provisional">
            <h2 className="question">{view.question}</h2>
            <span className="label label-verifying">verifying…</span>
            {view.text === '' ? (
              <p className="muted">Waiting for the model…</p>
            ) : (
              <p className="paragraph">{view.text}</p>
            )}
          </article>
        )}

        {view.kind === 'answered' && (
          <AnswerView
            question={view.question}
            paragraphs={view.verdict.paragraphs}
            citations={view.verdict.citations}
            label={view.verdict.label}
            followsUp={view.followsUp}
            onFollowUp={() => startFollowUp(view.verdict.question_id, view.question)}
            suggestedFollowUp={view.suggestion?.followUp}
            onSuggestedFollowUp={() => {
              const followUp = view.suggestion?.followUp
              if (followUp) {
                askSuggested({ question: followUp, parent: { id: view.verdict.question_id, question: view.question } })
              }
            }}
          />
        )}
      </div>

      {/* Outside the live region: role="alert" announces it already, and inside it would be read twice. */}
      {view.kind === 'failed' && (
        <article className="answer">
          {view.question && <h2 className="question">{view.question}</h2>}
          <p role="alert" className="error">
            {view.detail}
          </p>
        </article>
      )}
    </section>
  )
}
