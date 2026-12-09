import { useEffect, useState } from 'react'
import { getConfig } from './api/client'
import { AskPage } from './ask/AskPage'
import { SUGGESTIONS } from './ask/suggestions'
import { HistorySidebar } from './ask/HistorySidebar'
import { loadOwnHistory, rememberQuestion } from './ask/ownHistory'
import { DemoBanner } from './DemoBanner'
import { DocumentsPage } from './documents/DocumentsPage'

/** Pauses before the second and third attempt at /config. */
const CONFIG_RETRY_MS = [500, 1000]

type Tab ='documents' | 'ask'

/** A click on a history entry. `n` is new on every click, so clicking the same entry again
 * (say, after it failed to load) loads it again. */
type Selection = { id: string; n: number }

export default function App() {
  const [tab, setTab] = useState<Tab>('documents')
  // The history entry being shown, if any, and a counter that makes the history re-fetch.
  const [selected, setSelected] = useState<Selection | null>(null)
  // The answer just given on this page; it is the current history entry until the next ask.
  const [answeredId, setAnsweredId] = useState<string | null>(null)
  const [historyKey, setHistoryKey] = useState(0)
  // null until /config answers; a failed request means a normal, non-demo app.
  const [demo, setDemo] = useState<boolean | null>(null)
  // The longest question the API takes; undefined until /config answers (AskPage's default).
  const [maxChars, setMaxChars] = useState<number | undefined>(undefined)
  // The model that answers, for the demo banner.
  const [model, setModel] = useState<{ provider: string; name: string } | null>(null)

  useEffect(() => {
    let current = true
    let timer: ReturnType<typeof setTimeout> | undefined
    // A transient failure (a 502 while the api restarts) must not turn the demo into the
    // normal app, so /config is tried a few times, with growing pauses, before giving up.
    const load = (attempt: number) => {
      getConfig().then(
        (config) => {
          if (!current) return
          if (config.demo) setTab('ask')
          setMaxChars(config.question_max_chars)
          setModel({ provider: config.provider, name: config.model })
          setDemo(config.demo)
        },
        () => {
          if (!current) return
          if (attempt >= CONFIG_RETRY_MS.length) setDemo(false)
          else timer = setTimeout(() => load(attempt + 1), CONFIG_RETRY_MS[attempt])
        },
      )
    }
    load(0)
    return () => {
      current = false
      clearTimeout(timer)
    }
  }, [])

  // Both pages stay mounted and are only hidden, so switching tabs keeps their state.
  return (
    <div className="app">
      {demo && model && <DemoBanner provider={model.provider} model={model.name} />}
      <header>
        <h1>Fontes</h1>
        <nav className="tabs">
          <button type="button" aria-pressed={tab === 'documents'} onClick={() => setTab('documents')}>
            Documents
          </button>
          <button type="button" aria-pressed={tab === 'ask'} onClick={() => setTab('ask')}>
            Ask
          </button>
        </nav>
      </header>
      {demo !== null && (
      <main>
        <div hidden={tab !== 'documents'}>
          <DocumentsPage readOnly={demo} />
        </div>
        <div hidden={tab !== 'ask'} className="ask-layout">
          <HistorySidebar
            refreshKey={historyKey}
            selectedId={selected?.id ?? answeredId}
            onSelect={(id) => setSelected((s) => ({ id, n: (s?.n ?? 0) + 1 }))}
            load={demo ? loadOwnHistory : undefined}
          />
          <div className="ask-main">
            <AskPage
              suggestions={demo ? SUGGESTIONS : undefined}
              maxChars={maxChars}
              historyId={selected?.id ?? null}
              historyLoad={selected?.n ?? 0}
              onAsk={() => {
                setSelected(null)
                setAnsweredId(null)
              }}
              onAnswered={(id) => {
                if (demo) rememberQuestion(id)
                setAnsweredId(id)
                setHistoryKey((k) => k + 1)
              }}
            />
          </div>
        </div>
      </main>
      )}
    </div>
  )
}
