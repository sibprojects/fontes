import { useEffect, useState } from 'react'
import { listQuestions } from '../api/client'
import type { QuestionSummaryOut } from '../api/types'
import { errorText, labelText } from '../format'

type Props = {
  /** Bumped by the parent after a new answer, to fetch the list again. */
  refreshKey: number
  selectedId: string | null
  onSelect: (id: string) => void
  /** Where the list comes from; the shared list by default. */
  load?: () => Promise<QuestionSummaryOut[]>
}

/** After a failed fetch (say, the api is restarting), the list is fetched again this often. */
export const HISTORY_RETRY_MS = 2000

/** Past questions, newest first (the API's order). */
export function HistorySidebar({ refreshKey, selectedId, onSelect, load = listQuestions }: Props) {
  const [questions, setQuestions] = useState<QuestionSummaryOut[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  // Bumped by the retry timer; a new fetch also re-arms the timer if it fails again.
  const [retry, setRetry] = useState(0)

  useEffect(() => {
    let current = true
    let timer: ReturnType<typeof setTimeout> | undefined
    const retryNow = () => setRetry((n) => n + 1)
    // A hidden tab does not poll; it retries once, at once, when it becomes visible again.
    const retryWhenVisible = () => {
      document.addEventListener('visibilitychange', onVisible)
    }
    function onVisible() {
      if (document.visibilityState === 'hidden') return
      document.removeEventListener('visibilitychange', onVisible)
      retryNow()
    }
    load().then(
      (fetched) => {
        if (!current) return
        setQuestions(fetched)
        setError(null)
      },
      (e: unknown) => {
        if (!current) return
        setError(errorText(e))
        if (document.visibilityState === 'hidden') {
          retryWhenVisible()
          return
        }
        timer = setTimeout(() => {
          if (document.visibilityState === 'hidden') retryWhenVisible()
          else retryNow()
        }, HISTORY_RETRY_MS)
      },
    )
    return () => {
      current = false
      clearTimeout(timer)
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [refreshKey, retry, load])

  return (
    <nav className="history" aria-label="History">
      <h2>History</h2>
      {error && (
        <p role="alert" className="error">
          {error}
        </p>
      )}
      {questions?.length === 0 && <p className="muted">No questions yet.</p>}
      <ul>
        {questions?.map((q) => (
          <li key={q.id}>
            <button
              type="button"
              className={q.follow_up_of ? 'follow-up' : undefined}
              // The indent that marks a follow-up is not read out, so the label says it.
              aria-label={
                q.follow_up_of
                  ? `Follow-up: ${q.question}, ${labelText(q.label)}, ${new Date(q.created_at).toLocaleString()}`
                  : undefined
              }
              aria-current={q.id === selectedId ? 'true' : undefined}
              onClick={() => onSelect(q.id)}
            >
              <span className="history-question">{q.question}</span>
              <span className="history-meta">
                <span className={`label label-${q.label}`}>{labelText(q.label)}</span>{' '}
                {new Date(q.created_at).toLocaleString()}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </nav>
  )
}
